"""主应用 Postgres 桥接：analyzer 通过本模块读主应用的 Story / Chapter / Volume。

产品定位：analyzer 不再自己存小说正文，正文唯一来源是主应用 Postgres
（Tiptap HTML，这里现剥为纯文本）。analyzer 的 sqlite 只保留"分析状态"
（chapter_facts / analysis_status / world_structure 等提取结果）。

运行环境：LazilyNovel 主应用与 analyzer 子应用挂在同一进程，`app` 包在
sys.path 上（uvicorn 以 `python -m app.main` 从 backend/ 启动）。因此本
模块可直接 import 主应用的 models 与 SessionLocal。

异步模型：主应用是同步 SQLAlchemy，analyzer 是 async。用 asyncio.to_thread
把同步查询丢到线程池，避免阻塞事件循环。

ID 对齐：analyzer 侧 `novel_id: str` = `str(Story.id)`（主应用 int）；
`chapter_num` = `Chapter.chapter_number`。
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

from app.core.database import SessionLocal
from app.models.chapter import Chapter
from app.models.story import Story, Volume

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


# ─── 同步查询（在线程池里跑）────────────────────────────────


def _fetch_chapters_sync(story_id: int) -> list[dict[str, Any]]:
    db = SessionLocal()
    try:
        rows = (
            db.query(Chapter, Volume)
            .outerjoin(Volume, Chapter.volume_id == Volume.id)
            .filter(Chapter.story_id == story_id)
            .order_by(Chapter.chapter_number.asc())
            .all()
        )
        out: list[dict[str, Any]] = []
        for ch, vol in rows:
            out.append(
                {
                    "chapter_number": ch.chapter_number,
                    "title": ch.title or "",
                    "novel_content": ch.novel_content or "",  # Tiptap HTML
                    "volume_id": ch.volume_id,
                    "volume_number": vol.volume_number if vol else None,
                    "volume_title": vol.title if vol else None,
                }
            )
        return out
    finally:
        db.close()


def _fetch_chapter_sync(story_id: int, chapter_num: int) -> dict[str, Any] | None:
    db = SessionLocal()
    try:
        row = (
            db.query(Chapter, Volume)
            .outerjoin(Volume, Chapter.volume_id == Volume.id)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_num)
            .first()
        )
        if not row:
            return None
        ch, vol = row
        return {
            "chapter_number": ch.chapter_number,
            "title": ch.title or "",
            "novel_content": ch.novel_content or "",
            "volume_id": ch.volume_id,
            "volume_number": vol.volume_number if vol else None,
            "volume_title": vol.title if vol else None,
        }
    finally:
        db.close()


def _fetch_story_sync(story_id: int) -> dict[str, Any] | None:
    db = SessionLocal()
    try:
        s = db.query(Story).filter(Story.id == story_id).first()
        if not s:
            return None
        # 章节数与总字数随查随算，保证和主应用一致
        chapter_count = (
            db.query(Chapter).filter(Chapter.story_id == story_id).count()
        )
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
    finally:
        db.close()


def _fetch_all_stories_sync() -> list[dict[str, Any]]:
    """主应用全部故事（书架用）。按 updated_at 倒序，带每本的章节数。"""
    from sqlalchemy import func

    db = SessionLocal()
    try:
        counts = (
            db.query(Chapter.story_id, func.count(Chapter.id).label("cnt"))
            .group_by(Chapter.story_id)
            .all()
        )
        count_map: dict[int, int] = {sid: cnt for sid, cnt in counts}
        rows = db.query(Story).order_by(Story.updated_at.desc()).all()
        return [
            {
                "id": s.id,
                "title": s.title or "未命名故事",
                "created_at": s.created_at,
                "updated_at": s.updated_at,
                "total_chapters": count_map.get(s.id, 0),
            }
            for s in rows
        ]
    finally:
        db.close()


# ─── 异步封装 ────────────────────────────────────────────


async def fetch_chapters(story_id: int) -> list[dict[str, Any]]:
    return await asyncio.to_thread(_fetch_chapters_sync, story_id)


async def fetch_chapter(story_id: int, chapter_num: int) -> dict[str, Any] | None:
    return await asyncio.to_thread(_fetch_chapter_sync, story_id, chapter_num)


async def fetch_story(story_id: int) -> dict[str, Any] | None:
    return await asyncio.to_thread(_fetch_story_sync, story_id)


async def fetch_all_stories() -> list[dict[str, Any]]:
    return await asyncio.to_thread(_fetch_all_stories_sync)


def fetch_active_text_endpoint_sync() -> dict[str, Any] | None:
    """读主应用激活的文本 LLM 端点（analyzer 提取用）。

    单用户本地版，不按 user_id 过滤--取 is_active 的文本端点。
    返回 {id, base_url, model, api_key(已解密), protocol, extraction_mode}；
    无激活端点返回 None（调用方应给清晰错误）。
    """
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
    from app.services.llm_endpoint_service import decode_api_key

    db = SessionLocal()
    try:
        ep = (
            db.query(LLMEndpoint)
            .filter(
                LLMEndpoint.kind == LLMEndpointKind.text,
                LLMEndpoint.is_active.is_(True),
            )
            .order_by(LLMEndpoint.sort_order)
            .first()
        )
        if not ep:
            return None
        return {
            "id": ep.id,
            "base_url": ep.base_url,
            "model": ep.model,
            "api_key": decode_api_key(ep),
            "protocol": (ep.protocol or "openai").strip().lower(),
            "extraction_mode": (ep.extraction_mode or "json_schema").strip().lower(),
        }
    finally:
        db.close()


async def fetch_active_text_endpoint() -> dict[str, Any] | None:
    return await asyncio.to_thread(fetch_active_text_endpoint_sync)


def fetch_active_embedding_endpoint_sync() -> dict[str, Any] | None:
    """读主应用激活的 embedding LLM 端点（analyzer 向量检索用）。

    与文本端点同构：取 is_active 的 embedding 类型端点，Fernet 解密 api_key。
    无激活 embedding 端点返回 None（调用方降级到本地 Ollama/本地模型）。
    """
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
    from app.services.llm_endpoint_service import decode_api_key

    db = SessionLocal()
    try:
        ep = (
            db.query(LLMEndpoint)
            .filter(
                LLMEndpoint.kind == LLMEndpointKind.embedding,
                LLMEndpoint.is_active.is_(True),
            )
            .order_by(LLMEndpoint.sort_order)
            .first()
        )
        if not ep:
            return None
        return {
            "id": ep.id,
            "base_url": ep.base_url,
            "model": ep.model,
            "api_key": decode_api_key(ep),
            "protocol": (ep.protocol or "openai").strip().lower(),
        }
    finally:
        db.close()


async def fetch_active_embedding_endpoint() -> dict[str, Any] | None:
    return await asyncio.to_thread(fetch_active_embedding_endpoint_sync)
