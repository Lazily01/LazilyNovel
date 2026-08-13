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
from contextvars import ContextVar
from typing import Any

import httpx
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel

from graphiti_core.llm_client.config import LLMConfig
from graphiti_core.llm_client.openai_client import OpenAIClient

logger = logging.getLogger(__name__)

_GRAPH_EXTRACTION_MAX_TOKENS = 4096
_DISABLE_THINKING = {"thinking": {"type": "disabled"}}
_EXTRACTION_MODE_OVERRIDE: ContextVar[str | None] = ContextVar(
    "graphiti_extraction_mode_override", default=None
)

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


def _extract_json_substring(content: str) -> str | None:
    """从 LLM 输出中提取第一个完整 JSON 值（对象/数组）的子串。

    LLM 可能夹带前后缀文字（如「好的，以下是提取结果：{...}」），
    或输出多个 JSON 块。用括号配对找到第一个 `{`/`[` 到匹配闭合位置。
    找不到则返回 None。
    """
    start = -1
    for ch in ('{', '['):
        idx = content.find(ch)
        if idx != -1 and (start == -1 or idx < start):
            start = idx
    if start == -1:
        return None

    stack: list[str] = []
    in_string = False
    escape = False
    for i in range(start, len(content)):
        ch = content[i]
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
        elif ch in '}]':
            if stack and ((ch == '}' and stack[-1] == '{') or (ch == ']' and stack[-1] == '[')):
                stack.pop()
                if not stack:
                    return content[start:i + 1]
            else:
                # 括号不匹配（截断/损坏），放弃提取
                return None
    return None


def _empty_struct_from_schema(schema_hint: dict) -> dict:
    """按 JSON Schema 生成空结构，作为 LLM 输出完全非法时的兜底。

    Graphiti 基类对空字符串会抛 "Invalid response from LLM" 并重试——
    与其让整章重试 3 次，不如返回按 schema 的空提取结果（如
    {"extracted_entities": []}），让管线继续走。
    """
    defs = schema_hint.get("$defs", {})

    def _default_for(prop: dict) -> Any:
        ref = prop.get("$ref")
        if ref:
            name = ref.split("/")[-1]
            return _empty_obj(defs.get(name, {}))
        t = prop.get("type")
        if t == "array":
            return []
        if t == "string":
            return ""
        if t in ("integer", "number"):
            return 0
        if t == "boolean":
            return False
        return None

    def _empty_obj(schema: dict) -> dict:
        result = {}
        for k, v in schema.get("properties", {}).items():
            result[k] = _default_for(v)
        return result

    return _empty_obj(schema_hint)


def _parse_llm_json(raw_content: str, schema_hint: dict) -> dict:
    """清洗并解析 LLM 输出；任何失败都返回按 schema 的空结构（不抛异常）。

    统一三条路径（json_schema / json_object / 非结构化）的兜底逻辑：
    清洗 → 提取 JSON 子串 → 解析 → 归一化；失败则空结构。
    """
    cleaned = _clean_json_content(raw_content or "")
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        extracted = _extract_json_substring(raw_content or "")
        if extracted is None:
            return _empty_struct_from_schema(schema_hint)
        try:
            parsed = json.loads(extracted)
        except json.JSONDecodeError:
            return _empty_struct_from_schema(schema_hint)

    # 允许 list（本地模型可能输出裸数组 [...] 而非 {"edges": [...]}，
    # _normalize_extracted_json 会按 schema 包层）；仅标量视为非法。
    if not isinstance(parsed, (dict, list)):
        return _empty_struct_from_schema(schema_hint)
    return _normalize_extracted_json(parsed, schema_hint)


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

    # A single malformed edge must not discard the entire chunk. Compatible
    # endpoints occasionally return an edge object without `fact` or without
    # one endpoint; those objects cannot become a useful graph edge anyway.
    # Drop them before Pydantic validation so valid edges in the same response
    # are retained.
    for _edge_key in ("edges", "extracted_edges"):
        if isinstance(parsed.get(_edge_key), list):
            parsed[_edge_key] = [
                item for item in parsed[_edge_key]
                if isinstance(item, dict)
                and str(item.get("source_entity_name") or "").strip()
                and str(item.get("target_entity_name") or "").strip()
                and str(item.get("relation_type") or "").strip()
                and str(item.get("fact") or "").strip()
            ]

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
            # attributes 嵌套 dict 用扁平化展开（parent_child 键），
            # 其他字段若整体是 dict/list 嵌套也转 JSON 字符串兜底。
            def _sanitize_value(val: Any) -> Any:
                if isinstance(val, dict):
                    return json.dumps(val, ensure_ascii=False)
                if isinstance(val, list) and any(isinstance(x, (dict, list)) for x in val):
                    return json.dumps(val, ensure_ascii=False)
                return val

            for k, v in list(item.items()):
                if k == "attributes" and isinstance(v, dict):
                    # 嵌套属性扁平化：{"appearance": {"hair": "黑"}} → {"appearance_hair": "黑"}
                    item[k] = _flatten_attributes(v)
                else:
                    item[k] = _sanitize_value(v)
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


def _flatten_attributes(attrs: dict[str, Any]) -> dict[str, Any]:
    """嵌套属性扁平化：`{"appearance": {"hair": "黑"}}` → `{"appearance_hair": "黑"}`。

    替代「转 JSON 字符串」的粗暴方案——Neo4j 属性只接受 primitive，
    但把嵌套 dict 转成字符串会让下游（角色档案 / 一致性检查 / 记忆注入）
    读到的是一坨不可查询的文本。这里把嵌套键展开为 `parent_child`
    平铺键，既满足 Neo4j 约束，又保留结构化语义。

    规则：
    - primitive（str/int/float/bool/None）原样保留
    - dict 递归展开为 `parent_child` 键
    - list：全 primitive 保留；含对象/嵌套列表则转 JSON 字符串（Neo4j 不支持）
    """
    out: dict[str, Any] = {}
    for key, val in attrs.items():
        if isinstance(val, dict):
            for sub_key, sub_val in _flatten_attributes(val).items():
                out[f"{key}_{sub_key}"] = sub_val
        elif isinstance(val, list):
            if any(isinstance(x, (dict, list)) for x in val):
                out[key] = json.dumps(val, ensure_ascii=False)
            else:
                out[key] = val
        else:
            out[key] = val
    return out


def _flatten_attributes_result(
    result: Any,
    allowed_fields: set[str] | None = None,
) -> dict[str, Any]:
    """attributes 提取结果的扁平化：保留结构化语义，仅拆嵌套。

    Graphiti 按 Pydantic 实体模型期望结构化属性，LLM 返回的嵌套对象
    （{"appearance": {"hair": "黑"}}）需要落库为 Neo4j primitive——
    扁平化为 `appearance_hair` 而不是转 JSON 字符串，保住可查询性。
    """
    if not isinstance(result, dict):
        return {"value": result if isinstance(result, (str, int, float, bool)) or result is None else json.dumps(result, ensure_ascii=False)}
    # Some compatible endpoints wrap structured attributes in an additional
    # `attributes` object. Graphiti expects entity fields at the top level.
    wrapped = result.get("attributes")
    if isinstance(wrapped, dict):
        result = {**{k: v for k, v in result.items() if k != "attributes"}, **wrapped}
    flattened = _flatten_attributes(result)
    if allowed_fields is not None:
        flattened = {k: v for k, v in flattened.items() if k in allowed_fields}
    return flattened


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
        max_tokens: int = _GRAPH_EXTRACTION_MAX_TOKENS,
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
            # 每次 Graphiti 提取会调用 LLM 多次，必须显式限制单次等待。
            # 使用系统网络环境：用户的火山端点在当前 Mac 上经系统代理
            # 3-7 秒可达，强制 trust_env=False 曾出现 DNS ConnectError，两段
            # 正文因此全部失败。OpenAI SDK 仅保留 1 次内建重试，避免再与
            # 项目外层的 4 次重试相乘。
            request_timeout = httpx.Timeout(
                connect=20.0,
                read=120.0,
                write=60.0,
                pool=60.0,
            )
            self.client = AsyncOpenAI(
                api_key=config.api_key,
                base_url=config.base_url,
                timeout=request_timeout,
                max_retries=1,
                http_client=httpx.AsyncClient(
                    trust_env=True,
                    timeout=request_timeout,
                ),
            )
        else:
            self.client = client

    async def _chat_completion_with_retry(self, **kwargs: Any):
        """只使用 SDK 内建短重试的 chat.completions.create 调用。

        SDK 超时会抛 APITimeoutError，Graphiti 会直接向上抛；不能在这里
        再包 asyncio.wait_for，否则通用 TimeoutError 会被 Graphiti 当成格式
        错误重试多轮。
        """
        return await self.client.chat.completions.create(**kwargs)

    async def _create_completion(
        self,
        model: str,
        messages: list[ChatCompletionMessageParam],
        temperature: float | None,
        max_tokens: int,
        response_model: type[BaseModel] | None = None,
        reasoning: str | None = None,
        verbosity: str | None = None,
    ):
        """兼容端点的普通 JSON 调用，强制关闭推理输出。"""
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": min(max_tokens, self.max_tokens),
            "response_format": {"type": "json_object"},
            "extra_body": _DISABLE_THINKING,
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        return await self._chat_completion_with_retry(**kwargs)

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
        # Graphiti 的边提示包含大量候选关系类型。部分兼容端点会接受简单
        # json_schema 探测，却在这个大 schema 上返回自然语言，随后触发一次
        # 慢速降级重试。边对象仍由 _parse_llm_json + Pydantic 校验，直接使用
        # json_object 可以保留 relation_type/fact，同时避免这次重复请求。
        mode_token = None
        if prompt_name == "extract_edges.edge" and self.extraction_mode == "json_schema":
            mode_token = _EXTRACTION_MODE_OVERRIDE.set("json_object")
        try:
            result = await super().generate_response(
                messages,
                response_model=response_model,
                max_tokens=max_tokens,
                model_size=model_size,
                group_id=group_id,
                prompt_name=prompt_name,
                attribute_extraction=attribute_extraction,
            )
        finally:
            if mode_token is not None:
                _EXTRACTION_MODE_OVERRIDE.reset(mode_token)
        if attribute_extraction:
            # 属性提取无论走哪条 provider 路径，都先解开兼容端点偶发返回的
            # {"attributes": {...}} 包装，并保证 Neo4j 只收到 primitive 属性值。
            allowed_fields = set(response_model.model_fields) if response_model else None
            return _flatten_attributes_result(result, allowed_fields)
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

        extraction_mode = _EXTRACTION_MODE_OVERRIDE.get() or self.extraction_mode
        if extraction_mode == "json_object":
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
                max_tokens=min(effective_max_tokens, self.max_tokens),
                response_format=response_format,
                extra_body=_DISABLE_THINKING,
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
        # 部分本地模型（deepseek-v4-flash 经 Ollama 等）完全忽略 json_schema 约束，
        # 输出自由文本（如「实体提取结果：\n- 李强 — Character」）而非 JSON。
        # 此时静默解析成空结构会产出 0 实体——检测到整体非 JSON 则降级 json_object
        # 重试一次（json_object + 样例注入对这些模型有效，已实测验证）。
        # 判定必须用「整体清洗后能否解析」而非 _extract_json_substring：
        # 长文本的自由输出里可能恰好包含成对的 {} / []（markdown/示例），
        # 用子串提取会误判为「有 JSON」而不降级，导致 0 实体。
        if raw_content and raw_content.strip():
            try:
                json.loads(_clean_json_content(raw_content))
                content_is_json = True
            except json.JSONDecodeError:
                content_is_json = False
            if not content_is_json:
                logger.warning(
                    "json_schema 模式输出非 JSON（模型可能忽略 response_format 约束），降级 json_object 重试: %s",
                    raw_content[:120],
                )
                self.extraction_mode = "json_object"
                return await self._create_json_object(
                    model, messages, temperature, effective_max_tokens, response_model
                )

        schema_hint = response_model.model_json_schema()
        parsed = _parse_llm_json(raw_content, schema_hint)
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
            max_tokens=min(max_tokens, self.max_tokens),
            response_format={"type": "json_object"},
            extra_body=_DISABLE_THINKING,
        )

        raw_content = response.choices[0].message.content if response.choices else ""
        parsed = _parse_llm_json(raw_content, schema_hint)
        if not parsed:
            logger.warning("json_object 模式解析失败，原始内容前500字符: %s", (raw_content or "")[:500])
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
