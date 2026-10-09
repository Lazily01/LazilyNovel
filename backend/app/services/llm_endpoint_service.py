"""LLM 端点 service：管理 user 的多个 LLM 服务端点。

封装：
- 读用户激活端点
- CRUD（创建、修改、删除、激活切换、调整顺序）
- 业务规则：每用户每 kind 至多一个 is_active=true；删除激活的会自动激活第一条
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.security import decode_secret_safe, encrypt_secret
from app.exceptions import BadRequest, NotFound
from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind, LLMService
from app.services.text_model import normalize_text_protocol


# ─── 查询 ──────────────────────────────────────────
def list_endpoints(db: Session, user_id: int, kind: LLMEndpointKind | None = None) -> list[LLMEndpoint]:
    q = db.query(LLMEndpoint).filter(LLMEndpoint.user_id == user_id)
    if kind is not None:
        q = q.filter(LLMEndpoint.kind == kind)
    return q.order_by(LLMEndpoint.kind, LLMEndpoint.service_id, LLMEndpoint.sort_order, LLMEndpoint.id).all()


def get_active(db: Session, user_id: int, kind: LLMEndpointKind) -> LLMEndpoint | None:
    """返回当前激活的端点；没有则返回 None。"""
    return (
        db.query(LLMEndpoint)
        .filter(
            LLMEndpoint.user_id == user_id,
            LLMEndpoint.kind == kind,
            LLMEndpoint.is_active.is_(True),
        )
        .order_by(LLMEndpoint.id.desc())
        .first()
    )


def get_owned(db: Session, user_id: int, endpoint_id: int) -> LLMEndpoint:
    e = db.get(LLMEndpoint, endpoint_id)
    if not e or e.user_id != user_id:
        raise NotFound("端点不存在")
    return e


def decode_api_key(endpoint: LLMEndpoint) -> str:
    """解密返回明文 API key。失败返回空串。"""
    return decode_secret_safe(endpoint.api_key_enc) or ""


# ─── 写入 ──────────────────────────────────────────
def _next_sort_order(db: Session, user_id: int, kind: LLMEndpointKind) -> int:
    last = (
        db.query(LLMEndpoint)
        .filter(LLMEndpoint.user_id == user_id, LLMEndpoint.kind == kind)
        .order_by(LLMEndpoint.sort_order.desc())
        .first()
    )
    return (last.sort_order + 1) if last else 0


def create(
    db: Session,
    user_id: int,
    *,
    kind: LLMEndpointKind,
    name: str,
    base_url: str,
    model: str,
    api_key: str,
    is_active: bool = False,
    extraction_mode: str = "json_schema",
    protocol: str = "openai",
    max_output_tokens: int | None = None,
    service: LLMService | None = None,
) -> LLMEndpoint:
    name = (name or "").strip() or "未命名端点"
    base_url = (base_url or "").strip().rstrip("/")
    model = (model or "").strip()
    api_key = (api_key or "").strip()
    protocol = normalize_text_protocol(protocol)
    if not base_url:
        raise BadRequest("Base URL 不能为空")
    if not model:
        raise BadRequest("Model 不能为空")
    if not api_key:
        raise BadRequest("API Key 不能为空")
    if len(name) > 60:
        raise BadRequest("名称最长 60 字")
    if is_active:
        # 取消同 kind 其它激活
        _deactivate_others(db, user_id, kind, except_id=None)

    if service is None:
        service = LLMService(user_id=user_id, name=name, kind=kind.value,
                             base_url=base_url, api_key_enc=encrypt_secret(api_key))
        db.add(service)
        db.flush()
    service.revision = (service.revision or 0) + 1
    e = LLMEndpoint(
        user_id=user_id,
        kind=kind,
        name=name,
        service=service,
        model=model,
        is_active=is_active,
        sort_order=_next_sort_order(db, user_id, kind),
        extraction_mode=extraction_mode,
        protocol=protocol,
        max_output_tokens=max_output_tokens,
    )
    db.add(e)
    db.flush()

    # 如果用户当前 kind 没有任何激活，把这条自动设为 active
    if not is_active and not get_active(db, user_id, kind):
        e.is_active = True

    db.commit()
    db.refresh(e)
    return e


def update(
    db: Session,
    user_id: int,
    endpoint_id: int,
    *,
    name: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    extraction_mode: str | None = None,
    protocol: str | None = None,
    max_output_tokens: int | None = None,
) -> LLMEndpoint:
    e = get_owned(db, user_id, endpoint_id)
    old_identity = (e.base_url, e.model, e.protocol)
    if base_url is not None and base_url.strip().rstrip("/") != e.base_url and not (api_key and api_key.strip()):
        raise BadRequest("更换地址时请填写对应的 API Key")

    if name is not None:
        n = name.strip()
        if not n:
            raise BadRequest("名称不能为空")
        if len(n) > 60:
            raise BadRequest("名称最长 60 字")
        e.name = n
    if base_url is not None:
        u = base_url.strip().rstrip("/")
        if not u:
            raise BadRequest("Base URL 不能为空")
        e.base_url = u
    if model is not None:
        m = model.strip()
        if not m:
            raise BadRequest("Model 不能为空")
        e.model = m
    if api_key is not None:
        # 空字符串 = 不改（保护：不允许通过 PATCH 清掉 key，要清直接删整条端点）
        if api_key.strip():
            e.api_key_enc = encrypt_secret(api_key.strip())
    if extraction_mode is not None:
        # 真实的「结构化能力」由 /probe 探出后写回，见 llm_probe.structured_output。
        if extraction_mode not in ("json_schema", "json_object", "prompt", "auto"):
            raise BadRequest("提取模式只支持 json_schema 或 json_object")
        e.extraction_mode = extraction_mode
    if protocol is not None:
        e.protocol = normalize_text_protocol(protocol)
    if max_output_tokens is not None:
        # 0 = 清除（回退到全局兜底上限）；正数 = 按模型实际输出上限配置
        e.max_output_tokens = max_output_tokens or None
    if old_identity != (e.base_url, e.model, e.protocol) or (api_key and api_key.strip()):
        e.capabilities = None
    if e.service:
        e.service.revision += 1
        if old_identity[0] != e.base_url or (api_key and api_key.strip()):
            for sibling in db.query(LLMEndpoint).filter_by(service_id=e.service_id):
                sibling.capabilities = None
    db.commit()
    db.refresh(e)
    return e


def delete(db: Session, user_id: int, endpoint_id: int) -> None:
    e = get_owned(db, user_id, endpoint_id)
    from app.models.task_model import UserTaskModel
    db.query(UserTaskModel).filter_by(user_id=user_id, endpoint_id=e.id).delete(synchronize_session=False)
    if e.service:
        e.service.revision += 1
    was_active = e.is_active
    kind = e.kind
    db.delete(e)
    db.flush()
    if was_active:
        # 删的是激活的 → 把同 kind 第一条自动设为激活
        first = (
            db.query(LLMEndpoint)
            .filter(LLMEndpoint.user_id == user_id, LLMEndpoint.kind == kind)
            .order_by(LLMEndpoint.sort_order, LLMEndpoint.id)
            .first()
        )
        if first:
            first.is_active = True
    db.commit()


def activate(db: Session, user_id: int, endpoint_id: int) -> LLMEndpoint:
    e = get_owned(db, user_id, endpoint_id)
    _deactivate_others(db, user_id, e.kind, except_id=e.id)
    e.is_active = True
    db.commit()
    db.refresh(e)
    return e


def _deactivate_others(
    db: Session, user_id: int, kind: LLMEndpointKind, except_id: int | None
) -> None:
    q = db.query(LLMEndpoint).filter(
        LLMEndpoint.user_id == user_id,
        LLMEndpoint.kind == kind,
        LLMEndpoint.is_active.is_(True),
    )
    if except_id is not None:
        q = q.filter(LLMEndpoint.id != except_id)
    q.update({LLMEndpoint.is_active: False}, synchronize_session=False)
