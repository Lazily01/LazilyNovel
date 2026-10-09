"""Analysis task management endpoints."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import csv
import io
from urllib.parse import quote

from fastapi import APIRouter
from shared.exceptions import BadRequest, Conflict, NotFound
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from sqlalchemy import func, select, update

from shared.models.analyzer import (
    AnalyzerAnalysisTask,
    AnalyzerChapter,
    AnalyzerChapterFact,
    AnalyzerLayerLayout,
    AnalyzerMapLayout,
    AnalyzerMapUserOverride,
    AnalyzerNovel,
    AnalyzerWorldStructure,
)
from src.db import (
    analysis_task_store,
    chapter_fact_store,
    novel_store,
)
from src.db.database import async_session
from src.services.analysis_service import get_analysis_service
from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

router = APIRouter(prefix="", tags=["analysis"])


class AnalyzeRequest(BaseModel):
    chapter_start: int | None = None
    chapter_end: int | None = None
    force: bool = False  # True to re-analyze already-completed chapters


class PatchTaskRequest(BaseModel):
    status: str  # "paused" | "running" | "cancelled"


@router.get("/active")
async def get_active_analyses():
    """Return novel IDs with their active analysis status (running/paused/retrying)."""
    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerAnalysisTask.novel_id, AnalyzerAnalysisTask.status).where(
                    AnalyzerAnalysisTask.status.in_(("running", "paused"))
                )
            )
        ).all()
        # If multiple tasks per novel, prefer 'running' over 'paused'
        result: dict[str, str] = {}
        for novel_id, status in rows:
            if novel_id not in result or status == "running":
                result[novel_id] = status
    # Also include novels with active retries
    service = get_analysis_service()
    for novel_id in service.get_retrying_novel_ids():
        if novel_id not in result:
            result[novel_id] = "running"
    return {"items": [{"novel_id": k, "status": v} for k, v in result.items()]}


@router.post("/novels/{novel_id}/analyze")
async def start_analysis(novel_id: str, req: AnalyzeRequest | None = None):
    """Trigger full or range analysis for a novel."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    chapter_start = 1
    chapter_end = novel["total_chapters"]
    if req:
        if req.chapter_start is not None:
            chapter_start = req.chapter_start
        if req.chapter_end is not None:
            chapter_end = req.chapter_end

    if chapter_start < 1 or chapter_end > novel["total_chapters"] or chapter_start > chapter_end:
        raise BadRequest("无效的章节范围")

    force = req.force if req else False

    service = get_analysis_service()
    try:
        task_id = await service.start(novel_id, chapter_start, chapter_end, force=force)
    except ValueError as e:
        raise Conflict(str(e))

    return {"task_id": task_id, "status": "running"}


@router.patch("/tasks/{task_id}")
async def patch_task(task_id: str, req: PatchTaskRequest):
    """Pause, resume, or cancel an analysis task."""
    task = await analysis_task_store.get_task(task_id)
    if not task:
        raise NotFound("任务不存在")

    service = get_analysis_service()
    try:
        if req.status == "paused":
            await service.pause(task_id)
        elif req.status == "running":
            await service.resume(task_id)
        elif req.status == "cancelled":
            await service.cancel(task_id)
        else:
            raise BadRequest(f"无效的状态: {req.status}")
    except ValueError as e:
        raise BadRequest(str(e))

    return {"task_id": task_id, "status": req.status}


@router.get("/tasks/{task_id}")
async def get_task(task_id: str):
    """Query task status and progress."""
    task = await analysis_task_store.get_task(task_id)
    if not task:
        raise NotFound("任务不存在")
    return task


@router.get("/novels/{novel_id}/analysis/latest")
async def get_latest_task(novel_id: str):
    """Get the most recent analysis task for a novel, with cumulative stats."""
    task = await analysis_task_store.get_latest_task(novel_id)
    if not task:
        # 无任务时返回完整结构，避免前端访问 quality/timing/failed_chapters 等字段时 undefined 崩溃
        return {
            "task": None,
            "stats": {"entities": 0, "relations": 0, "events": 0},
            "quality": {"truncated_chapters": 0, "segmented_chapters": 0, "total_segments": 0},
            "timing": None,
            "failed_chapters": [],
            "retry_progress": None,
        }

    # Present current usable prose counts; quality remains an audit of actual
    # extraction attempts, including incomplete results and old source versions.
    stats = {"entities": 0, "relations": 0, "events": 0}
    quality = {"truncated_chapters": 0, "segmented_chapters": 0, "total_segments": 0}
    if task["status"] in ("running", "paused", "completed", "completed_with_errors"):
        all_facts = await chapter_fact_store.get_all_chapter_facts(novel_id)
        for fact in await _load_chapter_facts(novel_id):
            if fact.chapter_id <= 0:
                continue
            stats["entities"] += len(fact.characters) + len(fact.locations)
            stats["relations"] += len(fact.relationships)
            stats["events"] += len(fact.events)
        for ef in all_facts:
            if ef["chapter_number"] <= 0:
                continue
            if ef.get("is_truncated"):
                quality["truncated_chapters"] += 1
            seg = ef.get("segment_count", 1)
            if seg > 1:
                quality["segmented_chapters"] += 1
            quality["total_segments"] += seg

    timing = None
    retry_progress = None
    service = get_analysis_service()
    if task["status"] in ("running", "paused"):
        timing = service.get_live_timing(novel_id)
    else:
        # 终态：透出落库的 timing_summary（含 errors 详情 / failed_chapters），
        # completed_with_errors 不再只有状态没有原因
        timing = task.get("timing_summary") or None
    retry_progress = service.get_retry_progress(novel_id)

    failed_chapters = await analysis_task_store.get_failed_chapters(novel_id)

    return {
        "task": task,
        "stats": stats,
        "quality": quality,
        "timing": timing,
        "failed_chapters": failed_chapters,
        "retry_progress": retry_progress,
    }


@router.post("/novels/{novel_id}/analysis/retry-failed")
async def retry_failed_chapters(novel_id: str):
    """Retry all failed chapters for the latest task."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    service = get_analysis_service()
    try:
        result = await service.retry_failed_chapters(novel_id)
    except ValueError as error:
        raise Conflict(str(error)) from error
    return result


@router.delete("/novels/{novel_id}/analysis")
async def clear_analysis_data(novel_id: str):
    """Clear all analysis data for a novel, resetting it to a fresh state."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    # Check no running task
    latest = await analysis_task_store.get_latest_task(novel_id)
    if latest and latest["status"] in ("running", "paused"):
        raise Conflict("请先取消正在进行的分析任务")

    # Delete chapter_facts
    await chapter_fact_store.delete_chapter_facts(novel_id)

    # Reset chapter analysis_status
    from sqlalchemy import delete

    async with async_session() as session:
        await session.execute(
            update(AnalyzerChapter)
            .where(AnalyzerChapter.novel_id == novel_id)
            .values(analysis_status="pending", analyzed_at=None)
        )
        # Delete analysis tasks
        await session.execute(delete(AnalyzerAnalysisTask).where(AnalyzerAnalysisTask.novel_id == novel_id))
        # Delete world structure
        await session.execute(delete(AnalyzerWorldStructure).where(AnalyzerWorldStructure.novel_id == novel_id))
        # Delete layout caches
        await session.execute(delete(AnalyzerMapLayout).where(AnalyzerMapLayout.novel_id == novel_id))
        await session.execute(delete(AnalyzerLayerLayout).where(AnalyzerLayerLayout.novel_id == novel_id))
        await session.execute(
            delete(AnalyzerMapUserOverride).where(AnalyzerMapUserOverride.novel_id == novel_id)
        )
        await session.commit()

    return {"ok": True, "message": "分析数据已清除"}


@router.get("/novels/{novel_id}/analysis/cost-detail")
async def get_cost_detail(novel_id: str):
    """Return per-chapter cost breakdown with summary for a novel."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    all_facts = await chapter_fact_store.get_all_chapter_facts(novel_id)

    # Get latest task for time range and model info
    task = await analysis_task_store.get_latest_task(novel_id)

    chapters = []
    total_input = 0
    total_output = 0
    total_cost_usd = 0.0
    total_cost_cny = 0.0
    total_entities = 0
    model_used = ""
    truncated_count = 0
    segmented_count = 0
    total_segments = 0

    for ef in all_facts:
        fact = ef.get("fact") if isinstance(ef.get("fact"), dict) else {}
        entity_count = (
            len(fact.get("characters", []))
            + len(fact.get("locations", []))
            + len(fact.get("item_events", []))
            + len(fact.get("org_events", []))
        )
        inp = ef.get("input_tokens", 0)
        out = ef.get("output_tokens", 0)
        c_usd = ef.get("cost_usd", 0.0)
        c_cny = ef.get("cost_cny", 0.0)
        is_trunc = ef.get("is_truncated", False)
        seg_count = ef.get("segment_count", 1)

        total_input += inp
        total_output += out
        total_cost_usd += c_usd
        total_cost_cny += c_cny
        total_entities += entity_count
        if is_trunc:
            truncated_count += 1
        if seg_count > 1:
            segmented_count += 1
        total_segments += seg_count

        if not model_used and ef.get("llm_model"):
            model_used = ef["llm_model"]

        chapters.append({
            "chapter_id": ef["chapter_id"],
            "chapter_number": ef["chapter_number"],
            "input_tokens": inp,
            "output_tokens": out,
            "cost_usd": round(c_usd, 6),
            "cost_cny": round(c_cny, 4),
            "entity_count": entity_count,
            "extraction_ms": ef.get("extraction_ms", 0),
            "extracted_at": ef.get("extracted_at"),
            "llm_model": ef.get("llm_model", ""),
            "is_truncated": is_trunc,
            "segment_count": seg_count,
        })

    return {
        "novel_id": novel_id,
        "novel_title": novel["title"],
        "chapters": chapters,
        "summary": {
            "total_chapters": len(chapters),
            "total_input_tokens": total_input,
            "total_output_tokens": total_output,
            "total_cost_usd": round(total_cost_usd, 4),
            "total_cost_cny": round(total_cost_cny, 2),
            "total_entities": total_entities,
        },
        "quality": {
            "truncated_chapters": truncated_count,
            "segmented_chapters": segmented_count,
            "total_segments": total_segments,
        },
        "model": model_used,
        "started_at": task["created_at"] if task else None,
        "completed_at": task["updated_at"] if task else None,
    }


@router.get("/novels/{novel_id}/analysis/cost-detail/csv")
async def export_cost_csv(novel_id: str):
    """Export per-chapter cost breakdown as CSV."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    all_facts = await chapter_fact_store.get_all_chapter_facts(novel_id)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "章节", "输入Token", "输出Token",
        "费用(USD)", "费用(CNY)", "实体数", "耗时(ms)", "模型", "分析时间",
    ])

    total_inp = 0
    total_out = 0
    total_usd = 0.0
    total_cny = 0.0
    total_ent = 0

    for ef in all_facts:
        fact = ef.get("fact") if isinstance(ef.get("fact"), dict) else {}
        ent = (
            len(fact.get("characters", []))
            + len(fact.get("locations", []))
            + len(fact.get("item_events", []))
            + len(fact.get("org_events", []))
        )
        inp = ef.get("input_tokens", 0)
        out = ef.get("output_tokens", 0)
        c_usd = ef.get("cost_usd", 0.0)
        c_cny = ef.get("cost_cny", 0.0)

        total_inp += inp
        total_out += out
        total_usd += c_usd
        total_cny += c_cny
        total_ent += ent

        writer.writerow([
            ef["chapter_number"],
            inp,
            out,
            round(c_usd, 6),
            round(c_cny, 4),
            ent,
            ef.get("extraction_ms", 0),
            ef.get("llm_model", ""),
            ef.get("extracted_at", ""),
        ])

    # Summary row
    writer.writerow([
        "合计",
        total_inp,
        total_out,
        round(total_usd, 4),
        round(total_cny, 2),
        total_ent,
        "",
        "",
        "",
    ])

    buf.seek(0)
    filename = f"{novel['title']}_成本明细.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8-sig",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}"},
    )


@router.get("/settings/analysis-records")
async def get_analysis_records():
    """List all completed analysis tasks with summary cost info."""
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    AnalyzerAnalysisTask.id,
                    AnalyzerAnalysisTask.novel_id,
                    AnalyzerAnalysisTask.status,
                    AnalyzerAnalysisTask.chapter_start,
                    AnalyzerAnalysisTask.chapter_end,
                    AnalyzerAnalysisTask.created_at,
                    AnalyzerAnalysisTask.updated_at,
                    AnalyzerNovel.title.label("novel_title"),
                )
                .outerjoin(AnalyzerNovel, AnalyzerNovel.id == AnalyzerAnalysisTask.novel_id)
                .where(AnalyzerAnalysisTask.status.in_(("completed", "cancelled")))
                .order_by(AnalyzerAnalysisTask.created_at.desc())
                .limit(50)
            )
        ).all()

        records = []
        for row in rows:
            d = dict(row._mapping)
            # Get cost summary from analyzer_chapter_facts for this task's range
            cost_row = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(AnalyzerChapterFact.input_tokens), 0),
                        func.coalesce(func.sum(AnalyzerChapterFact.output_tokens), 0),
                        func.coalesce(func.sum(AnalyzerChapterFact.cost_usd), 0),
                        func.coalesce(func.sum(AnalyzerChapterFact.cost_cny), 0),
                        func.count(),
                    ).join(AnalyzerChapter,
                        (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                        & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id)
                    ).where(
                        AnalyzerChapterFact.novel_id == d["novel_id"],
                        AnalyzerChapter.chapter_num >= d["chapter_start"],
                        AnalyzerChapter.chapter_num <= d["chapter_end"],
                    )
                )
            ).one()

            records.append({
                "task_id": d["id"],
                "novel_id": d["novel_id"],
                "novel_title": d["novel_title"] or "",
                "status": d["status"],
                "chapter_range": [d["chapter_start"], d["chapter_end"]],
                "chapter_count": cost_row[4],
                "total_input_tokens": cost_row[0],
                "total_output_tokens": cost_row[1],
                "total_cost_usd": round(cost_row[2], 4),
                "total_cost_cny": round(cost_row[3], 2),
                "started_at": d["created_at"],
                "completed_at": d["updated_at"],
            })

        return {"records": records}
