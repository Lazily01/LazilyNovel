"""Data access layer for novels and chapters (ORM)."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerChapter, AnalyzerNovel, AnalyzerUserState
from src.db import main_app_bridge
from src.db.database import async_session


async def ensure_novel_row(novel_id: str) -> bool:
    """确保 analyzer novels 行存在(供 chapters FK)。

    主应用故事:从 Postgres Story 读 title/total_chapters,upsert 镜像行
    (每次同步 title/total_chapters/story_id)。
    legacy novel(非 int id)或主应用无此 story:返回 False(不创建)。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return False  # legacy novel,由导入流程负责建行
    story = await main_app_bridge.fetch_story(story_id)
    if not story:
        return False
    stmt = pg_insert(AnalyzerNovel).values(
        id=novel_id,
        story_id=story_id,
        title=story["title"],
        total_chapters=story.get("total_chapters") or 0,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[AnalyzerNovel.id],
        set_={
            "story_id": stmt.excluded.story_id,
            "title": stmt.excluded.title,
            "total_chapters": stmt.excluded.total_chapters,
        },
    )
    async with async_session() as session:
        await session.execute(stmt)
        await session.commit()
    return True


def _compute_analysis_progress(total: int, completed: int, skipped_pos: int) -> float | int:
    """计算全书整理进度：自动跳过的序言/后记及用户排除的正文章节不拉低 100% 完成度。"""
    if not total:
        return 0
    analyzable = max(total - skipped_pos, 0)
    if analyzable > 0:
        return min(1.0, completed / analyzable)
    return 1.0 if skipped_pos >= total else 0


async def list_novels() -> list[dict]:
    """书架:列出主应用故事,合并 analyzer 的分析进度/失败数/最近打开。

    主应用故事来自 Postgres;analyzer 表只贡献分析状态。
    legacy analyzer novel(如预烤 sample)不在此列--书架只展示作者自己的故事。
    """
    stories = await main_app_bridge.fetch_all_stories()
    if not stories:
        return []

    # 一次性按 novel_id 聚合 analyzer 侧状态
    completed_expr = func.sum(
        case((AnalyzerChapter.analysis_status == "completed", 1), else_=0)
    )
    failed_expr = func.sum(
        case((AnalyzerChapter.analysis_status == "failed", 1), else_=0)
    )
    # 正文章节中被用户排除或序言/后记自动跳过的，不拉低全书完成进度
    skipped_pos_expr = func.sum(
        case(
            (
                (AnalyzerChapter.chapter_num > 0)
                & (AnalyzerChapter.is_excluded.is_(True) | (AnalyzerChapter.analysis_status == "skipped")),
                1,
            ),
            else_=0,
        )
    )
    async with async_session() as session:
        status_rows = (
            await session.execute(
                select(AnalyzerChapter.novel_id, completed_expr, failed_expr, skipped_pos_expr)
                .group_by(AnalyzerChapter.novel_id)
            )
        ).all()
        status_map = {
            r.novel_id: {"completed": r[1], "failed": r[2], "skipped_pos": r[3]} for r in status_rows
        }
        us_rows = (
            await session.execute(
                select(AnalyzerUserState.novel_id, AnalyzerUserState.last_chapter,
                       AnalyzerUserState.updated_at)
            )
        ).all()
        us_map = {
            r.novel_id: {"last_chapter": r.last_chapter, "updated_at": r.updated_at}
            for r in us_rows
        }
        # 简介：来自 analyzer_novels 镜像行的 synopsis
        syn_rows = (
            await session.execute(
                select(AnalyzerNovel.id, AnalyzerNovel.synopsis).where(
                    AnalyzerNovel.synopsis.is_not(None),
                    AnalyzerNovel.synopsis != "",
                )
            )
        ).all()
        synopsis_map = {r.id: r.synopsis for r in syn_rows}

    out: list[dict] = []
    for s in stories:
        novel_id = str(s["id"])
        st = status_map.get(novel_id, {})
        us = us_map.get(novel_id, {})
        total = s.get("total_chapters") or 0
        completed = st.get("completed") or 0
        skipped_pos = st.get("skipped_pos") or 0
        created = s.get("created_at")
        updated = s.get("updated_at")
        out.append(
            {
                "id": novel_id,
                "title": s["title"],
                "author": None,
                "total_chapters": total,
                "total_words": int(s.get("total_words") or 0),
                "created_at": created.isoformat() if created else None,
                "updated_at": updated.isoformat() if updated else None,
                "is_sample": 0,
                "analysis_progress": _compute_analysis_progress(total, completed, skipped_pos),
                "failed_count": st.get("failed") or 0,
                "reading_progress": 0,
                "last_opened": us.get("updated_at"),
                "synopsis": synopsis_map.get(novel_id) or None,
            }
        )
    return out


async def get_novel(novel_id: str) -> dict | None:
    """取小说元数据。

    主应用故事:从 Postgres Story 读 title/total_chapters/genre/era/…,
    合并 analyzer novels 行的状态(is_sample/synopsis/prescan_status)。
    legacy novel:analyzer novels 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        async with async_session() as session:
            novel = await session.get(AnalyzerNovel, novel_id)
        if novel is None:
            return None
        return {
            "id": novel.id,
            "title": novel.title,
            "author": novel.author,
            "file_hash": novel.file_hash,
            "total_chapters": novel.total_chapters,
            "total_words": novel.total_words,
            "is_sample": 1 if novel.is_sample else 0,
            "synopsis": novel.synopsis,
            "created_at": novel.created_at,
            "updated_at": novel.updated_at,
        }

    story = await main_app_bridge.fetch_story(story_id)
    if not story:
        return None

    # 确保 analyzer novels 行存在(analysis_progress 等查询依赖它),再读状态
    await ensure_novel_row(novel_id)
    completed_expr = func.sum(
        case((AnalyzerChapter.analysis_status == "completed", 1), else_=0)
    )
    failed_expr = func.sum(
        case((AnalyzerChapter.analysis_status == "failed", 1), else_=0)
    )
    skipped_pos_expr = func.sum(
        case(
            (
                (AnalyzerChapter.chapter_num > 0)
                & (AnalyzerChapter.is_excluded.is_(True) | (AnalyzerChapter.analysis_status == "skipped")),
                1,
            ),
            else_=0,
        )
    )
    async with async_session() as session:
        novel = await session.get(AnalyzerNovel, novel_id)
        ch_row = (
            await session.execute(
                select(completed_expr, failed_expr, skipped_pos_expr).where(
                    AnalyzerChapter.novel_id == novel_id
                )
            )
        ).first()
    st = {
        "is_sample": novel.is_sample if novel else None,
        "synopsis": novel.synopsis if novel else None,
        "prescan_status": novel.prescan_status if novel else None,
        "created_at": novel.created_at if novel else None,
        "updated_at": novel.updated_at if novel else None,
    }
    completed = (ch_row[0] or 0) if ch_row else 0
    failed = (ch_row[1] or 0) if ch_row else 0
    skipped_pos = (ch_row[2] or 0) if ch_row else 0
    total = story.get("total_chapters") or 0
    total_words = int(story.get("total_words") or 0)

    return {
        "id": novel_id,
        "title": story["title"],
        "author": None,  # 主应用 Story 无 author 字段
        "file_hash": None,
        "total_chapters": total,
        "total_words": total_words,
        "is_sample": 1 if st.get("is_sample") else 0,
        "synopsis": st.get("synopsis"),
        "prescan_status": st.get("prescan_status") or "pending",
        "created_at": st.get("created_at"),
        "updated_at": st.get("updated_at"),
        "analysis_progress": _compute_analysis_progress(total, completed, skipped_pos),
        "failed_count": failed,
        # 主应用元数据,供提取题材分支等使用
        "genre": story.get("genre") or "",
        "era": story.get("era") or "",
        "perspective": story.get("perspective") or "",
        "character_profiles": story.get("character_profiles") or "",
    }


async def delete_novel(novel_id: str) -> bool:
    """Delete a novel and all associated data. Returns True if a row was deleted."""
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerNovel).where(AnalyzerNovel.id == novel_id)
        )
        await session.commit()
        return (result.rowcount or 0) > 0
