"""作品记忆子路由：事实抽取任务（记忆同步）+ 状态 + 伏笔。

数据源已从 Graphiti 知识图谱切换到 analysis_engine 的事实层
（ChapterFact 聚合，见 app.services.memory_facts）。

保留端点（前端 GraphStatusBar / MemoryDashboard / ForeshadowingPanel 在用）：
- build-graph（作品/单章/按卷）→ 事实抽取分析任务
- build-graph-active / cancel-graph-build → 任务状态 / 取消
- graph-status → 记忆同步状态
- foreshadowing 列表 / 状态转移 / 手动状态
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_story
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.plain_text import html_to_plain
from app.schemas.graph import ForeshadowingStatusIn
from app.core.database import SessionLocal
from app.services import memory_facts
from app.services.chapter_status import chapter_statuses

logger = get_logger("routers.graph")

router = APIRouter(prefix="/api/stories", tags=["graph"], dependencies=[Depends(get_current_user)])


def _started(task_id: str | None, err: str) -> dict:
    """统一构建响应形状：前端以 status=='conflict' 判定已有任务在跑。"""
    if task_id:
        return {"task_id": task_id, "status": "processing", "message": ""}
    return {"task_id": None, "status": "conflict", "message": err}


# ─── 记忆同步（事实抽取） ────────────────────────────


@router.post("/{story_id}/reindex-vectors")
async def reindex_vectors(
    story: Story = Depends(get_owned_story),
    chapter_start: int = Query(default=1, ge=1),
    chapter_end: int | None = Query(default=None, ge=1),
):
    """仅重建当前向量模型的索引，不重新调用文本模型或改写正文事实。"""
    from app.exceptions import BadRequest
    from src.services import embedding_service

    if chapter_end is not None and chapter_end < chapter_start:
        raise BadRequest("结束章号不能小于开始章号")
    try:
        return await embedding_service.rebuild_vectors_from_facts(
            str(story.id), chapter_start=chapter_start, chapter_end=chapter_end,
        )
    except embedding_service.EmbeddingDimensionError as exc:
        raise BadRequest(str(exc)) from exc


def _chapter_number_for_graph(story_id: int, chapter_id: int) -> int | None:
    """该章章号；章节不存在返回 None，空正文占位章返回 0。同步函数，只在 to_thread 里调用。

    这里要读整行（含正文）才能判空章，正文可能很长，所以不放在事件循环上。
    """
    with SessionLocal() as db:
        chapter = (
            db.query(Chapter)
            .filter(Chapter.id == chapter_id, Chapter.story_id == story_id)
            .first()
        )
        if chapter is None:
            return None
        if not html_to_plain(chapter.novel_content).strip():
            return 0
        return chapter.chapter_number


def _volume_chapter_bounds(story_id: int, volume_id: int) -> tuple[int, int] | None:
    """该卷首尾章号（章号序）。无章节返回 None。同步函数，只在 to_thread 里调用。"""
    with SessionLocal() as db:
        numbers = [
            n
            for (n,) in db.query(Chapter.chapter_number)
            .filter(Chapter.story_id == story_id, Chapter.volume_id == volume_id)
            .order_by(Chapter.chapter_number)
            .all()
        ]
    if not numbers:
        return None
    return numbers[0], numbers[-1]


@router.post("/{story_id}/build-graph")
async def build_graph(
    story: Story = Depends(get_owned_story),
    force: bool = False,
    deep_review: bool = False,
):
    """全量同步：分析全部未完成章节（默认走轻量主抽取，不阻塞整本 7 段深审）。

    force=true：重抽全部章节（抽取规则/词表/消歧升级后需重跑时用）。
    deep_review=true：显式开启 7 段 grounding 原文深度复核。
    """
    task_id, err = await memory_facts.start_fact_extraction(
        story.id, force=force, deep_review=deep_review,
    )
    return _started(task_id, err)


@router.post("/{story_id}/chapters/{chapter_id}/build-graph")
async def build_graph_chapter(
    story: Story = Depends(get_owned_story),
    chapter_id: int = 0,
    deep_review: bool = False,
    db: Session = Depends(get_db),
):
    """单章同步：写完一章后单独重分析（force=True 只表示忽略旧完成态，默认轻量抽取）。"""
    chapter_number = await asyncio.to_thread(_chapter_number_for_graph, story.id, chapter_id)
    if chapter_number is None:
        from app.exceptions import BadRequest
        raise BadRequest("章节不存在")
    # 空章（预建占位/无正文）无事实可抽，直接跳过——避免无意义记忆记录
    if chapter_number == 0:
        return _started(None, "")

    task_id, err = await memory_facts.start_fact_extraction(
        story.id,
        chapter_start=chapter_number,
        chapter_end=chapter_number,
        force=True,
        deep_review=deep_review,
    )
    return _started(task_id, err)


@router.post("/{story_id}/volumes/{volume_id}/build-graph")
async def build_graph_volume(
    story: Story = Depends(get_owned_story),
    volume_id: int = 0,
    db: Session = Depends(get_db),
):
    """按卷同步：只分析该卷下的章节。"""
    from app.exceptions import BadRequest

    bounds = await asyncio.to_thread(_volume_chapter_bounds, story.id, volume_id)
    if bounds is None:
        raise BadRequest("该卷下没有章节")

    task_id, err = await memory_facts.start_fact_extraction(
        story.id,
        chapter_start=bounds[0],
        chapter_end=bounds[1],
        force=False,
    )
    return _started(task_id, err)


@router.get("/{story_id}/build-graph-active")
async def build_graph_active(story: Story = Depends(get_owned_story)):
    """当前进行中的分析任务（供前端轮询）。

    paused 不算进行中：那是被暂停/服务重启恢复的死任务，返回 idle 避免
    “正在分析 99%”永久卡死；分析页有自己的暂停态 UI（走任务详情+WS）。
    """
    active = await memory_facts.get_active_extraction(story.id)
    if not active or active["status"] == "paused":
        return {"task_id": None, "status": "idle", "progress": 0, "message": ""}

    total = active["chapter_end"] - active["chapter_start"] + 1
    done = max(0, (active.get("current_chapter") or active["chapter_start"]) - active["chapter_start"] + 1)
    progress = int(done / total * 100) if total > 0 else 0
    # 章节全部分析完（100%）≠ 任务完成：收尾（报告/回填）仍在跑，封顶 99，
    # 避免前端“100% 还在分析”的错乱；真正完成后 active 返回 None（status=idle）。
    if progress >= 100:
        progress = 99
    return {
        "task_id": active["task_id"],
        "status": "processing",
        "progress": progress,
        "message": f"正在分析第 {active.get('current_chapter') or active['chapter_start']} 章",
    }


def _written_chapter_numbers(story_id: int) -> list[int]:
    """「写了正文的章节号」——同步 ORM 读，调用方放线程里跑（见下方 to_thread）。"""
    with SessionLocal() as db:
        rows = (
            db.query(Chapter.id, Chapter.chapter_number, Chapter.novel_content, Chapter.content_version)
            .filter(Chapter.story_id == story_id, Chapter.novel_content.isnot(None))
            .order_by(Chapter.chapter_number)
            .all()
        )
        states = chapter_statuses(db, rows)
    return [n for n, state in states.items() if n > 0 and state == "written"]


@router.get("/{story_id}/memory-chain")
async def memory_chain(story: Story = Depends(get_owned_story)):
    """记忆链健康度（写作页状态行用）：写了几章 / 抽取到几章 / 缺哪些。

    2026-09-22 补：此前「写章后自动抽取被卡死任务挡住」这件事**用户完全看不见**
    （实测书 101 写了 4 章、事实库里只有第 1 章，记忆链冻死而无人知）。这里把
    缺口暴露出来，并给出一键补抽。
    """
    from sqlalchemy import select as _select

    from shared.models.analyzer import AnalyzerChapter
    from src.db.database import async_session

    written = await asyncio.to_thread(_written_chapter_numbers, story.id)

    extracted: set[int] = set()
    try:
        async with async_session() as session:
            rows = (
                await session.execute(
                    _select(AnalyzerChapter.chapter_num).where(
                        AnalyzerChapter.novel_id == str(story.id),
                        AnalyzerChapter.analysis_status == "completed",
                    )
                )
            ).all()
            extracted = {r[0] for r in rows}
        # Re-extraction can mark a leaf processing while its old, same-source
        # paid facts remain active. That is an upgrade, not a missing memory.
        from src.services.entity_aggregator.chapter_facts import _load_chapter_facts
        retained = await _load_chapter_facts(str(story.id))
        extracted.update(fact.chapter_id for fact in retained if fact.chapter_id > 0 and fact.source_digest)
    except Exception as exc:  # noqa: BLE001 读不到就按「未抽取」呈现，不阻塞页面
        logger.warning("记忆链查询失败 story=%s: %s", story.id, exc)

    if (story.length_type or "long") == "short":
        # 短篇是轻量模式：默认不自动抽取，「未抽取」不是缺口，不该天天报警。
        return {
            "written_chapters": len(written),
            "extracted_chapters": len([n for n in written if n in extracted]),
            "missing_chapters": [],
            "missing_count": 0,
            "latest_written": max(written) if written else 0,
            "latest_extracted": max([n for n in written if n in extracted], default=0),
            "active_task": None,
            "healthy": True,
            "mode": "short",
        }

    missing = [n for n in written if n not in extracted]
    active = await memory_facts.get_active_extraction(story.id)
    return {
        "written_chapters": len(written),
        "extracted_chapters": len([n for n in written if n in extracted]),
        "missing_chapters": missing[:50],
        "missing_count": len(missing),
        "latest_written": max(written) if written else 0,
        "latest_extracted": max([n for n in written if n in extracted], default=0),
        "active_task": active,
        "healthy": not missing and not active,
    }


@router.get("/{story_id}/extraction-metrics")
def extraction_metrics(story: Story = Depends(get_owned_story), db: Session = Depends(get_db)):
    """按章统计抽取的 LLM 调用次数 / token / 耗时（埋点查询）。

    数据来自 UsageLog：抽取管线每章进入 usage scope（purpose='extract'），
    每次 LLM 调用都记到 chapter_id。用来回答「抽一章到底几次调用、多久、失败几次」，
    给「要不要分层抽取」提供实测依据，而不是按代码结构猜。
    """
    from sqlalchemy import case, func

    from app.models.usage import UsageLog

    rows = (
        db.query(
            UsageLog.chapter_id,
            UsageLog.pending_chapter_number,
            func.count(UsageLog.id),
            func.coalesce(func.sum(UsageLog.tokens), 0),
            func.coalesce(func.sum(UsageLog.duration_ms), 0),
            func.coalesce(func.sum(case((UsageLog.success.is_(False), 1), else_=0)), 0),
        )
        .filter(UsageLog.story_id == story.id, UsageLog.purpose == "extract")
        .group_by(UsageLog.chapter_id, UsageLog.pending_chapter_number)
        .all()
    )
    number_by_id = {
        chapter_id: number
        for chapter_id, number in (
            db.query(Chapter.id, Chapter.chapter_number)
            .filter(Chapter.story_id == story.id)
            .all()
        )
    }
    chapters = []
    for chapter_id, pending_number, calls, tokens, duration_ms, failed in rows:
        chapters.append({
            "chapter_number": number_by_id.get(chapter_id, pending_number),
            "calls": int(calls),
            "tokens": int(tokens),
            "duration_ms": int(duration_ms),
            "failed_calls": int(failed),
        })
    chapters.sort(key=lambda item: (item["chapter_number"] is None, item["chapter_number"] or 0))
    return {
        "story_id": story.id,
        "chapters": chapters,
        "total": {
            "calls": sum(item["calls"] for item in chapters),
            "tokens": sum(item["tokens"] for item in chapters),
            "duration_ms": sum(item["duration_ms"] for item in chapters),
            "failed_calls": sum(item["failed_calls"] for item in chapters),
        },
    }


@router.post("/{story_id}/memory-chain/backfill")
async def memory_chain_backfill(
    story: Story = Depends(get_owned_story),
    deep_review: bool = False,
):
    """补抽缺失章节（记忆链缺口一键修复，默认轻量抽取）。"""
    from sqlalchemy import select as _select

    from shared.models.analyzer import AnalyzerChapter
    from src.db.database import async_session

    written = await asyncio.to_thread(_written_chapter_numbers, story.id)
    extracted: set[int] = set()
    try:
        async with async_session() as session:
            rows = (
                await session.execute(
                    _select(AnalyzerChapter.chapter_num).where(
                        AnalyzerChapter.novel_id == str(story.id),
                        AnalyzerChapter.analysis_status == "completed",
                    )
                )
            ).all()
            extracted = {r[0] for r in rows}
    except Exception:  # noqa: BLE001
        pass
    missing = [n for n in written if n not in extracted]
    if not missing:
        return {"started": False, "message": "记忆链完整，无需补抽"}
    task_id, err = await memory_facts.start_fact_extraction(
        story.id, chapter_start=min(missing), chapter_end=max(missing), force=True,
        target_chapters=missing, deep_review=deep_review,
    )
    return {"started": bool(task_id), "task_id": task_id, "error": err, "missing": len(missing)}


@router.post("/{story_id}/cancel-graph-build")
async def cancel_graph_build(story: Story = Depends(get_owned_story)):
    """中断进行中的分析任务（当前章节处理完后停止）。"""
    active = await memory_facts.get_active_extraction(story.id)
    if active:
        await memory_facts.cancel_fact_extraction(active["task_id"])
    return {"ok": True, "message": "已发送取消信号，当前章节处理完后停止"}


@router.post("/{story_id}/resume-graph-build")
async def resume_graph_build(story: Story = Depends(get_owned_story)):
    """恢复被暂停的分析任务（服务重启等导致 paused，从断点续跑）。"""
    active = await memory_facts.get_active_extraction(story.id)
    if active and active.get("status") == "paused":
        ok = await memory_facts.resume_fact_extraction(active["task_id"])
        if ok:
            return {"ok": True, "message": "已恢复分析，从断点继续"}
    return {"ok": False, "message": "没有可恢复的暂停任务"}


@router.get("/{story_id}/graph-status")
async def graph_status(story: Story = Depends(get_owned_story)):
    """记忆同步状态：已同步章节数 + 实体/伏笔统计。"""
    return await memory_facts.get_memory_status(story.id)


@router.get("/{story_id}/graph-characters")
async def graph_characters(story: Story = Depends(get_owned_story)):
    """作品记忆中发现的人物实体（设定面板「从记忆发现角色」用）。"""
    characters = await memory_facts.get_all_characters(story.id)
    return {"characters": characters}


# ─── 写作召回（边写边召回：光标上下文 → 相关记忆） ───


class RecallIn(BaseModel):
    context: str


@router.post("/{story_id}/recall")
async def recall_story(
    payload: RecallIn,
    story: Story = Depends(get_owned_story),
):
    """写作时上下文召回：返回与当前段落相关的角色/伏笔/事实（超时静默降级）。"""
    from app.services.recall_service import recall_for_context

    return await recall_for_context(story.id, payload.context)


# ─── 伏笔 ───────────────────────────────────────────


@router.get("/{story_id}/foreshadowing")
async def list_foreshadowing(story: Story = Depends(get_owned_story)):
    """正文已埋伏笔列表（规划种子另在蓝图展示）。"""
    items = await memory_facts.get_foreshadowing(story.id, include_planned=False)
    transitions = await memory_facts.get_foreshadowing_transitions(story.id)
    return {"foreshadowing": items, "transitions": transitions}


@router.get("/{story_id}/foreshadowing/transitions")
async def list_foreshadowing_transitions(story: Story = Depends(get_owned_story)):
    """伏笔状态流转（从章节事实**派生**，见 memory_facts.get_foreshadowing_transitions）。

    历史：本接口一直硬编码 `return []`，同一时刻 `foreshadowing_transitions` 表也恒空
    （表有、UI 面有、身份规则有，唯独没人写入）。现在改成派生，三处一次接通。
    """
    from app.services import memory_facts

    return {"transitions": await memory_facts.get_foreshadowing_transitions(story.id)}


@router.put("/{story_id}/foreshadowing/{foreshadowing_uuid}/status")
async def update_foreshadowing_status(
    payload: ForeshadowingStatusIn,
    story: Story = Depends(get_owned_story),
    foreshadowing_uuid: str = "",
):
    """手动修改伏笔状态（作者判定）。"""
    return await memory_facts.set_foreshadowing_status_manual(
        story.id, foreshadowing_uuid, payload.status
    )
