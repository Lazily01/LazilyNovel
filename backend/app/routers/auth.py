"""鉴权路由：仅保留 /me 端点（单用户模式）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from shared.models.llm_endpoint import LLMEndpointKind
from shared.models.user import User
from app.schemas.user import UserOut
from app.services import llm_endpoint_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """返回单用户信息（ID=1），含 LLM 端点激活状态。"""
    has_text = llm_endpoint_service.get_active(db, user.id, LLMEndpointKind.text) is not None
    has_image = llm_endpoint_service.get_active(db, user.id, LLMEndpointKind.image) is not None
    has_embedding = llm_endpoint_service.get_active(db, user.id, LLMEndpointKind.embedding) is not None
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url,
        "role": user.role,
        "status": user.status,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "has_active_text_endpoint": has_text,
        "has_active_image_endpoint": has_image,
        "has_active_embedding_endpoint": has_embedding,
    }
