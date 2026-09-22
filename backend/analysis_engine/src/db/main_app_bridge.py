"""主应用 Postgres 桥接：analyzer 通过本模块读主应用的 Story / Chapter / Volume。

产品定位：analyzer 不再自己存小说正文，正文唯一来源是主应用 Postgres
（Tiptap HTML，这里现剥为纯文本）。analyzer 只保留"分析状态"
（chapter_facts / analysis_status / world_structure 等提取结果）。

运行环境：懒人写作主应用与 analyzer 子应用挂在同一进程。
共用 ORM 模型物理位于 backend/shared/models（引擎不 import app.*，
见 docs/adr/ADR-0001）。

数据访问：与引擎其他 store 一致走 async_session（async SQLAlchemy）；
同步上下文（引擎启动探测、同步 LLM client）用 *_sync 变体（主应用
SessionLocal，本就是 ORM 风格）。

ID 对齐：analyzer 侧 `novel_id: str` = `str(Story.id)`（主应用 int）；
`chapter_num` = `Chapter.chapter_number`。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import re
from typing import Any

from sqlalchemy import func, select

from shared.database import SessionLocal
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from src.db.database import async_session

__all__ = [
    "fetch_chapters",
    "fetch_chapter",
    "fetch_story",
    "fetch_all_stories",
    "fetch_active_text_endpoint",
    "fetch_active_text_endpoint_sync",
    "fetch_active_embedding_endpoint",
    "fetch_active_embedding_endpoint_sync",
    "html_to_plain",
    "story_id_of",
    "to_main_story_id",
]

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def html_to_plain(html: str | None) -> str:
    """Tiptap HTML 转纯文本：块级标签换行，剥其余标签，解常用实体。"""
    if not html:
        return ""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = _HTML_TAG_RE.sub("", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&amp;", "&")
    )
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def to_main_story_id(novel_id: str) -> int | None:
    """analyzer novel_id(str) -> 主应用 Story.id(int)。非法返回 None。"""
    try:
        return int(novel_id)
    except (TypeError, ValueError):
        return None


def story_id_of(novel_id: str) -> int:
    """同 to_main_story_id，但失败抛 ValueError（用于必须存在的调用点）。"""
    sid = to_main_story_id(novel_id)
    if sid is None:
        raise ValueError(f"novel_id 不是主应用 story_id: {novel_id!r}")
    return sid


def _chapter_dict(ch: Chapter, vol: Volume | None) -> dict[str, Any]:
    return {
        "chapter_number": ch.chapter_number,
        "title": ch.title or "",
        "novel_content": ch.novel_content or "",  # Tiptap HTML
        "volume_id": ch.volume_id,
        "volume_number": vol.volume_number if vol else None,
        "volume_title": vol.title if vol else None,
    }


# ─── 异步查询（async_session）───────────────────────────────


async def fetch_chapters(story_id: int) -> list[dict[str, Any]]:
    async with async_session() as session:
        result = await session.execute(
            select(Chapter, Volume)
            .outerjoin(Volume, Chapter.volume_id == Volume.id)
            .where(Chapter.story_id == story_id)
            .order_by(Chapter.chapter_number.asc())
        )
        return [_chapter_dict(ch, vol) for ch, vol in result]


async def fetch_chapter(story_id: int, chapter_num: int) -> dict[str, Any] | None:
    async with async_session() as session:
        row = (
            await session.execute(
                select(Chapter, Volume)
                .outerjoin(Volume, Chapter.volume_id == Volume.id)
                .where(
                    Chapter.story_id == story_id,
                    Chapter.chapter_number == chapter_num,
                )
            )
        ).first()
        if not row:
            return None
        ch, vol = row
        return _chapter_dict(ch, vol)


async def fetch_story(story_id: int) -> dict[str, Any] | None:
    async with async_session() as session:
        s = await session.get(Story, story_id)
        if not s:
            return None
        # 章节数与总字数随查随算，保证和主应用一致
        chapter_count = (
            await session.execute(
                select(func.count()).select_from(Chapter).where(Chapter.story_id == story_id)
            )
        ).scalar_one()
        return {
            "id": s.id,
            "title": s.title or "未命名故事",
            "description": s.description or "",
            "genre": s.genre or "",
            "era": s.era or "",
            "perspective": s.perspective or "",
            "audience": s.audience or "",
            "length_type": s.length_type or "",
            "character_profiles": s.character_profiles or "",
            "total_chapters": chapter_count,
        }


async def fetch_all_stories() -> list[dict[str, Any]]:
    """主应用全部故事（书架用）。按 updated_at 倒序，带每本的章节数。"""
    async with async_session() as session:
        counts = {
            sid: cnt
            for sid, cnt in (
                await session.execute(
                    select(Chapter.story_id, func.count())
                    .group_by(Chapter.story_id)
                )
            )
        }
        rows = (
            await session.execute(select(Story).order_by(Story.updated_at.desc()))
        ).scalars()
        return [
            {
                "id": s.id,
                "title": s.title or "未命名故事",
                "created_at": s.created_at,
                "updated_at": s.updated_at,
                "total_chapters": counts.get(s.id, 0),
            }
            for s in rows
        ]


def _endpoint_dict(ep, kind: str, *, thinking_budget: int = 2048) -> dict[str, Any]:
    from shared.bridge import decode_api_key

    result = {
        "id": ep.id,
        "base_url": ep.base_url,
        "model": ep.model,
        "api_key": decode_api_key(ep),
        "protocol": (ep.protocol or "openai").strip().lower(),
        "capabilities": getattr(ep, "capabilities", None),
    }
    if kind == "text":
        result["extraction_mode"] = (ep.extraction_mode or "json_schema").strip().lower()
        result["thinking_budget"] = thinking_budget
        result["max_output_tokens"] = ep.max_output_tokens
    return result


async def fetch_active_text_endpoint() -> dict[str, Any] | None:
    async with async_session() as session:
        return await _active_endpoint_async(session, "text")


async def fetch_active_embedding_endpoint() -> dict[str, Any] | None:
    async with async_session() as session:
        return await _active_endpoint_async(session, "embedding")


async def _active_endpoint_async(session, kind: str) -> dict[str, Any] | None:
    """async_session 版激活端点查询（引擎异步上下文用）。"""
    from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind

    kind_enum = LLMEndpointKind.text if kind == "text" else LLMEndpointKind.embedding
    result = await session.execute(
        select(LLMEndpoint)
        .where(
            LLMEndpoint.kind == kind_enum,
            LLMEndpoint.is_active.is_(True),
        )
        .order_by(LLMEndpoint.sort_order)
        .limit(1)
    )
    ep = result.scalars().first()
    if not ep:
        return None
    thinking_budget = 2048
    if kind == "text":
        from shared.models.user import User

        thinking_budget = (
            await session.execute(select(User.thinking_budget).where(User.id == ep.user_id))
        ).scalar_one_or_none()
        if thinking_budget is None:
            thinking_budget = 2048
    return _endpoint_dict(ep, kind, thinking_budget=thinking_budget)


# ─── 同步查询（主应用 SessionLocal；供引擎同步上下文使用）────────


def _task_slot_endpoint_sync(db):
    """任务槽位（agent → write）指向的文本端点；没有或不可用返回 None。

    槽位表 user_task_models(task, endpoint_id) 是主应用「任务分配」面板写下的
    路由事实；引擎的抽取/检查属于写作链路的下游，跟随它才与写作用同一个模型。
    """
    try:
        from app.models.task_model import UserTaskModel
        from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind

        for task in ("agent", "write", "check"):
            row = (
                db.query(UserTaskModel.endpoint_id)
                .filter(UserTaskModel.task == task)
                .first()
            )
            if not row or not row[0]:
                continue
            ep = (
                db.query(LLMEndpoint)
                .filter(
                    LLMEndpoint.id == row[0],
                    LLMEndpoint.kind == LLMEndpointKind.text,
                )
                .first()
            )
            if ep is not None:
                return _endpoint_dict(
                    ep, "text",
                    thinking_budget=_user_thinking_budget_sync(db, ep.user_id),
                )
    except Exception:
        return None
    return None


def _user_thinking_budget_sync(db, user_id) -> int:
    try:
        from shared.models.user import User

        row = db.query(User.thinking_budget).filter(User.id == user_id).first()
        return int(row[0]) if row and row[0] is not None else 2048
    except Exception:
        return 2048


def _active_endpoint_sync(db, kind: str) -> dict[str, Any] | None:
    """读主应用激活的 LLM 端点（kind: text | embedding，同步上下文）。

    单用户本地版，不按 user_id 过滤——取 is_active 的对应类型端点。

    文本类**优先取任务槽位端点**（agent → write，与写作链路的模型路由一致）：
    2026-09-22 实测激活端点 glm-5.3-flash 不支持关闭思考（400
    `thinking.type disabled is not supported`），引擎用它做抽取/一致性检查
    时只能开思考 —— 单章抽取 12 分钟、频繁 300s 超时与「思考吃光预算正文为空」，
    写后抽取任务卡死还会把整本书的记忆链冻住。任务槽位（deepseek）支持关思考，
    故引擎跟随槽位；取不到槽位再回退激活端点。
    """
    from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind

    if kind == "text":
        preferred = _task_slot_endpoint_sync(db)
        if preferred is not None:
            return preferred

    kind_enum = LLMEndpointKind.text if kind == "text" else LLMEndpointKind.embedding
    ep = (
        db.query(LLMEndpoint)
        .filter(
            LLMEndpoint.kind == kind_enum,
            LLMEndpoint.is_active.is_(True),
        )
        .order_by(LLMEndpoint.sort_order)
        .first()
    )
    if not ep:
        return None
    thinking_budget = 2048
    if kind == "text":
        from shared.models.user import User

        user = db.get(User, ep.user_id)
        if user is not None:
            thinking_budget = user.thinking_budget
    return _endpoint_dict(ep, kind, thinking_budget=thinking_budget)


def fetch_active_text_endpoint_sync() -> dict[str, Any] | None:
    """读主应用激活的文本 LLM 端点（analyzer 提取用，同步上下文）。"""
    db = SessionLocal()
    try:
        return _active_endpoint_sync(db, "text")
    finally:
        db.close()


def fetch_active_embedding_endpoint_sync() -> dict[str, Any] | None:
    """读主应用激活的 embedding LLM 端点（同步上下文）。"""
    db = SessionLocal()
    try:
        return _active_endpoint_sync(db, "embedding")
    finally:
        db.close()
