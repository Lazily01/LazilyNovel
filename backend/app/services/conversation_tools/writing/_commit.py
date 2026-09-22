"""统一落盘与写后联动：快照->写 HTML->缓存失效->后台图谱同步。"""
from __future__ import annotations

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

    空章判定、已有任务在跑时的「标记 pending + 挂等待者」、以及「同一版正文只抽
    一次」的记账，都已收进 memory_facts.sync_chapter_facts（2026-09-22：此前
    保存接口与这里各实现一套，且都在无条件重抽，实测同一章被抽 2~7 次）。
    """
    try:
        from app.services import memory_facts

        await memory_facts.sync_chapter_facts(story_id, chapter_number)
    except Exception as exc:  # noqa: BLE001 同步失败不阻塞写作主流程
        logger.debug("写后事实同步跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)


def commit_chapter_html(
    *,
    story_id: int,
    user_id: int,
    chapter_number: int,
    html: str,
    unit: str = "章",
    title: str = "",
) -> None:
    """落盘核心（不依赖 RunContext）：快照 → 写 HTML → commit。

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
        chapter = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == story_id,
                Chapter.chapter_number == chapter_number,
            )
            .first()
        )
        if not chapter:
            from shared.models.story import Story, Volume
            from app.services import story_service

            story = db.get(Story, story_id)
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
                user_id=user_id,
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


def _commit_chapter_html(ctx: RunContext[_ConvDeps], chapter_number: int, html: str, unit: str = "章", title: str = "") -> None:
    """对话 agent 路径的落盘包装（委托 `commit_chapter_html`，行为完全一致）。"""
    commit_chapter_html(
        story_id=ctx.deps.story_id,
        user_id=ctx.deps.user_id,
        chapter_number=chapter_number,
        html=html,
        unit=unit,
        title=title,
    )


def _after_write_sync(ctx: RunContext[_ConvDeps], chapter_number: int, kind: str = "chapter") -> None:
    """统一写后联动：缓存失效 + 后台抽取该章事实进图谱（世界记忆联动）。"""
    _invalidate_story_cache(ctx.deps.story_id)
    if ctx.deps.auto_sync:
        spawn(
            _sync_written_chapter(ctx.deps.story_id, chapter_number),
            name=f"sync-written-{kind}-{chapter_number}",
        )


# ─── 文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」 ───

