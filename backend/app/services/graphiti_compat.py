"""
Graphiti 兼容客户端：将 Structured Completion（Responses API）降级为 Chat Completions API。

Graphiti 0.29+ 的 OpenAIClient._create_structured_completion 使用
client.responses.parse() 调用 /v1/responses，该端点仅 OpenAI 官方支持。
大多数兼容 API（小米/DeepSeek/通义千问/Ollama等）不支持。

本模块提供 ChatCompletionsClient，支持两种提取模式：
- json_schema：response_format + json_schema（质量最高，需模型支持）
- json_object：response_format + json_object（兼容性好，所有模型支持）
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel

from graphiti_core.llm_client.config import DEFAULT_MAX_TOKENS, LLMConfig
from graphiti_core.llm_client.openai_client import OpenAIClient

from app.utils.retry import retry_with_backoff

logger = logging.getLogger(__name__)

# Graphiti 的 Pydantic 模型字段名到 LLM 可能输出的别名映射
_FIELD_ALIASES: dict[str, list[str]] = {
    "extracted_entities": ["entities", "extracted_entities"],
    # Graphiti 的 ExtractedEdges 模型期望顶层字段名为 edges（必填），
    # 映射目标必须是 edges——之前误改成 extracted_edges 导致 Graphiti
    # 解析时 edges 缺失 → 关系全部丢失（实体正常、关系恒为 0）。
    "edges": ["edges", "extracted_edges", "relationships", "relations"],
}

# 嵌套对象内的字段别名（应用于 extracted_entities[] 和 extracted_edges[] 的每个元素）
_ITEM_FIELD_ALIASES: dict[str, list[str]] = {
    "name": ["name", "entity_name", "node_name", "label", "entity"],
    "entity_type_id": ["entity_type_id", "entity_type", "type_id", "type"],
    "episode_indices": ["episode_indices", "episode_index", "indices"],
}


def _pydantic_to_json_schema(model: type[BaseModel]) -> dict:
    """将 Pydantic 模型转为 OpenAI Chat Completions 所需的 json_schema 格式。"""
    raw = model.model_json_schema()
    return {
        "type": "json_schema",
        "json_schema": {
            "name": model.__name__,
            "schema": raw,
            "strict": False,
        },
    }


def _looks_like_json_schema_unsupported(exc: Exception) -> bool:
    """判断异常是否由「模型不支持 response_format json_schema」引起。

    豆包/DeepSeek/GLM 等国内模型对 json_schema 报 400 InvalidParameter，
    错误信息通常包含 json_schema / response_format / not supported 等字样。
    """
    text = str(exc)
    return (
        "json_schema" in text
        or "response_format" in text
        and any(k in text for k in ("not supported", "not valid", "InvalidParameter", "unsupported", "不支持"))
    )


def _clean_json_content(content: str) -> str:
    """清洗 LLM 返回内容：去 think 标签、markdown 代码块、尾逗号等。"""
    content = re.sub(r"<think>[\s\S]*?</think>", "", content).strip()
    content = re.sub(r"^```(?:json)?\s*\n?", "", content, flags=re.IGNORECASE)
    content = re.sub(r"\n?```\s*$", "", content)
    return _fix_truncated_json(content.strip())


def _fix_truncated_json(content: str) -> str:
    """修复被截断的JSON（LLM输出被 max_tokens 限制截断）。从 MiroFish 移植。

    策略：
    1. 截断尾部未闭合字符串 → 补引号
    2. 计算未闭合的 [] → 补 ]
    3. 计算未闭合的 {} → 补 }
    """
    if not content:
        return content
    # 未闭合字符串：最后字符不是 JSON 结构字符
    if content[-1] not in '",}]':
        content += '"'
    # M2：栈按实际嵌套顺序补 closer（跳过字符串内括号）。
    # 原来 count 后先补 ] 再补 }，对 [{...}] 交错嵌套会产出无效 JSON，该分段提取全部失败。
    stack: list[str] = []
    in_string = False
    escape = False
    for ch in content:
        if escape:
            escape = False
            continue
        if ch == '\\':
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch in '{[':
            stack.append(ch)
        elif ch == '}' and stack and stack[-1] == '{':
            stack.pop()
        elif ch == ']' and stack and stack[-1] == '[':
            stack.pop()
    # 栈顶到底逆序补 closer
    return content + ''.join('}' if o == '{' else ']' for o in reversed(stack))


def _replace_nulls(obj: Any) -> Any:
    """递归替换 JSON 中的 null 为空字符串，避免 Pydantic 校验 string_type 报错。"""
    if isinstance(obj, dict):
        return {k: _replace_nulls(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_replace_nulls(item) for item in obj]
    if obj is None:
        return ""
    return obj


def _build_json_example(schema: dict, defs: dict | None = None) -> Any:
    """从 JSON Schema 生成示例值，用于注入 prompt 指导模型输出格式。

    背景：json_object 模式（DeepSeek/豆包/GLM 等国内模型）下模型没有
    原生 schema 约束，只能靠 prompt 里的样例理解结构。只给字段名列表
    会导致模型输出幻觉字段（{"edges":"edges"}）或字段嵌套——这正是
    DeepSeek 文档要求的「给出希望模型输出的 JSON 格式的样例」。
    """
    defs = defs or schema.get("$defs", {})

    def _resolve(ref: str) -> dict:
        name = ref.split("/")[-1]
        return defs.get(name, {"type": "object"})

    def _example(node: dict) -> Any:
        t = node.get("type")
        if "$ref" in node:
            return _example(_resolve(node["$ref"]))
        if t == "object" or "properties" in node:
            props = node.get("properties", {})
            result = {}
            for k, v in props.items():
                if "$ref" in v:
                    result[k] = _example(_resolve(v["$ref"]))
                elif v.get("type") == "array" and "$ref" in v.get("items", {}):
                    result[k] = [_example(_resolve(v["items"]["$ref"]))]
                elif v.get("type") == "array":
                    result[k] = []
                elif v.get("type") == "string":
                    result[k] = "示例文本"
                elif v.get("type") == "integer" or v.get("type") == "number":
                    result[k] = 0
                elif v.get("type") == "boolean":
                    result[k] = True
                else:
                    result[k] = None
            return result
        if t == "array":
            items = node.get("items", {})
            if "$ref" in items:
                return [_example(_resolve(items["$ref"]))]
            return []
        if t == "string":
            return "示例文本"
        if t in ("integer", "number"):
            return 0
        if t == "boolean":
            return True
        return None

    return _example(schema)


def _patch_missing_fields(parsed: dict, schema_hint: dict) -> None:
    """兜底：补全 LLM 漏掉的必填字段（仅顶层，不递归）。"""
    required = schema_hint.get("required", [])
    props = schema_hint.get("properties", {})

    for field_name in required:
        if field_name not in parsed:
            prop = props.get(field_name, {})
            if prop.get("type") == "string":
                parsed[field_name] = ""
            elif prop.get("type") == "integer":
                parsed[field_name] = 0
            elif prop.get("type") == "array":
                parsed[field_name] = []


def _normalize_extracted_json(parsed: dict, schema_hint: dict) -> dict:
    """统一后处理：null 替换、字段别名映射、嵌套字段修正、补全缺失必填字段。

    json_schema 与 json_object 两种模式共用。这是修复 LLM 输出 `entities`
    而 Graphiti 期望 `extracted_entities` 的关键：无论哪种提取模式，都在传给
    Graphiti 校验前把字段名归一化。
    """
    # 0. 递归替换所有 null 为空字符串
    parsed = _replace_nulls(parsed)

    # 0.5 本地/部分模型会把整个对象输出成裸数组 [...]（而非 {"extracted_entities": [...]}）。
    # 按 schema_hint 找到数组型字段名包一层 dict，避免后续 parsed.get() 崩溃。
    if isinstance(parsed, list):
        wrap_key = "extracted_entities"
        try:
            props = (schema_hint or {}).get("properties", {})
            for k, v in props.items():
                if isinstance(v, dict) and v.get("type") == "array":
                    wrap_key = k
                    break
        except Exception:
            pass
        parsed = {wrap_key: parsed}

    # 1. 顶层字段别名映射（entities → extracted_entities 等）
    for pydantic_field, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if alias in parsed and pydantic_field not in parsed:
                parsed[pydantic_field] = parsed.pop(alias)
                break

    # 1.5 LLM（尤其 json_object 模式）可能把数组输出成编号对象：
    # {"extracted_entities": {"1": {...}, "2": {...}}}——pydantic 要 list。
    # 按数字 key 排序转回 list；值本身是 list 时展平（{"1": [{...}]}），
    # 否则元素是 list 会让 Graphiti 解析时 .get() 崩溃。
    for _array_key in ("extracted_entities", "extracted_edges", "edges", "entities"):
        if isinstance(parsed.get(_array_key), dict):
            obj = parsed[_array_key]
            flat: list[Any] = []
            for k in sorted(obj.keys(), key=lambda x: int(x) if str(x).isdigit() else 0):
                v = obj[k]
                if isinstance(v, list):
                    flat.extend(x for x in v if isinstance(x, dict))
                else:
                    flat.append(v)
            parsed[_array_key] = flat

    # 2. 嵌套数组元素内字段修正
    _TOP_LEVEL_KEYS = {"extracted_entities", "extracted_edges", "edges"}
    for _pydantic_field, items in parsed.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            # 豆包等 json_object 模型可能输出幻觉字段：键名=键值且等于数组名
            # （{"edges": "edges", "source_entity_name": ...}）——这种字段是模型
            # 复读数组名填充的假字段，直接删除，否则影响后续字段映射/校验。
            for k in list(item.keys()):
                if item[k] == k:
                    del item[k]
            # LLM（尤其 json_object 模式）可能把字段值再包一层同名 dict：
            # {"event_name": {"event_name": "..."}} → 解包为 "..."。
            # 否则 Pydantic 校验失败导致整章灌入作废。
            def _unwrap(v: Any) -> Any:
                if isinstance(v, dict):
                    for k2, v2 in list(v.items()):
                        if isinstance(v2, dict) and isinstance(v2.get(k2), (str, int, float, bool)):
                            v[k2] = v2[k2]
                        elif isinstance(v2, dict):
                            _unwrap(v2)
                return v

            for k, v in list(item.items()):
                if isinstance(v, dict):
                    _unwrap(v)
            # Neo4j 属性只接受 primitive 或 primitive 数组：LLM 可能把
            # attributes 的某个值塞成嵌套对象（如 {"quotes": {"text": "..."}}），
            # 写入时抛 Property values can only be of primitive types。
            # 只转 attributes 内部的值（attributes 本身保留 dict），
            # 其他字段若整体是 dict/list 嵌套也转 JSON 字符串。
            def _flatten_value(val: Any) -> Any:
                if isinstance(val, dict):
                    return json.dumps(val, ensure_ascii=False)
                if isinstance(val, list) and any(isinstance(x, (dict, list)) for x in val):
                    return json.dumps(val, ensure_ascii=False)
                return val

            for k, v in list(item.items()):
                if k == "attributes" and isinstance(v, dict):
                    for ak, av in list(v.items()):
                        v[ak] = _flatten_value(av)
                else:
                    item[k] = _flatten_value(v)
            # LLM 可能误把顶层字段当实体属性塞进来，把值迁移到 name 再清除
            for top_key in _TOP_LEVEL_KEYS & item.keys():
                if "name" not in item and isinstance(item[top_key], str):
                    item["name"] = item[top_key]
                del item[top_key]
            # 字段别名
            for target, aliases in _ITEM_FIELD_ALIASES.items():
                for alias in aliases:
                    if alias in item and target not in item:
                        item[target] = item.pop(alias)
                        break
            # entity_type_id 可能是字符串，尝试转为 int
            if isinstance(item.get("entity_type_id"), str):
                try:
                    item["entity_type_id"] = int(item["entity_type_id"])
                except ValueError:
                    item["entity_type_id"] = 0
            # 补 episode_indices 默认值
            # L1：_replace_nulls 把 null 转成 ""，key 仍存在使 not in 检查失效，
            # Graphiti 期望 list[int]，收到 "" 校验失败丢实体。改为类型校验。
            ei = item.get("episode_indices")
            if not isinstance(ei, list) or not ei:
                item["episode_indices"] = [0]

    # 3. 兜底补全顶层缺失的必填字段
    _patch_missing_fields(parsed, schema_hint)

    # 4. 终极保险：深度 primitive 化——递归把任意层级的 dict/list 值转成
    #    JSON 字符串（Neo4j 属性只接受 primitive）。上面只处理了 attributes
    #    的直接值，若 LLM 在别处（边属性/嵌套结构）塞了对象，这里统一兜底。
    return _deep_primitive_sanitize(parsed)


def _deep_primitive_sanitize(obj: Any) -> Any:
    """递归把非 primitive 的值转成 JSON 字符串（dict/list 容器本身保留）。"""
    if isinstance(obj, dict):
        return {k: _deep_primitive_sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deep_primitive_sanitize(x) for x in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return json.dumps(obj, ensure_ascii=False)


def _flatten_attributes_result(result: Any) -> dict[str, Any]:
    """attributes 提取结果的激进展平：只保留最外层 dict，值一律转字符串。

    Neo4j 属性值只接受 primitive——attributes 的 value 无论嵌套多深
    （{"person": {"mother": "金花"}} / {"children": ["许一乐"]}）都转
    JSON 字符串，确保写入不报 "Property values can only be of primitive
    types"。
    """
    if not isinstance(result, dict):
        return {"value": json.dumps(result, ensure_ascii=False) if not isinstance(result, (str, int, float, bool)) else result}
    return {
        str(k): _value_to_string(v)
        for k, v in result.items()
    }


def _value_to_string(v: Any) -> Any:
    """attributes 值转字符串：primitive 保留，dict/list 转 JSON 字符串。"""
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return json.dumps(v, ensure_ascii=False)


def _make_fake_response(content: str) -> Any:
    """构造一个仅含 choices[0].message.content 的最小响应对象，供 wrapper 读取。"""
    return type(
        "FakeResponse",
        (),
        {"choices": [type("FakeChoice", (), {"message": type("FakeMsg", (), {"content": content})()})]},
    )()


class ChatCompletionsClient(OpenAIClient):
    """使用 Chat Completions API 替代 Responses API 的 Graphiti LLM 客户端。

    extraction_mode:
        "json_schema" (默认) — 用 response_format json_schema，质量最高，需模型支持
        "json_object" — 用 response_format json_object，兼容所有模型
    """

    def __init__(
        self,
        config: LLMConfig | None = None,
        cache: bool = False,
        client: Any = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        reasoning: str | None = None,
        verbosity: str | None = None,
        extraction_mode: str = "json_schema",
    ):
        super().__init__(
            config=config,
            cache=cache,
            client=client,
            max_tokens=max_tokens,
            reasoning=reasoning or "minimal",
            verbosity=verbosity or "low",
        )

        self.extraction_mode = extraction_mode

        if config is None:
            config = LLMConfig()

        if client is None:
            # timeout 必须显式设置：AsyncOpenAI 默认无超时，DeepSeek 等
            # 端点请求挂起时线程会永久卡死（任务无响应、中断无效、CPU≈0）。
            # 120s 连接 + 300s 读取：单章抽取（多次 LLM 调用）较长，但不能无限等。
            self.client = AsyncOpenAI(
                api_key=config.api_key,
                base_url=config.base_url,
                timeout=httpx.Timeout(connect=120.0, read=300.0, write=120.0, pool=120.0),
            )
        else:
            self.client = client

    @retry_with_backoff(max_retries=4, initial_delay=2.0, exceptions=(Exception,))
    async def _chat_completion_with_retry(self, **kwargs: Any):
        """带重试的 chat.completions.create 调用。"""
        return await self.client.chat.completions.create(**kwargs)

    async def generate_response(
        self,
        messages: list[Any],
        response_model: type[BaseModel] | None = None,
        max_tokens: int | None = None,
        model_size: Any = None,
        group_id: str | None = None,
        prompt_name: str | None = None,
        *,
        attribute_extraction: bool = False,
    ) -> dict[str, Any]:
        """override：Graphiti 的 attributes 提取走 generate_response。

        当实体类型不在本体的 entity_types 里时 response_model 为 None，
        基类会走非 structured 路径（无清洗）——LLM 返回的嵌套对象
        （如 {"quote": {"text": "..."}}）直接写入 Neo4j 报
        "Property values can only be of primitive types"。
        这里在基类返回后统一深度 primitive 化，兜住所有路径。
        """
        # Graphiti 基类 generate_response 无条件访问 model_size.value（tracing 用），
        # 但调用方（node_operations 等）不传 model_size，默认 None 会崩。
        # 兜底为 ModelSize.medium（与 Graphiti 各 client 的默认一致）。
        if model_size is None:
            from graphiti_core.llm_client.config import ModelSize
            model_size = ModelSize.medium
        result = await super().generate_response(
            messages,
            response_model=response_model,
            max_tokens=max_tokens,
            model_size=model_size,
            group_id=group_id,
            prompt_name=prompt_name,
            attribute_extraction=attribute_extraction,
        )
        if attribute_extraction:
            # attributes 提取：只保留最外层 dict，所有值（含任意深度
            # 嵌套的 dict/list）递归转 JSON 字符串——Neo4j 属性只接受
            # primitive，包一层（{"person": {mother: ...}}）也必须展平。
            return _flatten_attributes_result(result)
        return _deep_primitive_sanitize(result)

    async def _create_structured_completion(
        self,
        model: str,
        messages: list[ChatCompletionMessageParam],
        temperature: float | None,
        max_tokens: int,
        response_model: type[BaseModel],
        reasoning: str | None = None,
        verbosity: str | None = None,
    ):
        """用 Chat Completions API 实现结构化提取。

        json_schema 模式：Pydantic → json_schema → 严格校验
        json_object 模式：json_object → 手动清洗 → 字段映射 → 校验
        """
        effective_max_tokens = max(int(max_tokens), 256)

        if self.extraction_mode == "json_object":
            return await self._create_json_object(
                model, messages, temperature, effective_max_tokens, response_model
            )

        # json_schema 模式（默认）
        try:
            response_format = _pydantic_to_json_schema(response_model)
        except Exception:
            # 退化到 json_object
            response_format = {"type": "json_object"}

        try:
            response = await self._chat_completion_with_retry(
                model=model, messages=messages, temperature=temperature,
                max_tokens=effective_max_tokens, response_format=response_format,
            )
        except Exception as exc:
            # 自动降级：模型不支持 json_schema（豆包/DeepSeek/GLM 等国内模型
            # 会报 400 InvalidParameter）时，改用 json_object 重试，避免整段灌入失败。
            if _looks_like_json_schema_unsupported(exc):
                logger.warning(
                    "模型不支持 json_schema，自动降级 json_object: %s",
                    str(exc)[:120],
                )
                self.extraction_mode = "json_object"
                return await self._create_json_object(
                    model, messages, temperature, effective_max_tokens, response_model
                )
            raise

        # 即便走 json_schema，部分兼容模型仍会输出 `entities`/`edges` 等别名，
        # 或夹带 markdown/think 标签，导致 Graphiti 的 Pydantic 校验直接失败。
        # 这里统一清洗 + 字段归一化后再交给 wrapper，与 json_object 模式保持一致。
        raw_content = response.choices[0].message.content if response.choices else ""
        cleaned = _clean_json_content(raw_content or "")
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            # 解析失败则保留原始响应，交由上层按原逻辑处理
            return ChatCompletionResultWrapper(response, response_model)

        schema_hint = response_model.model_json_schema()
        parsed = _normalize_extracted_json(parsed, schema_hint)
        normalized = json.dumps(parsed, ensure_ascii=False)
        return ChatCompletionResultWrapper(_make_fake_response(normalized), response_model)

    async def _create_json_object(
        self,
        model: str,
        messages: list[ChatCompletionMessageParam],
        temperature: float | None,
        max_tokens: int,
        response_model: type[BaseModel],
    ):
        """json_object 模式：发送 json_object 请求，手动清洗解析。"""
        # 获取期望的 schema 信息
        schema_hint = response_model.model_json_schema()
        required_fields = schema_hint.get("required", [])

        # 注入精确格式指令：除字段名外，必须给 JSON 样例。
        # json_object 模式（DeepSeek 文档明确要求）下模型靠样例理解结构，
        # 只有字段名列表会导致幻觉字段（{"edges":"edges"}）或字段嵌套。
        example = _build_json_example(schema_hint)
        augmented_messages = list(messages)
        augmented_messages.insert(
            0,
            {
                "role": "system",
                "content": (
                    f"你必须输出一个合法的 JSON 对象，不要包含任何解释、markdown 标记或代码块。\n"
                    f"顶层字段：{json.dumps(required_fields, ensure_ascii=False)}。\n"
                    f"输出格式样例（严格按此结构，字段名不要改动、不要新增）：\n"
                    f"{json.dumps(example, ensure_ascii=False, indent=2)}"
                ),
            },
        )

        response = await self._chat_completion_with_retry(
            model=model,
            messages=augmented_messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )

        raw_content = response.choices[0].message.content if response.choices else ""
        cleaned = _clean_json_content(raw_content or "")

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            logger.warning("json_object 模式解析失败，原始内容前500字符: %s", (raw_content or "")[:500])
            return ChatCompletionResultWrapper(response, response_model)

        # 统一后处理（null 替换、字段别名映射、嵌套修正、补全必填字段）
        parsed = _normalize_extracted_json(parsed, schema_hint)

        cleaned = json.dumps(parsed, ensure_ascii=False)
        return ChatCompletionResultWrapper(_make_fake_response(cleaned), response_model)


class ChatCompletionResultWrapper:
    """包装 chat.completions.create 的返回值，使其兼容 Graphiti 期望的接口。

    Graphiti 的 extract_nodes / extract_edges 期望 response.output_text 属性。
    """

    def __init__(self, response: Any, response_model: type[BaseModel]):
        self._response = response
        self._response_model = response_model
        content = response.choices[0].message.content if response.choices else ""
        self.output_text = content or ""

    @property
    def model_dump(self) -> Any:
        return None
