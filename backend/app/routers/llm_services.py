"""Typed service connections with an atomic, revision-checked model collection."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.core.security import encrypt_secret, decode_secret_safe
from app.exceptions import BadRequest, NotFound
from app.models.task_model import UserTaskModel
from shared.models.user import User
from shared.models.llm_endpoint import LLMService, LLMEndpoint, LLMEndpointKind
from app.routers.llm_endpoints import LLMEndpointOut, _invalidate_analyzer_llm

router = APIRouter(prefix='/api/users/me/llm-services', tags=['llm_services'])


class ModelInput(BaseModel):
    id: int | None = None
    name: str = Field(min_length=1, max_length=60)
    model: str = Field(min_length=1, max_length=120)

    @field_validator('name', 'model')
    @classmethod
    def nonempty(cls, v):
        if not v.strip():
            raise ValueError('不能为空')
        return v.strip()


class ServiceInput(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: Literal['text', 'image', 'embedding']
    base_url: str = Field(min_length=1, max_length=255)
    api_key: str | None = None
    revision: int = 0
    models: list[ModelInput] = Field(default_factory=list, max_length=200)

    @field_validator('name', 'base_url')
    @classmethod
    def nonempty(cls, v):
        if not v.strip():
            raise ValueError('不能为空')
        return v.strip()


def owned(db, user_id, service_id, lock=False):
    q = db.query(LLMService).filter_by(id=service_id, user_id=user_id)
    if lock:
        q = q.with_for_update()
    service = q.first()
    if not service:
        raise NotFound('服务不存在')
    return service


def serialize(db, s):
    models = db.query(LLMEndpoint).filter_by(service_id=s.id).order_by(LLMEndpoint.sort_order, LLMEndpoint.id).all()
    return {'id': s.id, 'name': s.name, 'kind': s.kind, 'base_url': s.base_url, 'revision': s.revision,
            'has_api_key': bool(s.api_key_enc), 'models': [LLMEndpointOut.from_orm_safe(e).model_dump() for e in models]}


def first_models(db, user_id):
    # Compatibility flag consumed by existing image/vector workers; no UI activation state.
    rows = db.query(LLMEndpoint).filter_by(user_id=user_id).order_by(LLMEndpoint.service_id, LLMEndpoint.sort_order, LLMEndpoint.id).all()
    seen = set()
    for row in rows:
        row.is_active = row.kind not in seen
        seen.add(row.kind)


def save(db, user_id, body, service=None):
    if len({m.model for m in body.models}) != len(body.models):
        raise BadRequest('同一服务不能重复添加相同模型 ID')
    ids = [m.id for m in body.models if m.id is not None]
    if len(set(ids)) != len(ids):
        raise BadRequest('重复的模型记录')
    existing = {e.id: e for e in db.query(LLMEndpoint).filter_by(service_id=service.id).all()} if service else {}
    if any(i not in existing for i in ids):
        raise BadRequest('模型不属于当前服务')
    key = (body.api_key or '').strip()
    url = body.base_url.rstrip('/')
    from app.services.text_model import _is_allowed_base_url
    if not _is_allowed_base_url(url):
        raise BadRequest('请使用 HTTPS 或本机 HTTP 地址')
    if service:
        if service.kind != body.kind:
            raise BadRequest('服务类型创建后不能更改')
        if service.revision != body.revision:
            raise HTTPException(409, '配置已被修改，请刷新后重试')
        if url != service.base_url and not key:
            raise BadRequest('更换地址时请填写对应的 API Key')
    elif not key:
        raise BadRequest('请填写 API Key；本地服务可填写 ollama')
    changed_connection = service is not None and (url != service.base_url or bool(key))
    if service is None:
        service = LLMService(user_id=user_id, name=body.name, kind=body.kind, base_url=url, api_key_enc=encrypt_secret(key))
        db.add(service)
        db.flush()
    else:
        service.name = body.name
        service.base_url = url
        if key:
            service.api_key_enc = encrypt_secret(key)
        service.revision += 1
    max_order = max([e.sort_order for e in db.query(LLMEndpoint).filter_by(user_id=user_id).all()], default=-1)
    for item in body.models:
        e = existing.get(item.id)
        if e is None:
            max_order += 1
            e = LLMEndpoint(user_id=user_id, kind=LLMEndpointKind(body.kind), service=service,
                            name=item.name, model=item.model, protocol='openai',
                            extraction_mode='auto', sort_order=max_order)
            db.add(e)
        else:
            if e.model != item.model or changed_connection:
                e.capabilities = None
            e.name = item.name
            e.model = item.model
    for id, e in existing.items():
        if id not in ids:
            db.query(UserTaskModel).filter_by(user_id=user_id, endpoint_id=id).delete(synchronize_session=False)
            db.delete(e)
    db.flush()
    first_models(db, user_id)
    db.commit()
    _invalidate_analyzer_llm()
    return serialize(db, service)


@router.get('')
def list_services(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [serialize(db, s) for s in db.query(LLMService).filter_by(user_id=user.id).order_by(LLMService.id).all()]


@router.get('/{service_id}/api-key')
def get_service_api_key(service_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = owned(db, user.id, service_id)
    key = decode_secret_safe(s.api_key_enc) if s.api_key_enc else ""
    return {'api_key': key or ""}


@router.post('')
def create_service(body: ServiceInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return save(db, user.id, body)


@router.put('/{service_id}')
def update_service(service_id: int, body: ServiceInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return save(db, user.id, body, owned(db, user.id, service_id, True))


@router.delete('/{service_id}')
def delete_service(service_id: int, revision: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = owned(db, user.id, service_id, True)
    if s.revision != revision:
        raise HTTPException(409, '配置已变更，请刷新后重试')
    for e in db.query(LLMEndpoint).filter_by(service_id=s.id).all():
        db.query(UserTaskModel).filter_by(user_id=user.id, endpoint_id=e.id).delete(synchronize_session=False)
        db.delete(e)
    db.flush()
    db.delete(s)
    db.flush()
    first_models(db, user.id)
    db.commit()
    _invalidate_analyzer_llm()
    return {'ok': True}
