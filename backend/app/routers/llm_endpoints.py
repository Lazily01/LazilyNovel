"""LLM 端点 CRUD 路由：用户管理多个 LLM 服务端点（OpenAI 兼容 / Anthropic 原生）。

GET    /api/users/me/llm-endpoints                 列出全部
POST   /api/users/me/llm-endpoints                 新建
PATCH  /api/users/me/llm-endpoints/{id}            修改
DELETE /api/users/me/llm-endpoints/{id}            删除
POST   /api/users/me/llm-endpoints/{id}/activate   切换激活
POST   /api/users/me/llm-endpoints/{id}/test       测试连接（已保存端点）
POST   /api/users/me/llm-endpoints/test-connection  测试连接（未保存，直接传参数）
"""
from __future__ import annotations

import datetime
import json
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.deps import get_current_user, get_db
from app.exceptions import BadRequest
from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
from app.models.user import User
from app.services import llm_endpoint_service
from app.services.text_model import normalize_text_protocol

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
    api_key: str = Field(min_length=1)
    protocol: str = "openai"  # openai | anthropic

class LLMEndpointOut(BaseModel):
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
    protocol: str = "openai"

    model_config = {"from_attributes": True}

    @classmethod
    def from_orm_safe(cls, e: LLMEndpoint) -> "LLMEndpointOut":
        key = llm_endpoint_service.decode_api_key(e)
        return cls(
            id=e.id,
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
        )


class LLMEndpointCreate(BaseModel):
    kind: LLMEndpointKind
    name: str = Field(min_length=1, max_length=60)
    base_url: str = Field(min_length=1, max_length=255)
    model: str = Field(min_length=1, max_length=120)
    api_key: str = Field(min_length=1)
    is_active: bool = False
    extraction_mode: str = "json_schema"
    protocol: str = "openai"  # openai | anthropic


class LLMEndpointPatch(BaseModel):
    name: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None  # 空 / None = 不改
    extraction_mode: str | None = None
    protocol: str | None = None  # openai | anthropic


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
    e = llm_endpoint_service.create(
        db,
        user.id,
        kind=LLMEndpointKind(body.kind),
        name=body.name,
        base_url=body.base_url,
        model=body.model,
        api_key=body.api_key,
        is_active=body.is_active,
        extraction_mode=body.extraction_mode,
        protocol=body.protocol,
    )
    if body.is_active:
        _invalidate_analyzer_llm()
    return LLMEndpointOut.from_orm_safe(e)


@router.patch("/{endpoint_id}", response_model=LLMEndpointOut)
async def patch_(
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
async def activate_(
    endpoint_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    e = llm_endpoint_service.activate(db, user.id, endpoint_id)
    # 联动：分析引擎按 endpoint_id 缓存 client，切换激活端点后立即失效重建
    _invalidate_analyzer_llm()
    return LLMEndpointOut.from_orm_safe(e)


@router.post("/test-connection")
async def test_connection(body: TestConnectionRequest):
    """直接用参数测试端点连通性，无需先保存。

    支持 text / image / embedding 三种类型。
    """
    if body.kind == LLMEndpointKind.text:
        return await _test_text(body.base_url, body.model, body.api_key, body.protocol)
    if body.kind == LLMEndpointKind.embedding:
        return await _test_embedding(body.base_url, body.model, body.api_key)
    return await _test_image(body.base_url, body.api_key)


@router.post("/{endpoint_id}/test")
async def test_(
    endpoint_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """对端点做一次最小请求验证连通性 + key 有效性。
    text 端点：POST /chat/completions max_tokens=1
    image 端点：GET /models（兼容大多数实现，404 也视为"key 已发但无法验证"）
    """
    e = llm_endpoint_service.get_owned(db, user.id, endpoint_id)
    key = llm_endpoint_service.decode_api_key(e)
    if not key:
        return JSONResponse(status_code=400, content={"ok": False, "message": "API Key 解密失败，请重新填写"})

    if e.kind == LLMEndpointKind.text:
        return await _test_text(e.base_url, e.model, key, getattr(e, "protocol", "openai"))
    if e.kind == LLMEndpointKind.embedding:
        return await _test_embedding(e.base_url, e.model, key)
    return await _test_image(e.base_url, key)


async def _test_text(base_url: str, model: str, api_key: str, protocol: str = "openai") -> dict:
    """测试文本端点连通性。支持 OpenAI 兼容和 Anthropic 原生协议。"""
    base_url = base_url.rstrip("/")
    try:
        protocol = normalize_text_protocol(protocol)
    except BadRequest as exc:
        return {"ok": False, "message": str(exc)}

    if protocol == "anthropic":
        # Anthropic 原生：POST /v1/messages
        url = f"{base_url[:-3]}/v1/messages" if base_url.endswith("/v1") else f"{base_url}/v1/messages"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        }
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
    else:
        # OpenAI 兼容：POST /chat/completions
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
            if protocol != "anthropic":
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
                    "extra_body": {"thinking": {"type": "disabled"}},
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
        return {"ok": False, "message": f"HTTP {resp.status_code}: {resp.text[:200]}"}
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
                dim = len(data["data"][0].get("embedding", []))
                return {"ok": True, "message": f"连接成功，向量维度 {dim}"}
            return {"ok": False, "message": "返回格式异常：缺少 embedding data"}
        if resp.status_code in (401, 403):
            return {"ok": False, "message": f"API Key 无效（HTTP {resp.status_code}）"}
        if resp.status_code == 404:
            return {"ok": False, "message": f"模型 {model} 不存在或接口路径错误"}
        return {"ok": False, "message": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    except httpx.TimeoutException:
        return {"ok": False, "message": "请求超时（15s）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"连接异常（{type(exc).__name__}）: {exc!r}"}


async def _test_image(base_url: str, api_key: str) -> dict:
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{base_url}/models", headers=headers)
        if resp.status_code == 200:
            return {"ok": True, "message": "连接成功"}
        if resp.status_code in (401, 403):
            return {"ok": False, "message": f"API Key 无效（HTTP {resp.status_code}）"}
        if resp.status_code == 404:
            return {"ok": True, "message": "Key 已发送，但接口不支持 /models 探测，无法 100% 确认有效性"}
        return {"ok": False, "message": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    except httpx.TimeoutException:
        return {"ok": False, "message": "请求超时（15s）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"连接异常（{type(exc).__name__}）: {exc!r}"}
