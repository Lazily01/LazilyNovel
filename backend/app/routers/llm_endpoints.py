"""LLM 端点 CRUD 路由：用户管理多个 LLM 服务端点（OpenAI 兼容）。

GET    /api/users/me/llm-endpoints                 列出全部
POST   /api/users/me/llm-endpoints                 新建
PATCH  /api/users/me/llm-endpoints/{id}            修改
DELETE /api/users/me/llm-endpoints/{id}            删除
POST   /api/users/me/llm-endpoints/{id}/activate   切换激活
POST   /api/users/me/llm-endpoints/{id}/test       测试连接（已保存端点）
POST   /api/users/me/llm-endpoints/test-connection  测试连接（未保存，直接传参数）
POST   /api/users/me/llm-endpoints/list-models     拉取服务商模型列表（辅助填 model 名）
"""
from __future__ import annotations

import datetime
import json
import logging
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.deps import get_current_user, get_db
from app.exceptions import BadRequest
from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
from shared.models.user import User
from app.services import llm_endpoint_service
from app.services.text_model import normalize_text_protocol
from shared.llm.errors import extract_error_reason

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/users/me/llm-endpoints",
    tags=["llm_endpoints"],
    dependencies=[Depends(get_current_user)],
)


# ─── DTO ───────────────────────────────────────────
class TestConnectionRequest(BaseModel):
    """无需保存端点即可测试连接。"""
    kind: LLMEndpointKind
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, min_length=1)
    endpoint_id: int | None = None
    service_id: int | None = None
    protocol: Literal["openai"] = "openai"  # OpenAI compatible only


class ListModelsRequest(BaseModel):
    """用 base_url + api_key 拉取该服务商下的可用模型列表。"""
    base_url: str = Field(min_length=1, max_length=500)
    api_key: str | None = Field(default=None, min_length=1, max_length=500)
    endpoint_id: int | None = None
    service_id: int | None = None
    protocol: Literal["openai"] = "openai"  # OpenAI compatible only


class LLMEndpointOut(BaseModel):
    service_id: int | None = None
    service_name: str | None = None
    id: int
    kind: Literal["text", "image", "embedding"]
    name: str
    base_url: str
    model: str
    is_active: bool
    sort_order: int
    api_key_masked: str  # 末 4 位脱敏，绝不返回明文
    created_at: datetime.datetime
    updated_at: datetime.datetime
    extraction_mode: str = "json_schema"
    protocol: Literal["openai"] = "openai"
    max_output_tokens: int | None = None
    # 探测出的模型能力（能否关思考等）。前端据此显示能力胶囊，不让用户手填。
    capabilities: dict | None = None

    model_config = {"from_attributes": True}

    @classmethod
    def from_orm_safe(cls, e: LLMEndpoint) -> "LLMEndpointOut":
        key = llm_endpoint_service.decode_api_key(e)
        return cls(
            id=e.id,
            service_id=e.service_id,
            service_name=e.service.name if e.service else None,
            kind=e.kind.value,
            name=e.name,
            base_url=e.base_url,
            model=e.model,
            is_active=e.is_active,
            sort_order=e.sort_order,
            api_key_masked=("*" * max(0, len(key) - 4) + key[-4:]) if key else "",
            created_at=e.created_at,
            updated_at=e.updated_at,
            extraction_mode=getattr(e, "extraction_mode", "json_schema"),
            protocol=normalize_text_protocol(getattr(e, "protocol", "openai")),
            max_output_tokens=getattr(e, "max_output_tokens", None),
            capabilities=getattr(e, "capabilities", None),
        )


class LLMEndpointCreate(BaseModel):
    kind: LLMEndpointKind
    name: str = Field(min_length=1, max_length=60)
    base_url: str = Field(min_length=1, max_length=255)
    model: str = Field(min_length=1, max_length=120)
    api_key: str | None = Field(default=None, min_length=1)
    source_endpoint_id: int | None = None
    is_active: bool = False
    extraction_mode: str = "json_schema"
    protocol: Literal["openai"] = "openai"  # OpenAI compatible only
    # 该模型单次最大输出 tokens；None = 未配置（走全局兜底上限）
    max_output_tokens: int | None = Field(default=None, ge=1024, le=1_000_000)


class LLMEndpointPatch(BaseModel):
    name: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None  # 空 / None = 不改
    extraction_mode: str | None = None
    protocol: Literal["openai"] | None = None  # OpenAI compatible only
    max_output_tokens: int | None = Field(default=None, ge=0, le=1_000_000)  # 0 = 清除配置


# ─── Routes ───────────────────────────────────────
@router.get("", response_model=list[LLMEndpointOut])
def list_(
    kind: Literal["text", "image", "embedding"] | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kind_enum = LLMEndpointKind(kind) if kind else None
    items = llm_endpoint_service.list_endpoints(db, user.id, kind_enum)
    return [LLMEndpointOut.from_orm_safe(e) for e in items]


@router.post("", response_model=LLMEndpointOut)
def create_(
    body: LLMEndpointCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    source = None
    key = body.api_key
    if body.source_endpoint_id is not None:
        source = llm_endpoint_service.get_owned(db, user.id, body.source_endpoint_id)
        if not key:
            if body.base_url.strip().rstrip('/') != source.base_url.strip().rstrip('/') or normalize_text_protocol(body.protocol) != normalize_text_protocol(source.protocol):
                raise BadRequest("复用密钥时地址与协议必须保持一致")
            key = llm_endpoint_service.decode_api_key(source)
    if not key:
        raise BadRequest("请填写 API Key")
    e = llm_endpoint_service.create(
        db,
        user.id,
        kind=LLMEndpointKind(body.kind),
        name=body.name,
        base_url=body.base_url,
        model=body.model,
        api_key=key,
        is_active=body.is_active,
        extraction_mode=body.extraction_mode,
        protocol=body.protocol,
        max_output_tokens=body.max_output_tokens,
        service=source.service if source and source.kind == body.kind and source.base_url == body.base_url.rstrip("/") and not body.api_key else None,
    )
    if body.is_active:
        _invalidate_analyzer_llm()
    return LLMEndpointOut.from_orm_safe(e)


@router.patch("/{endpoint_id}", response_model=LLMEndpointOut)
def patch_(
    endpoint_id: int,
    body: LLMEndpointPatch,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    e = llm_endpoint_service.update(
        db,
        user.id,
        endpoint_id,
        name=body.name,
        base_url=body.base_url,
        model=body.model,
        api_key=body.api_key,
        extraction_mode=body.extraction_mode,
        protocol=body.protocol,
        max_output_tokens=body.max_output_tokens,
    )
    # 端点配置变了：失效分析引擎缓存的 client / embedding 函数，
    # 并后台重探上下文窗口（下次分析立即用新配置）。
    _invalidate_analyzer_llm()
    return LLMEndpointOut.from_orm_safe(e)


def _invalidate_analyzer_llm() -> None:
    """主应用端点配置变化后，通知分析引擎重置 LLM 缓存（联动）。"""
    import asyncio

    try:
        from src.infra.llm_client import invalidate_llm_client
        from src.services.embedding_service import invalidate_embedding_fn

        invalidate_llm_client()
        invalidate_embedding_fn()

        async def _redetect() -> None:
            try:
                from src.infra.context_budget import detect_and_update_context_window
                await detect_and_update_context_window()
            except Exception:
                pass

        try:
            asyncio.get_running_loop()
            spawn(_redetect(), name="redetect-context-window")
        except RuntimeError:
            pass  # 无事件循环（测试环境），跳过重探测
    except ImportError:
        pass  # 分析引擎未挂载（如独立运行的主应用），无联动需求
    except Exception as exc:  # noqa: BLE001
        logger.warning("分析引擎缓存失效跳过: %s", exc)


@router.delete("/{endpoint_id}")
def delete_(
    endpoint_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    llm_endpoint_service.delete(db, user.id, endpoint_id)
    _invalidate_analyzer_llm()
    return {"ok": True}


@router.post("/{endpoint_id}/activate", response_model=LLMEndpointOut)
def activate_(
    endpoint_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    e = llm_endpoint_service.activate(db, user.id, endpoint_id)
    # 联动：分析引擎按 endpoint_id 缓存 client，切换激活端点后立即失效重建
    _invalidate_analyzer_llm()
    return LLMEndpointOut.from_orm_safe(e)


@router.post("/list-models")
async def list_models(
    body: ListModelsRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """用 base_url + api_key 拉取该服务商下的可用模型列表（GET /models）。

    供前端「拉取模型」按钮使用：填一次 base_url + key，就能看到服务商全部模型，
    不用手写 model 名。key 只在后端使用，不回传给浏览器。
    编辑已有端点且前端没传 key 时，可用 endpoint_id 从库中解出已保存的 key。
    """
    key = body.api_key
    if body.service_id is not None:
        from app.routers.llm_services import owned
        from app.core.security import decode_secret_safe
        service = owned(db, user.id, body.service_id)
        if not key:
            if body.base_url.strip().rstrip('/') != service.base_url.rstrip('/'):
                return {"ok": False, "message": "地址已改变，请填写对应的 API Key"}
            key = decode_secret_safe(service.api_key_enc)
    if not key and body.endpoint_id:
        e = llm_endpoint_service.get_owned(db, user.id, body.endpoint_id)
        # 表单允许先改 URL/协议再拉模型；此时不能把旧服务商的已存密钥
        # 自动发送到新地址。换服务商必须显式输入对应的新密钥。
        if (
            body.base_url.strip().rstrip("/") != e.base_url.strip().rstrip("/")
            or normalize_text_protocol(body.protocol)
            != normalize_text_protocol(getattr(e, "protocol", "openai"))
        ):
            return {"ok": False, "message": "端点地址或协议已更改，请填写对应的 API Key"}
        key = llm_endpoint_service.decode_api_key(e)
    if not key:
        return {"ok": False, "message": "缺少 API Key，请填写或选择已保存的端点"}
    return await _list_models(body.base_url, key, body.protocol)


class WritingNotesIn(BaseModel):
    writing_notes: str = Field(default="", max_length=300)


@router.put("/{endpoint_id}/writing-notes", response_model=LLMEndpointOut)
def update_writing_notes_(
    endpoint_id: int,
    body: WritingNotesIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """更新该文本端点的「模型专属避坑备忘」（写入 capabilities.writing_notes，零迁移）。"""
    e = llm_endpoint_service.get_owned(db, user.id, endpoint_id)
    if e.kind != LLMEndpointKind.text:
        raise BadRequest("目前只支持为文本端点配置写作备忘")
    caps = dict(getattr(e, "capabilities", None) or {})
    notes = " ".join((body.writing_notes or "").split())[:300]
    if notes:
        caps["writing_notes"] = notes
    else:
        caps.pop("writing_notes", None)
    e.capabilities = caps
    db.commit()
    db.refresh(e)
    return LLMEndpointOut.from_orm_safe(e)


@router.post("/{endpoint_id}/probe")
async def probe_(
    endpoint_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """探测该端点的**模型能力**并写回 `capabilities`（模型事实存数据，不靠 if 分支猜）。

    与 `/{id}/test` 的分工：
    - `/test` 只验「连通 + key 有效」；
    - 本接口回答「这个模型到底能什么」：能否关思考、默认是否先思考、
      单次最大输出、模型列表可不可拉、结构化输出等级。

    探测结果写进 `llm_endpoints.capabilities`，主链路
    （`text_model._apply_thinking_policy` → `shared/llm/quirks.resolve_quirk`）据此
    决定发不发 thinking 参数。成本：4~5 个微型请求，秒级。

    为什么要它：同一个 base_url + 同一个 Key 只换模型名，`thinking:{type:disabled}`
    的行为就完全不同（glm-5.3-flash 400 拒绝 / deepseek-v4-* 接受）——
    这类差异不该由用户手填，也不该由 base_url 字符串猜。
    """
    e = llm_endpoint_service.get_owned(db, user.id, endpoint_id)
    key = llm_endpoint_service.decode_api_key(e)
    if not key:
        return JSONResponse(
            status_code=400, content={"ok": False, "message": "API Key 解密失败，请重新填写"}
        )
    if e.kind != LLMEndpointKind.text:
        return JSONResponse(
            status_code=400, content={"ok": False, "message": "目前只支持探测文本端点"}
        )

    from app.services import llm_probe

    result = await llm_probe.probe_text_endpoint(
        base_url=e.base_url,
        model=e.model,
        api_key=key,
        protocol=getattr(e, "protocol", "openai"),
    )
    if result.get("ok"):
        # 只合并**有信息量**的结果：探测项失败时为 None，若直接 update 会用 None
        # 覆盖掉上次探到的正确值（实测：批量连打触发限流后，7 个端点的
        # disable_thinking 全被写成 None）。None 只表示「本次没探到」，不表示「没有」。
        fresh = {k: v for k, v in (result.get("capabilities") or {}).items() if v is not None}
        caps = dict(getattr(e, "capabilities", None) or {})
        caps.update(fresh)
        e.capabilities = caps
        # 输出上限的写法必须区分语义，否则会把上限调低、静默截断长章节：
        #   · ceiling（上游明确拒绝后解析出的数字）→ 权威，可上调也可下调；
        #   · floor（只说「至少这么大」）→ 只允许往上抬，绝不允许把已有上限调低。
        e.max_output_tokens = llm_probe.decide_max_output_tokens(
            getattr(e, "max_output_tokens", None),
            floor=result.get("max_output_floor"),
            ceiling=result.get("max_output_ceiling"),
        )
        # ⚠️ 事实说明：extraction_mode 目前**全仓没有消费者**（写了没人读），
        # 这里写的是真值，供将来接线时使用，不代表它已经在生效。
        level = caps.get("structured_output")
        if level in ("json_schema", "json_object", "prompt"):
            e.extraction_mode = level
        db.commit()
        db.refresh(e)
    return {**result, "endpoint_id": e.id, "model": e.model, "name": e.name, "max_output_tokens": e.max_output_tokens}


@router.post("/test-connection")
async def test_connection(body: TestConnectionRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Test the current form; resolve a saved secret only after ownership validation."""
    key = body.api_key
    if body.service_id is not None:
        from app.routers.llm_services import owned
        from app.core.security import decode_secret_safe
        service = owned(db, user.id, body.service_id)
        if not key:
            if body.base_url.strip().rstrip('/') != service.base_url.rstrip('/'):
                return {"ok": False, "message": "地址已改变，请填写对应的 API Key"}
            key = decode_secret_safe(service.api_key_enc)
    if body.endpoint_id is not None:
        endpoint = llm_endpoint_service.get_owned(db, user.id, body.endpoint_id)
        if not key:
            if body.base_url.strip().rstrip('/') != endpoint.base_url.strip().rstrip('/') or normalize_text_protocol(body.protocol) != normalize_text_protocol(endpoint.protocol):
                return {"ok": False, "message": "地址或协议已改变，请填写对应的 API Key"}
            key = llm_endpoint_service.decode_api_key(endpoint)
    if not key:
        raise BadRequest("请填写 API Key")
    if body.kind == LLMEndpointKind.text:
        return await _test_text(body.base_url, body.model, key, body.protocol)
    if body.kind == LLMEndpointKind.embedding:
        return await _test_embedding(body.base_url, body.model, key)
    return await _test_image(body.base_url, key, body.model)


@router.post("/{endpoint_id}/test")
async def test_(
    endpoint_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """对端点做一次最小请求验证连通性 + key 有效性。
    text 端点：POST /chat/completions 验证文本输出。
    image 端点：POST /images/generations 验证图像返回。
    """
    e = llm_endpoint_service.get_owned(db, user.id, endpoint_id)
    key = llm_endpoint_service.decode_api_key(e)
    if not key:
        return JSONResponse(status_code=400, content={"ok": False, "message": "API Key 解密失败，请重新填写"})

    if e.kind == LLMEndpointKind.text:
        result = await _test_text(e.base_url, e.model, key, getattr(e, "protocol", "openai"))
        # 探测结果回写 capabilities：模型事实存数据，消费方不再按 base_url 猜
        if result.get("ok") and (
            result.get("json_schema_supported") is not None
            or result.get("reranker_supported") is not None
        ):
            caps = dict(getattr(e, "capabilities", None) or {})
            if result.get("json_schema_supported") is not None:
                caps["json_schema_supported"] = result["json_schema_supported"]
            if result.get("reranker_supported") is not None:
                caps["reranker_supported"] = result["reranker_supported"]
            e.capabilities = caps
            db.commit()
        return result
    if e.kind == LLMEndpointKind.embedding:
        return await _test_embedding(e.base_url, e.model, key)
    return await _test_image(e.base_url, key, e.model)


def _upstream_failure_message(resp: httpx.Response) -> str:
    """上游返回非预期状态码时的统一文案：只报状态码 + 上游自述原因。

    base_url 由用户填写、可指向任意地址，因此不能把原始响应体回显给调用方
    （SSRF 探测的读取通道）。完整响应体写服务端日志，便于作者自查配置。
    """
    reason = extract_error_reason(resp.text)
    if reason:
        return f"HTTP {resp.status_code}: {reason}"
    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip()
    logger.warning(
        "上游 %s 返回 HTTP %s，响应体非标准错误格式（content-type=%s）",
        resp.url, resp.status_code, ctype or "无",
    )
    return (
        f"HTTP {resp.status_code}：上游未返回标准错误信息"
        f"（content-type={ctype or '无'}），详情见服务端日志"
    )


async def _test_text(base_url: str, model: str, api_key: str, protocol: Literal["openai"] = "openai") -> dict:
    """测试文本端点连通性。仅支持 OpenAI 兼容协议。"""
    base_url = base_url.rstrip("/")
    try:
        protocol = normalize_text_protocol(protocol)
    except BadRequest as exc:
        return {"ok": False, "message": str(exc)}

    url = f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code == 200:
            # 连通性 OK → 额外探测 json_schema 支持（图谱构建用）：
            # 不支持 json_schema 的模型（豆包/GLM 等）会导致图谱灌入全部失败，
            # 必须在测试阶段就暴露，而不是等同步作品记忆时才发现。
            json_schema_supported: bool | None = None
            reranker_supported: bool | None = None
            probe_payload = {
                "model": model,
                "messages": [{"role": "user", "content": "ping"}],
                # 推理模型可能先消耗 completion budget 输出 reasoning；设为 1
                # 会得到 HTTP 200 + 空 content，不能据此判断 json_schema 不支持。
                "max_tokens": 256,
                "stream": False,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "probe",
                        "schema": {
                            "type": "object",
                            "properties": {"ok": {"type": "boolean"}},
                            "required": ["ok"],
                            "additionalProperties": False,
                        },
                        "strict": True,
                    },
                },
                "thinking": {"type": "disabled"},
            }
            try:
                async with httpx.AsyncClient(timeout=15) as probe_client:
                    probe = await probe_client.post(url, json=probe_payload, headers=headers)
                if probe.status_code == 200:
                    try:
                        probe_json = probe.json()
                        content = (
                            probe_json.get("choices", [{}])[0]
                            .get("message", {})
                            .get("content", "")
                        )
                        parsed = json.loads(content)
                        json_schema_supported = parsed.get("ok") is True
                    except (ValueError, TypeError, IndexError, AttributeError):
                        json_schema_supported = False
                else:
                    json_schema_supported = False
            except Exception:
                json_schema_supported = False

            # reranker 参数探测（图谱检索重排序用）：
            # Graphiti 的 OpenAIRerankerClient 硬编码 logprobs/top_logprobs/logit_bias，
            # 推理模型（DeepSeek-R1 等）拒绝这些参数会 400 + 重试风暴 → 检索超时。
            # 必须在测试阶段就暴露，而不是等作者点分析时才发现。
            reranker_payload = {
                "model": model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
                "stream": False,
                "logprobs": True,
                "top_logprobs": 2,
                "logit_bias": {"6432": 1, "7983": 1},
            }
            try:
                async with httpx.AsyncClient(timeout=15) as probe_client:
                    probe2 = await probe_client.post(url, json=reranker_payload, headers=headers)
                reranker_supported = probe2.status_code == 200
            except Exception:
                reranker_supported = False

            warnings: list[str] = []
            if json_schema_supported is False:
                warnings.append(
                    "该模型不支持 json_schema 格式：图谱构建将使用兼容模式（json_object），提取质量略低但可用。"
                )
            if reranker_supported is False:
                warnings.append(
                    "该模型不支持图谱检索重排序（推理模型常见）：检索将使用基础模式，精度略降但可用。"
                )
            return {
                "ok": True,
                "message": "连接成功",
                "json_schema_supported": json_schema_supported,
                "reranker_supported": reranker_supported,
                "warning": "; ".join(warnings) if warnings else None,
            }
        if resp.status_code in (401, 403):
            return {"ok": False, "message": f"API Key 无效（HTTP {resp.status_code}）"}
        if resp.status_code == 404:
            return {"ok": False, "message": f"模型 {model} 不存在或接口路径错误"}
        return {"ok": False, "message": _upstream_failure_message(resp)}
    except httpx.TimeoutException:
        return {"ok": False, "message": "请求超时（15s）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"连接异常（{type(exc).__name__}）: {exc!r}"}


async def _test_embedding(base_url: str, model: str, api_key: str) -> dict:
    """测试 embedding 端点。

    OpenAI 兼容：POST {base_url}/embeddings，payload = {"model", "input"}
    Ollama 原生：POST {base_url}/api/embeddings，payload = {"model", "prompt"}
    自动检测 base_url 含 11434 + localhost 时切到 Ollama 原生接口。
    """
    is_ollama = "11434" in base_url and ("localhost" in base_url or "127.0.0.1" in base_url)

    if is_ollama:
        path = f"{base_url.rstrip('/')}/api/embeddings"
        payload = {"model": model, "prompt": "ping"}
        headers: dict[str, str] = {"Content-Type": "application/json"}
    else:
        path = f"{base_url.rstrip('/')}/embeddings"
        payload = {"model": model, "input": "ping"}
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(path, json=payload, headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            if is_ollama:
                emb = data.get("embedding", [])
                if emb:
                    return {"ok": True, "message": f"连接成功，向量维度 {len(emb)}"}
                return {"ok": False, "message": "返回格式异常：缺少 embedding"}
            if data.get("data") and len(data["data"]) > 0:
                emb = data["data"][0].get("embedding", [])
                import math
                if not isinstance(emb, list) or not emb or not all(type(v) in (int, float) and math.isfinite(v) for v in emb):
                    return {"ok": False, "message": "返回格式异常：向量为空或含无效数值"}
                dim = len(emb)
                return {"ok": True, "message": f"连接成功，向量维度 {dim}"}
            return {"ok": False, "message": "返回格式异常：缺少 embedding data"}
        if resp.status_code in (401, 403):
            return {"ok": False, "message": f"API Key 无效（HTTP {resp.status_code}）"}
        if resp.status_code == 404:
            return {"ok": False, "message": f"模型 {model} 不存在或接口路径错误"}
        return {"ok": False, "message": _upstream_failure_message(resp)}
    except httpx.TimeoutException:
        return {"ok": False, "message": "请求超时（15s）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"连接异常（{type(exc).__name__}）: {exc!r}"}


async def _test_image(base_url: str, api_key: str, model: str) -> dict:
    """An image test must request an image; model discovery is not a generation test."""
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{base_url.rstrip('/')}/images/generations", headers=headers,
                json={"model": model, "prompt": "A small black dot on a plain white background.", "n": 1})
        if resp.status_code != 200:
            return {"ok": False, "message": f"图像测试失败（HTTP {resp.status_code}）"}
        data = resp.json().get("data")
        valid = isinstance(data, list) and any(isinstance(item, dict) and (item.get("url") or item.get("b64_json")) for item in data)
        return {"ok": bool(valid), "message": "图像接口已返回图像结果" if valid else "返回格式异常：未返回图像结果"}
    except httpx.TimeoutException:
        return {"ok": False, "message": "图像测试超时（120s）"}
    except Exception as exc:
        return {"ok": False, "message": f"图像测试异常（{type(exc).__name__}）"}


async def _list_models(base_url: str, api_key: str, protocol: Literal["openai"] = "openai") -> dict:
    """拉取服务商下的模型列表（GET /models）。

    返回 {"ok": True, "models": [str, ...]}，兼容 OpenAI / Ollama 常见格式。
    key 仅用于服务端鉴权，不会返回给前端。
    """
    base_url = base_url.rstrip("/")
    try:
        protocol = normalize_text_protocol(protocol)
    except BadRequest as exc:
        return {"ok": False, "message": str(exc)}

    url = f"{base_url}/models"
    headers = {"Authorization": f"Bearer {api_key}"}

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(url, headers=headers)
        if resp.status_code in (401, 403):
            return {"ok": False, "message": f"模型列表鉴权失败或无访问权限（HTTP {resp.status_code}），可手动填写模型后单独测试"}
        if resp.status_code == 404:
            # 有些服务商不开 /models；退回 base_url 再试一次
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    fallback = await client.get(f"{base_url}/models", headers=headers)
                if fallback.status_code == 200:
                    resp = fallback
                else:
                    return {"ok": False, "message": "该服务商不支持模型列表接口（/models 返回 404），请手动填写模型名"}
            except Exception:
                return {"ok": False, "message": "该服务商不支持模型列表接口（/models 返回 404），请手动填写模型名"}
        if resp.status_code != 200:
            return {"ok": False, "message": _upstream_failure_message(resp)}

        data = resp.json()
        # OpenAI 兼容：{"data": [{"id": "..."}]}
        items = data.get("data", []) if isinstance(data, dict) else []
        if not isinstance(items, list):
            return {"ok": False, "message": "返回格式异常：缺少 data 列表"}

        ids: list[str] = []
        for it in items:
            if isinstance(it, str):
                ids.append(it)
            elif isinstance(it, dict):
                mid = it.get("id")
                if isinstance(mid, str):
                    ids.append(mid)
        # 去重保序
        seen: set[str] = set()
        unique: list[str] = []
        for mid in ids:
            if mid not in seen:
                seen.add(mid)
                unique.append(mid)

        if not unique:
            return {"ok": False, "message": "接口返回的模型列表为空，请手动填写模型名"}
        return {"ok": True, "models": unique, "count": len(unique)}
    except httpx.TimeoutException:
        return {"ok": False, "message": "请求超时（20s）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"连接异常（{type(exc).__name__}）: {exc!r}"}


# ─── 思考模式(用户级) ───────────────────────────

class ThinkingModeIn(BaseModel):
    budget: int = Field(2048, ge=0, le=16384)


@router.get("/thinking-mode")
def get_thinking_mode(user: User = Depends(get_current_user)):
    """当前思考模式预算(0=关闭思考)。"""
    return {"budget": user.thinking_budget}


@router.put("/thinking-mode")
def set_thinking_mode(
    body: ThinkingModeIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """设置思考模式:budget=0 关闭, 1024~16384 为思考强度预算(越高思考越充分, 越慢越贵)。"""
    if body.budget not in (0, 1024, 2048, 4096, 8192, 16384):
        raise BadRequest("budget 仅支持 0/1024/2048/4096/8192/16384")
    user.thinking_budget = body.budget
    db.add(user)
    db.commit()
    return {"budget": body.budget}
