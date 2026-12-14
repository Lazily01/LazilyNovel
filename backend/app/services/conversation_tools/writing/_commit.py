"""统一落盘与写后联动：快照->写 HTML->缓存失效->后台图谱同步。"""
from __future__ import annotations

import re

from sqlalchemy.exc import IntegrityError

from app.exceptions import Conflict, NotFound

from app.core.database import SessionLocal
from shared.models.chapter import Chapter, FACTS_SYNC_PENDING_HASH

from pydantic_ai import RunContext

from app.core.background import spawn
from app.core.logging import get_logger
from app.services.chapter_text import is_blank_chapter, snapshot_chapter_revision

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

    空章判定、已有任务在跑时的「标记 pending + 挂等待者」、以及「同一版正文只抽
    一次」的记账，都已收进 memory_facts.sync_chapter_facts（2026-09-22：此前
    保存接口与这里各实现一套，且都在无条件重抽，实测同一章被抽 2~7 次）。
    """
    try:
        from app.services import memory_facts

        await memory_facts.sync_chapter_facts(story_id, chapter_number)
    except Exception as exc:  # noqa: BLE001 同步失败不阻塞写作主流程
        logger.debug("写后事实同步跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)


async def _sync_written_range(story_id: int, start: int, end: int) -> None:
    try:
        from app.services import memory_facts

        await memory_facts.sync_chapter_range_facts(story_id, start, end)
    except Exception as exc:  # noqa: BLE001 同步失败不阻塞写作主流程
        logger.debug("写后范围事实同步跳过 story=%s %s-%s: %s", story_id, start, end, exc)


def commit_chapter_html(
    *,
    story_id: int,
    user_id: int,
    chapter_number: int,
    html: str,
    expected_content_version: int,
    unit: str = "章",
    title: str = "",
    turn_id: int | None = None,
    auto_sync: bool = True,
    expected_previous_content_version: int | None = None,
) -> None:
    """落盘核心（不依赖 RunContext）：核对正文版本 → 快照 → 写 HTML → commit。

    抽出来是为了让**非对话路径**也能走同一套落盘（HTTP「修这一章」入口）：
    否则两条路径的落盘行为（快照/建章/content_source）会各自漂移。
    """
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
        from app.services.conversation_turns import fence_turn_write
        from shared.models.story import Story, Volume

        fence_turn_write(db, turn_id)
        story = None
        if expected_content_version == 0:
            # 新章没有 Chapter 行可锁。同一作品内的并行建章先锁 Story，
            # 再查 Chapter；与手动保存（只锁 Chapter）不形成反向锁序。
            story = db.query(Story).filter(Story.id == story_id).with_for_update().one_or_none()
            if story is None:
                raise NotFound("作品不存在。")
        if expected_previous_content_version is not None and chapter_number > 1:
            previous = (
                db.query(Chapter)
                .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number - 1)
                .with_for_update()
                .first()
            )
            previous_version = previous.content_version if previous else 0
            if previous_version != expected_previous_content_version:
                raise Conflict("上一章在 AI 生成期间已被修改，续章未写入；请先核对已保存原文。")
        chapter = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == story_id,
                Chapter.chapter_number == chapter_number,
            )
            .with_for_update()
            .first()
        )
        current_version = chapter.content_version if chapter else 0
        if current_version != expected_content_version:
            raise Conflict(
                "这一章在 AI 生成期间已被修改，迟到的结果未覆盖新稿",
                detail={"current_version": current_version},
            )
        if not chapter:
            story = story or db.get(Story, story_id)
            if not story:
                raise NotFound("作品不存在。")
            volume = (
                db.query(Volume)
                .filter(Volume.story_id == story.id)
                .order_by(Volume.volume_number)
                .first()
            )
            if not volume:
                # ensure_default_volume 内部会 commit，导致这里提前释放 Story
                # 与 turn 的写入锁；默认卷必须和正文保持同一事务。
                volume = Volume(
                    story_id=story.id, volume_number=1, title="第一卷",
                    user_id=story.user_id,
                )
                db.add(volume)
                db.flush()
            chapter = Chapter(
                user_id=user_id,
                story_id=story.id,
                volume_id=volume.id,
                chapter_number=chapter_number,
                title=(title or "").strip()[:255] or f"第{chapter_number}{unit}",
                novel_content="",
                content_source="chat",
            )
            db.add(chapter)
            try:
                db.flush()
            except IntegrityError as exc:
                # 手动建章不锁 Story；若它恰好在检查后插入，唯一约束仍可
                # 阻止覆盖，并把这一场竞态作为正常版本冲突报告给作者。
                constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
                sqlite_duplicate = (
                    "UNIQUE constraint failed: chapters.story_id, chapters.chapter_number"
                    in str(exc.orig)
                )
                if constraint == "uq_chapters_story_number" or sqlite_duplicate:
                    raise Conflict("这一章在 AI 生成期间已被新建，迟到的结果未覆盖新章") from exc
                raise
        else:
            if title and not chapter.title:
                chapter.title = title[:255]
            snapshot_chapter_revision(
                db, chapter, chapter.novel_content, throttle=False,
            )
        chapter.novel_content = html
        chapter.content_source = "chat"
        from app.services import memory_facts

        if (
            memory_facts.auto_fact_sync_enabled(story_id, auto_sync=auto_sync, db=db)
            and chapter.facts_content_hash is None
            and chapter.facts_task_id is None
            and not is_blank_chapter(html)
        ):
            # 与正文同事务落盘，覆盖 commit 与后台任务之间的进程退出窗口。
            chapter.facts_content_hash = FACTS_SYNC_PENDING_HASH
        # 新章写作时，模型调用先于章节行发生。用量日志暂存章号，
        # 正文与归属在同一事务提交，失败不会让费用挂到错误章节。
        from app.models.usage import UsageLog

        db.query(UsageLog).filter(
            UsageLog.story_id == story_id,
            UsageLog.chapter_id.is_(None),
            UsageLog.pending_chapter_number == chapter_number,
        ).update(
            {UsageLog.chapter_id: chapter.id, UsageLog.pending_chapter_number: None},
            synchronize_session=False,
        )
        db.commit()

    # 正文已提交后才滚动蓝图。蓝图是派生进度；它失败不能把已经保存的正文
    # 误报成写作失败，否则上层可能重试同章并覆盖作者随后做的修改。
    try:
        from app.services.blueprint_service import sync_blueprint_progress

        sync_blueprint_progress(story_id)
    except Exception as exc:  # noqa: BLE001 正文提交成功不能因派生状态失败而回滚
        logger.warning("写后蓝图进度同步失败 story=%s ch=%s: %s", story_id, chapter_number, exc)


def _commit_chapter_html(
    ctx: RunContext[_ConvDeps], chapter_number: int, html: str,
    *, expected_content_version: int, unit: str = "章", title: str = "",
    expected_previous_content_version: int | None = None,
) -> None:
    """对话 agent 路径的落盘包装（委托 `commit_chapter_html`，行为完全一致）。"""
    from ._guard import _author_write_refusal

    refusal = _author_write_refusal(ctx.deps, chapter_number)
    if refusal:
        raise Conflict(refusal)
    commit_chapter_html(
        story_id=ctx.deps.story_id,
        user_id=ctx.deps.user_id,
        chapter_number=chapter_number,
        html=html,
        expected_content_version=expected_content_version,
        unit=unit,
        title=title,
        turn_id=ctx.deps.turn_id,
        auto_sync=ctx.deps.auto_sync,
        expected_previous_content_version=expected_previous_content_version,
    )
    ctx.deps.turn_committed_chapters.add(chapter_number)


def _after_write_sync(ctx: RunContext[_ConvDeps], chapter_number: int, kind: str = "chapter") -> None:
    """统一写后联动：缓存失效 + 后台抽取该章事实进图谱（世界记忆联动）。

    短篇走轻量模式：默认不自动抽取，作者可在记忆面板手动同步。
    """
    _invalidate_story_cache(ctx.deps.story_id)
    if ctx.deps.auto_sync:
        from app.services import memory_facts

        if not memory_facts.auto_fact_sync_enabled(ctx.deps.story_id, auto_sync=ctx.deps.auto_sync):
            logger.info("单章短篇跳过自动事实抽取 story=%s ch=%s", ctx.deps.story_id, chapter_number)
            return
        batch_kind = kind in ("chapter", "episode")
        every = max(1, int(getattr(ctx.deps, "fact_sync_every", 5) or 5))
        if batch_kind and getattr(ctx.deps, "wait_for_fact_sync", False):
            logger.info("事实抽取交由批量检查点 story=%s ch=%s", ctx.deps.story_id, chapter_number)
            return
        if batch_kind and every > 1 and chapter_number % every != 0:
            logger.info(
                "事实抽取按检查点延后 story=%s ch=%s（每%s章）",
                ctx.deps.story_id, chapter_number, every,
            )
            return
        if batch_kind and every > 1:
            start = max(1, chapter_number - every + 1)
            task = _sync_written_range(ctx.deps.story_id, start, chapter_number)
            name = f"sync-written-{kind}-{start}-{chapter_number}"
        else:
            task = _sync_written_chapter(ctx.deps.story_id, chapter_number)
            name = f"sync-written-{kind}-{chapter_number}"
        try:
            spawn(task, name=name)
        except Exception as exc:  # noqa: BLE001 正文已保存，后台调度失败不应误报落库失败
            task.close()
            logger.warning("写后事实同步调度失败 story=%s ch=%s: %s", ctx.deps.story_id, chapter_number, exc)


# ─── 文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」 ───
