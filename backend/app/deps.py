"""
FastAPI 依赖注入。
- get_db: 每请求一个 Session
- get_current_user / get_optional_user: 单用户模式（无需登录）
- 所有权依赖：get_owned_story / get_owned_chapter / get_owned_volume
- LLM 端点依赖：从 llm_endpoints 表读用户当前激活的端点
"""
from __future__ import annotations

from collections.abc import Generator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.constants import SINGLE_USER_ID
from app.core.database import SessionLocal
from app.exceptions import Forbidden, MissingApiKey, NotFound, Unauthorized
from shared.models.chapter import Chapter
from app.models.general_draft import GeneralDraft
from shared.models.llm_endpoint import LLMEndpointKind
from shared.models.story import Story, Volume
from shared.models.user import User
from app.services import llm_endpoint_service
from app.services.image_model import ImageModelConfig, build_image_config
from app.services.text_model import TextModelConfig, build_text_config


def ensure_local_user(db: Session) -> None:
    """Initialize the fixed local profile once; existing author data is untouched."""
    if db.get(User, SINGLE_USER_ID) is not None:
        return
    import secrets
    import bcrypt
    from sqlalchemy.exc import IntegrityError
    from shared.models.user import UserRole, UserStatus

    username = 'local'
    if db.query(User.id).filter_by(username=username).first():
        username += '-' + secrets.token_hex(6)
    db.add(User(id=SINGLE_USER_ID, username=username, nickname='本地作者',
                password_hash=bcrypt.hashpw(secrets.token_bytes(32), bcrypt.gensalt()).decode(),
                role=UserRole.admin, status=UserStatus.active))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if db.get(User, SINGLE_USER_ID) is None:
            raise



def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_optional_user(
    db: Session = Depends(get_db),
) -> User | None:
    return db.get(User, SINGLE_USER_ID)


def get_current_user(
    db: Session = Depends(get_db),
) -> User:
    user = db.get(User, SINGLE_USER_ID)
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
    if not story or story.deleted_at is not None:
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




def get_owned_general_draft(
    draft_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GeneralDraft:
    """获取属于当前用户的通用草稿。admin 可访问任何草稿。"""
    draft = db.get(GeneralDraft, draft_id)
    if not draft:
        raise NotFound("Draft not found")
    if not user.is_admin and draft.user_id != user.id:
        raise NotFound("Draft not found")
    return draft


# ─── LLM 端点依赖：从 llm_endpoints 表读激活端点 ──
def get_text_config_for_task(
    user: User,
    db: Session,
    task: str | None = None,
    endpoint_id: int | None = None,
) -> TextModelConfig:
    """按任务槽位构建文本模型配置。

    task 指定时优先取用户为该任务路由的端点（user_task_models），
    未配置或端点已失效时回退到激活端点。
    """
    endpoint = llm_endpoint_service.get_active(db, user.id, LLMEndpointKind.text)
    task_effort: str | None = None
    if task:
        from shared.models.llm_endpoint import LLMEndpoint
        from app.models.task_model import UserTaskModel

        row = (
            db.query(UserTaskModel)
            .filter(UserTaskModel.user_id == user.id, UserTaskModel.task == task)
            .first()
        )
        if row is not None:
            task_effort = getattr(row, "reasoning_effort", None)
            routed = db.get(LLMEndpoint, row.endpoint_id)
            if (
                routed is not None
                and routed.user_id == user.id
                and routed.kind == LLMEndpointKind.text
            ):
                endpoint = routed
    if endpoint_id is not None:
        endpoint = llm_endpoint_service.get_owned(db, user.id, endpoint_id)
        if endpoint.kind != LLMEndpointKind.text:
            from app.exceptions import BadRequest
            raise BadRequest("AI 对话只能选择文本模型")
    if not endpoint:
        raise MissingApiKey("文本模型")
    return build_text_config(
        api_key=llm_endpoint_service.decode_api_key(endpoint),
        base_url=endpoint.base_url,
        model=endpoint.model,
        display_name=endpoint.name,
        protocol=getattr(endpoint, "protocol", "openai"),
        thinking_budget=user.thinking_budget,
        max_output_tokens=getattr(endpoint, "max_output_tokens", None),
        capabilities=getattr(endpoint, "capabilities", None),
        reasoning_effort=task_effort,
    )


def get_text_config(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TextModelConfig:
    """构建文本模型配置（默认：激活端点）。"""
    return get_text_config_for_task(user, db)


def _task_config_dep(task: str):
    """按任务槽位取配置的依赖工厂（建书/解析类端点用，见下方 get_plan_config）。"""
    def _dep(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> TextModelConfig:
        return get_text_config_for_task(user, db, task)

    return _dep


def get_plan_config(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TextModelConfig:
    """建书/规划/解析类调用的模型配置：走 agent 槽位。

    2026-09-22 实测（同一份大纲提示词）：默认端点 glm-5.3-flash 首字
    211~307 秒；deepseek-v4-flash 关思考 1~2 秒。这些端点原先落默认端点，
    建书第一步体感全在等模型 —— 用户拍板「这些书都不开思考、速度优先」，
    故建书路径统一走任务槽位（与写作链路同一套任务级路由）。
    """
    from app.models.task_model import TASK_AGENT

    return get_text_config_for_task(user, db, TASK_AGENT)


get_write_config = _task_config_dep("write")
get_revise_config = _task_config_dep("revise")


def build_task_config_map(user: User, db: Session) -> dict[str, TextModelConfig]:
    """一次性构建全部写作任务槽位的模型配置（对话 Agent 调用工具时按槽位分发）。"""
    from app.models.task_model import WRITING_TASKS

    return {task: get_text_config_for_task(user, db, task=task) for task in WRITING_TASKS}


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
