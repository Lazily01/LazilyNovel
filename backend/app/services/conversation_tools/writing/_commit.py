"""统一落盘与写后联动：快照->写 HTML->缓存失效->后台图谱同步。"""
from __future__ import annotations

import asyncio
import re

from app.exceptions import NotFound

from app.core.database import SessionLocal
from shared.models.chapter import Chapter

from pydantic_ai import RunContext

from app.core.background import spawn
from app.core.logging import get_logger
from app.services.chapter_text import snapshot_chapter_revision

from ..cache import _invalidate_story_cache
from ..deps import _ConvDeps
from ._context import _write_precheck

logger = get_logger("services.conversation_tools.writing")

async def _finish_write(ctx: RunContext[_ConvDeps], result: str) -> str:
    """写工具收尾：清缓存 + 附「作品状态速查」，三个落库工具共用。"""
    _invalidate_story_cache(ctx.deps.story_id)
    precheck = await _write_precheck(ctx)
    if precheck:
        result += "\n\n" + precheck[:1200]
    return result


async def _sync_written_chapter(story_id: int, chapter_number: int) -> None:
    """写完后后台抽取该章事实进图谱（世界记忆联动，下一章锚点自动更新）。

    一致性检查不在这里跑：由对话 agent 显式调 check_chapter 工具完成
    （结果对作者可见，且不会重复花钱）。

    两个坑的根治：
    - 重写章节 = force=True，否则已 completed 的章永不重抽（图谱记旧事实，越写越漂）
    - 已有任务在跑时 start 会抛 ValueError（连写多章时自动同步会静默丢章）：
      改为把该章标记回 pending，等当前任务结束后增量分析会重抽它，不丢。
    """
    # 空章不抽取（2026-09-22，UI 点测发现）：向导建书的第 1 章是空占位
    # （「（空）」/0 字），抽取任务照样跑 —— LLM 在没有正文时会把**提示词里的
    # few-shot 示例**当成内容「抽」出来（实测书 108 抽出「韩立…七玄门」，
    # 污染事实库 → 写下一章时记忆锚点把示例人名带进正文，正文完全跑偏）。
    try:
        from shared.models.chapter import Chapter as _Ch

        from app.core.database import SessionLocal as _SL
        from ._guard import _is_blank_chapter

        with _SL() as _db:
            _c = (
                _db.query(_Ch)
                .filter(_Ch.story_id == story_id, _Ch.chapter_number == chapter_number)
                .first()
            )
        if _c is None or _is_blank_chapter(_c.novel_content):
            logger.info("写后事实同步跳过（空章）story=%s ch=%s", story_id, chapter_number)
            return
    except Exception as exc:  # noqa: BLE001 自检失败按原逻辑继续
        logger.debug("空章判定跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    try:
        from app.services import memory_facts

        active = await memory_facts.get_active_extraction(story_id)
        if active:
            # 已有抽取任务在跑：不打断，标记待重抽（下次增量分析覆盖）
            try:
                from src.db import analysis_task_store

                await analysis_task_store.update_chapter_analysis_status(
                    str(story_id), chapter_number, "pending"
                )
            except Exception as exc:
                logger.debug("mark chapter pending failed story=%s ch=%s: %s", story_id, chapter_number, exc)
            # 挂一个等待者：当前任务结束后自动补抽本章（否则该章事实永远缺失）
            spawn(
                _deferred_extract(story_id, chapter_number),
                name=f"deferred-extract-{chapter_number}",
            )
            return
        await memory_facts.start_fact_extraction(
            story_id,
            chapter_start=chapter_number,
            chapter_end=chapter_number,
            force=True,
        )
    except Exception as exc:
        logger.debug("写后事实同步跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)


def _commit_chapter_html(ctx: RunContext[_ConvDeps], chapter_number: int, html: str, unit: str = "章", title: str = "") -> None:
    """统一落盘：快照旧内容（快照的是**旧**内容，旧内容为空也照样快照，撤销可恢复空）
    → 写入 HTML → commit。注意：**新正文为空会被拒绝**（见下方守卫）。

    章节不存在时自动创建（大纲外新章：写第N章的语义 = 没有就建出来），
    避免「必须先 create_chapter 才能 write_chapter」的鸡生蛋流程。
    """
    # 空正文绝不落库：与 tool_append 同一约定（"正文为空，未写入。"）。
    # 起因：上游偶发返回空正文（模型把预算花在思考上），旧代码会照样建章，
    # 导致库里出现 0 字章节（已发生：story 69 第 32 章）。
    if not re.sub(r"<[^>]+>", "", html or "").replace("&nbsp;", " ").strip():
        raise RuntimeError("正文为空，未落库。请重新生成该章后重试。")

    with SessionLocal() as db:
        chapter = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == ctx.deps.story_id,
                Chapter.chapter_number == chapter_number,
            )
            .first()
        )
        if not chapter:
            from shared.models.story import Story, Volume
            from app.services import story_service

            story = db.get(Story, ctx.deps.story_id)
            if not story:
                raise NotFound("作品不存在。")
            volume = (
                db.query(Volume)
                .filter(Volume.story_id == story.id)
                .order_by(Volume.volume_number)
                .first()
            )
            if not volume:
                volume = story_service.ensure_default_volume(
                    db, story.id, user_id=story.user_id
                )
            chapter = Chapter(
                user_id=ctx.deps.user_id,
                story_id=story.id,
                volume_id=volume.id,
                chapter_number=chapter_number,
                title=(title or "").strip()[:255] or f"第{chapter_number}{unit}",
                novel_content="",
                content_source="chat",
            )
            db.add(chapter)
            db.flush()
        else:
            if title and not chapter.title:
                chapter.title = title[:255]
            snapshot_chapter_revision(
                db, chapter, chapter.novel_content, throttle=False,
            )
        chapter.novel_content = html
        if not chapter.content_source:
            chapter.content_source = "chat"
        db.commit()


def _after_write_sync(ctx: RunContext[_ConvDeps], chapter_number: int, kind: str = "chapter") -> None:
    """统一写后联动：缓存失效 + 后台抽取该章事实进图谱（世界记忆联动）。"""
    _invalidate_story_cache(ctx.deps.story_id)
    if ctx.deps.auto_sync:
        spawn(
            _sync_written_chapter(ctx.deps.story_id, chapter_number),
            name=f"sync-written-{kind}-{chapter_number}",
        )


async def _deferred_extract(story_id: int, chapter_number: int) -> None:
    """等当前抽取任务结束后补抽该章（最多等 15 分钟）。

    写章时若已有抽取任务在跑，_sync_written_chapter 会把该章标记回 pending 并
    返回 —— 此前**没有任何人再处理它**（实测书 101 第 2~4 章因此从未抽取，
    记忆链从第 1 章起冻住、后面每章锚点都是过期状态）。这里补上自愈等待。
    """
    from app.services import memory_facts

    for _ in range(45):                      # 45 × 20s = 15 分钟
        await asyncio.sleep(20)
        try:
            active = await memory_facts.get_active_extraction(story_id)
        except Exception:
            active = None
        if active:
            continue
        try:
            task_id, err = await memory_facts.start_fact_extraction(
                story_id, chapter_start=chapter_number, chapter_end=chapter_number, force=True,
            )
            logger.info("延迟补抽第%s章 story=%s → task=%s %s", chapter_number, story_id, task_id, err or "")
        except Exception as exc:  # noqa: BLE001
            logger.warning("延迟补抽失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
        return
    logger.warning("延迟补抽放弃（抽取任务长时间占用）story=%s ch=%s", story_id, chapter_number)


# ─── 文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」 ───

