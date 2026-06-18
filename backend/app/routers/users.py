"""用户自助路由：修改昵称/邮箱。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.exceptions import BadRequest
from app.models.user import User
from app.schemas.user import UserOut, UserUpdateMe

router = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(get_current_user)])


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url,
        "role": user.role,
        "status": user.status,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "has_active_text_endpoint": False,
        "has_active_image_endpoint": False,
    }


@router.put("/me", response_model=UserOut)
def update_me(
    body: UserUpdateMe,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if body.nickname is not None:
        user.nickname = body.nickname[:64]
    if body.email is not None:
        if body.email and db.query(User).filter(User.email == body.email, User.id != user.id).first():
            raise BadRequest("邮箱已被使用")
        user.email = body.email
    db.commit()
    db.refresh(user)
    return _serialize_user(user)
