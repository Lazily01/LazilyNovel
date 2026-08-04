"""
FastAPI 依赖注入。
- get_db: 每请求一个 Session
- get_current_user / get_optional_user: 单用户模式（无需登录）
- 所有权依赖：get_owned_story / get_owned_chapter / get_owned_volume / get_owned_asset_group
- LLM 端点依赖：从 llm_endpoints 表读用户当前激活的端点
"""
from __future__ import annotations

from collections.abc import Generator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.exceptions import Forbidden, MissingApiKey, NotFound, Unauthorized
from app.models.chapter import Chapter
from app.models.llm_endpoint import LLMEndpointKind
from app.models.story import Story, StoryAssetGroup, Volume
from app.models.user import User
from app.services import llm_endpoint_service
from app.services.image_model import ImageModelConfig, build_image_config
from app.services.text_model import TextModelConfig, build_text_config

# 单用户模式：固定使用 ID=1 的用户，无需登录认证
_SINGLE_USER_ID = 1


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_optional_user(
    db: Session = Depends(get_db),
) -> User | None:
    return db.get(User, _SINGLE_USER_ID)


def get_current_user(
    db: Session = Depends(get_db),
) -> User:
    user = db.get(User, _SINGLE_USER_ID)
    if not user:
        raise Unauthorized("用户不存在，请确保数据库已初始化")
    from app.core.logging import user_id_ctx
    user_id_ctx.set(user.id)
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise Forbidden("需要管理员权限")
    return user


# ─── 所有权依赖 ────────────────────────────────────
def get_owned_story(
    story_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Story:
    """获取属于当前用户的 story。admin 可访问任何 story。"""
    story = db.get(Story, story_id)
    if not story:
        raise NotFound("Story not found")
    if not user.is_admin and story.user_id != user.id:
        # 不暴露存在性 → 用 404 而不是 403
        raise NotFound("Story not found")
    return story


def get_owned_volume(
    volume_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Volume:
    vol = db.get(Volume, volume_id)
    if not vol:
        raise NotFound("Volume not found")
    if not user.is_admin and vol.user_id != user.id:
        raise NotFound("Volume not found")
    return vol


def get_owned_chapter(
    chapter_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Chapter:
    chapter = db.get(Chapter, chapter_id)
    if not chapter:
        raise NotFound("Chapter not found")
    if not user.is_admin and chapter.user_id != user.id:
        raise NotFound("Chapter not found")
    return chapter


def get_owned_asset_group(
    story_id: int,
    group_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StoryAssetGroup:
    g = db.get(StoryAssetGroup, group_id)
    if not g or g.story_id != story_id:
        raise NotFound("Asset group not found")
    if not user.is_admin and g.user_id != user.id:
        raise NotFound("Asset group not found")
    return g


# ─── LLM 端点依赖：从 llm_endpoints 表读激活端点 ──
def get_text_config(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TextModelConfig:
    """构建文本模型配置。从 llm_endpoints 表读 kind=text 的激活端点。"""
    endpoint = llm_endpoint_service.get_active(db, user.id, LLMEndpointKind.text)
    if not endpoint:
        raise MissingApiKey("文本模型")
    return build_text_config(
        api_key=llm_endpoint_service.decode_api_key(endpoint),
        base_url=endpoint.base_url,
        model=endpoint.model,
        display_name=endpoint.name,
        protocol=getattr(endpoint, "protocol", "openai"),
    )


def get_image_config(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ImageModelConfig:
    """构建图像模型配置。
    quality 是 UI 偏好，从 query param `?quality=low|medium|high|auto` 读取。
    """
    endpoint = llm_endpoint_service.get_active(db, user.id, LLMEndpointKind.image)
    if not endpoint:
        raise MissingApiKey("图像模型")
    quality = (request.query_params.get("quality") or "").strip().lower() or None
    if quality not in ("low", "medium", "high", "auto"):
        quality = None
    return build_image_config(
        api_key=llm_endpoint_service.decode_api_key(endpoint),
        base_url=endpoint.base_url,
        model=endpoint.model,
        quality=quality,
    )
