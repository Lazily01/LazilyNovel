"""用户相关 schema。"""
from __future__ import annotations

import datetime

from pydantic import BaseModel, EmailStr, Field

from shared.models.user import UserRole, UserStatus


class UserOut(BaseModel):
    id: int
    username: str
    email: str | None = None
    nickname: str | None = None
    avatar_url: str | None = None
    role: UserRole
    status: UserStatus
    created_at: datetime.datetime

    has_active_text_endpoint: bool = False
    has_active_image_endpoint: bool = False
    has_active_embedding_endpoint: bool = False

    model_config = {"from_attributes": True}


class UserUpdateMe(BaseModel):
    nickname: str | None = Field(default=None, max_length=64)
    email: EmailStr | None = None
