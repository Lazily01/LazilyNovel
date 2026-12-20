"""Source-bound legacy-memory upgrade and recovery through existing analysis jobs."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
from sqlalchemy import select


def _chapter_sources(story_id: int) -> list[dict]:
    from app.core.database import SessionLocal
    from shared.models.chapter import Chapter
    from src.db.main_app_bridge import html_to_plain
    with SessionLocal() as db:
        rows = db.execute(select(Chapter.id, Chapter.chapter_number, Chapter.title, Chapter.novel_content)
            .where(Chapter.story_id == story_id).order_by(Chapter.chapter_number)).all()
        return [{"chapter_id": row.id, "chapter_number": row.chapter_number, "title": row.title,
                 "content": html_to_plain(row.novel_content),
                 "source_digest": hashlib.sha256(html_to_plain(row.novel_content).encode()).hexdigest()} for row in rows]


def classify_memory(data, digest: str, *, projected: bool = False) -> str:
    from src.models.chapter_fact import ChapterFact
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, review_complete, is_reviewed_projection
    if not isinstance(data, dict):
        return "missing"
    if data.get("memory_contract_version", 0) < MEMORY_CONTRACT_VERSION:
        return "legacy"
    if data.get("source_digest") != digest:
        return "source_changed"
    try:
        fact = ChapterFact.model_validate(data)
        # 分层抽取的非关键章只跑主抽取：它们是可用的「轻量记忆」，
        # 不该显示成「复核待完成」，也不是待升级的旧数据。
        if getattr(fact, "review_mode", "full") == "light":
            return "light"
        # Only source-validated read projections may use the subset marker;
        # upgrade plans and writes continue checking the original claim set.
        return "current" if (is_reviewed_projection(fact) if projected else review_complete(fact)) else "review_pending"
    except ValueError:
        return "unreadable"


async def upgrade_plan(story_id: int) -> dict:
    from app.services import memory_facts
    from src.db import chapter_fact_store
    from src.db.database import async_session
    from shared.models.analyzer import AnalyzerChapter
    sources = await asyncio.to_thread(_chapter_sources, story_id)
    rows = await chapter_fact_store.get_all_chapter_facts(str(story_id))
    by_number = {row["chapter_number"]: row for row in rows}
    async with async_session() as session:
        metadata = (await session.execute(select(AnalyzerChapter.chapter_num, AnalyzerChapter.is_excluded,
            AnalyzerChapter.analysis_status, AnalyzerChapter.error_type).where(
            AnalyzerChapter.novel_id == str(story_id)))).all()
    excluded = {row.chapter_num for row in metadata if row.is_excluded}
    retry_review = {row.chapter_num for row in metadata
                    if row.analysis_status == "failed" and row.error_type == "semantic_review"}
    entries = []
    for source in sources:
        number = source["chapter_number"]
        if not source["content"].strip() or number <= 0 or number in excluded:
            continue
        stored = by_number.get(number)
        status = classify_memory(stored.get("fact") if stored else None, source["source_digest"])
        if status == "current" and number in retry_review:
            # A valid old result can remain active while its newer paid
            # candidate waits for review. Keep that retry reachable in the UI.
            status = "review_pending"
        # light 是分层抽取的正常结果，不是「待升级」：不把它算进升级数量，
        # 否则一本书跑完会提示「有 N 章需要升级」，诱导作者把轻量章全部重抽。
        entries.append({k: v for k, v in source.items() if k != "content"} | {
            "status": status,
            "needs_upgrade": status not in ("current", "light"),
        })
    return {"chapters": entries,
            "upgrade_count": sum(row["needs_upgrade"] for row in entries),
            "light_count": sum(row["status"] == "light" for row in entries),
            "active_task": await memory_facts.get_active_extraction(story_id),
            "preserves_old_results": True, "preserves_author_corrections": True}


async def start_upgrade(story_id: int, chapter_ids: list[int] | None = None) -> dict:
    from src.db import novel_store, chapter_store
    from src.services.analysis_service import get_analysis_service
    plan = await upgrade_plan(story_id)
    owned = {row["chapter_id"] for row in plan["chapters"]}
    if chapter_ids is not None and (not chapter_ids or any(type(cid) is not int or cid not in owned for cid in chapter_ids)):
        raise ValueError("升级章节不属于当前作品，或章节为空/已排除")
    selected = [row["chapter_number"] for row in plan["chapters"] if row["needs_upgrade"]
                and (chapter_ids is None or row["chapter_id"] in chapter_ids)]
    if not selected:
        return {"started": False, "message": "所选章节已是新版记忆", "total": 0}
    if not await novel_store.ensure_novel_row(str(story_id)):
        raise ValueError("作品尚未注册到分析引擎")
    await chapter_store.list_chapters(str(story_id))
    service = get_analysis_service()
    task_id = await service.start(str(story_id), min(selected), max(selected), force=True, target_chapters=selected)
    return {"started": True, "task_id": task_id, "total": len(selected), "chapters": selected}


async def restore_revision(story_id: int, revision_id: int) -> dict:
    from src.db import fact_revision_store, chapter_fact_store, analysis_task_store
    from src.models.chapter_fact import ChapterFact
    from src.extraction.diagnostics import new_trace, recording, record
    from app.services.memory_facts import _invalidate_story_memory_cache
    revision = await fact_revision_store.get_revision(str(story_id), revision_id)
    if revision is None:
        raise ValueError("历史版本不存在或不属于当前作品")
    if revision["kind"] != "backup":
        raise ValueError("未通过复核的候选仅供重试，不能恢复成可信记忆")
    source = next((row for row in await asyncio.to_thread(_chapter_sources, story_id)
                   if row["chapter_number"] == revision["chapter_num"]), None)
    if source is None or source["source_digest"] != revision["source_digest"]:
        raise ValueError("正文已改变，旧结果仅供查看；请重新提取当前版本")
    snapshot = revision["snapshot_json"]
    if snapshot.get("is_truncated"):
        raise ValueError("旧结果提取不完整，仅供查看")
    fact = ChapterFact.model_validate(snapshot["fact_json"])
    from src.extraction.semantic_review import review_complete
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
    if fact.memory_contract_version >= MEMORY_CONTRACT_VERSION and not review_complete(fact):
        raise ValueError("该旧结果的语义复核未完成，仅供查看或复核重试")
    fact.chapter_id = revision["chapter_num"]
    fact.novel_id = str(story_id)
    trace = deepcopy(snapshot.get("extraction_trace")) or new_trace(str(story_id), fact.chapter_id, source["content"], snapshot.get("llm_model") or "legacy")
    with recording(trace):
        record("recovery.restored", revision_id=revision_id, original_extracted_at=snapshot.get("extracted_at"), provider_calls=0)
    saved = await chapter_fact_store.insert_chapter_fact(str(story_id), revision["chapter_id"], fact,
        snapshot.get("llm_model") or "legacy", 0, input_tokens=snapshot.get("input_tokens") or 0,
        output_tokens=snapshot.get("output_tokens") or 0, cost_usd=snapshot.get("cost_usd") or 0,
        cost_cny=snapshot.get("cost_cny") or 0, segment_count=snapshot.get("segment_count") or 1,
        expected_content=source["content"], extraction_trace=trace, restoring=True,
        restore_scenes=snapshot.get("scenes_json"))
    if not saved:
        raise ValueError("正文在恢复期间改变，未覆盖当前记忆")
    await analysis_task_store.update_chapter_analysis_status(str(story_id), fact.chapter_id, "completed")
    _invalidate_story_memory_cache(story_id)
    return {"restored": True, "revision_id": revision_id, "legacy": fact.memory_contract_version < MEMORY_CONTRACT_VERSION, "provider_calls": 0}
