"""Chapter-by-chapter analysis pipeline (main loop)."""

from __future__ import annotations

import re  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging
import os
import time
import hashlib
from copy import deepcopy

from src.db import analysis_task_store, chapter_fact_store
from src.db import novel_store, world_structure_store
from src.db.database import async_session
from src.extraction.chapter_fact_extractor import ExtractionError
from src.extraction.fact_validator import FactValidator
from src.extraction.diagnostics import recording, record
from src.extraction.name_resolver import NameResolver
from src.infra.llm_client import enter_analysis_scope, exit_analysis_scope
from src.services import embedding_service
from src.services.entity_aggregator.chapter_facts import _load_chapter_facts
from src.services.foreshadowing_service import source_digest
from src.services.cost_service import (
    add_monthly_usage,
    get_monthly_budget,
    get_monthly_usage,
    get_pricing,
)

from .connection import manager
from .support import (
    _chapter_content_matches,
    _classify_error,
    _current_model_name,
    _is_cloud_endpoint,
    _is_front_back_matter,
)

logger = logging.getLogger(__name__)

# 单章抽取的阶段上限：上游偶发挂住时不能把任务永久卡在 running。
# 正常 2k 字章节的 LLM 抽取约 30-90s；留 10 分钟给长章/重试。
_CONTEXT_BUILD_TIMEOUT_S = 120
_CHAPTER_EXTRACT_TIMEOUT_S = 600
_SUPPORT_REVIEW_TIMEOUT_S = 1800
_EMBED_TIMEOUT_S = 120

# 分层抽取：grounding（7 段原文复核 + source_support）实测占单章 75%~98% 的耗时
# （实测《许三观卖血记》第 5 章单章 65 次串行调用 / 470s）。
# 默认关闭主链阻塞式深审（0=关闭，仅保留主抽取 + 确定性校验 + 伏笔复核），
# 需要逐章深度复核时可通过环境变量 EXTRACTION_GROUNDING_EVERY=5 显式开启。
_GROUNDING_EVERY = max(0, int(os.getenv("EXTRACTION_GROUNDING_EVERY", "0") or 0))


def _should_deep_review(
    chapter_num: int, chapter_start: int, chapter_end: int, force: bool,
    explicit: bool | None = None,
) -> bool:
    """这一章要不要跑完整 grounding 复核。

    ``explicit`` 由调用方显式指定（写后逐章补抽传 False）；默认 ``_GROUNDING_EVERY=0``
    时批量抽取消耗巨量时间的 65 次串行复核默认关闭，仍保留主抽取与独立伏笔核验。
    """
    if explicit is not None:
        return explicit
    if force:
        return True
    if _GROUNDING_EVERY <= 0:
        return False
    if chapter_num in (chapter_start, chapter_end):
        return True
    return chapter_num % _GROUNDING_EVERY == 0


class _StaleChapterContent(Exception):
    """The chapter changed while its facts were being extracted."""


def _is_blank_analysis_text(content: str | None) -> bool:
    text = re.sub(r"<[^>]+>", "", content or "").strip()
    return text in ("", "（空）", "-", "无") or len(text) <= 1


class PipelineMixin:

    @staticmethod
    async def _run_stage(stage: str, coro, timeout: float, *, novel_id: str, chapter_num: int):
        """运行一个可能挂住的阶段；超时转成可重试的抽取错误，而不是永久 running。"""
        logger.info("分析阶段 %s 开始 novel=%s ch=%s", stage, novel_id, chapter_num)
        try:
            result = await asyncio.wait_for(coro, timeout=timeout)
        except asyncio.TimeoutError as exc:
            error = ExtractionError(
                f"{stage}超时（{int(timeout)}s），本章未完成抽取"
            )
            error.error_type = "stage_timeout"
            raise error from exc
        logger.info("分析阶段 %s 完成 novel=%s ch=%s", stage, novel_id, chapter_num)
        return result

    @staticmethod
    async def _ensure_fact_vectors(
        novel_id: str, chapter_num: int, fact, *, chapter_text: str | None = None,
    ) -> dict | None:
        """Ensure derived indexes without turning a saved text fact into failure."""
        try:
            data = fact.model_dump()
            if await embedding_service.vectors_cover_fact(novel_id, chapter_num, fact.source_digest, data):
                return None
            if chapter_text is None:
                await embedding_service.rebuild_vectors_from_facts(
                    novel_id, chapter_start=chapter_num, chapter_end=chapter_num,
                )
            else:
                await embedding_service.index_chapter(
                    novel_id, chapter_num, chapter_text, embedding_service.build_fact_summary(data),
                )
                await embedding_service.index_entities_from_fact(novel_id, chapter_num, data)
            if not await embedding_service.vectors_cover_fact(novel_id, chapter_num, fact.source_digest, data):
                raise RuntimeError("当前模型空间的同源向量索引尚未可用")
        except Exception as error:
            warning = {"chapter": chapter_num, "stage": "embedding",
                "error_type": ("embedding_dimension" if isinstance(error, embedding_service.EmbeddingDimensionError)
                               else "embedding_error"), "error": str(error)[:500]}
            logger.warning("Text facts saved; embedding unavailable for chapter %d [%s]: %s",
                chapter_num, warning["error_type"], error)
            return warning
        return None

    async def _ensure_fact_vectors_bounded(
        self, novel_id: str, chapter_num: int, fact, *, chapter_text: str | None = None,
    ) -> dict | None:
        """向量索引是派生数据：超时必须降级，不能把已保存的事实拖成永久 running。"""
        logger.info("分析阶段 vector 开始 novel=%s ch=%s", novel_id, chapter_num)
        try:
            warning = await asyncio.wait_for(
                self._ensure_fact_vectors(
                    novel_id, chapter_num, fact, chapter_text=chapter_text,
                ),
                timeout=_EMBED_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            logger.warning("Vector indexing timed out novel=%s ch=%s", novel_id, chapter_num)
            return {
                "chapter": chapter_num, "stage": "embedding",
                "error_type": "embedding_timeout",
                "error": f"向量索引超时（{_EMBED_TIMEOUT_S}s），事实已保存",
            }
        logger.info("分析阶段 vector 完成 novel=%s ch=%s", novel_id, chapter_num)
        return warning

    async def _prefetch_extract(
        self,
        novel_id: str,
        chapter_num: int,
        chapter_text: str,
        genre: str | None,
        ws,
        *, chapter_meta: dict | None = None,
    ):
        """Build context and extract one chapter after its predecessor commits."""
        # 2026-09-19 归档后：ws 直接来自 world_structure_store（原来由 WorldStructureAgent 持有）。
        # 数据与注入行为不变（context_summary_builder 对 None/{} 同样按 `if not ...` 处理）。
        import inspect

        _loc_parents = ws.location_parents if ws else None
        _loc_tiers = dict(ws.location_tiers) if ws and ws.location_tiers else None
        logger.info("分析阶段 context 开始 novel=%s ch=%s", novel_id, chapter_num)
        try:
            build_fn = self.context_builder.build
            build_kwargs: dict = {
                "location_parents": _loc_parents,
                "location_tiers": _loc_tiers,
            }
            try:
                sig = inspect.signature(build_fn)
                if "chapter_text" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    build_kwargs["chapter_text"] = chapter_text
            except (TypeError, ValueError):
                pass
            context = await asyncio.wait_for(
                build_fn(novel_id, chapter_num, **build_kwargs),
                timeout=_CONTEXT_BUILD_TIMEOUT_S,
            )
        except asyncio.TimeoutError as exc:
            error = ExtractionError(
                f"上下文构建超时（{_CONTEXT_BUILD_TIMEOUT_S}s），本章未抽取"
            )
            error.error_type = "stage_timeout"
            raise error from exc
        logger.info("分析阶段 context 完成 novel=%s ch=%s len=%s", novel_id, chapter_num, len(context or ""))
        context_digest = hashlib.sha256((context or "").encode()).hexdigest()
        current = chapter_meta
        upgrading = False
        if current and current.get("analysis_status") == "pending" and not current.get("error_type"):
            from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
            active = await chapter_fact_store.get_chapter_fact(novel_id, current["id"])
            active_data = active.get("fact") if active else None
            upgrading = (isinstance(active_data, dict)
                and type(active_data.get("memory_contract_version", 0)) is int
                and active_data.get("memory_contract_version", 0) < MEMORY_CONTRACT_VERSION
                and active_data.get("source_digest") == source_digest(chapter_text))
        if current and (upgrading or current.get("analysis_status") == "failed"
                or current.get("analysis_status") == "pending" and current.get("error_type") == "semantic_review"):
            from src.db import fact_revision_store
            from src.models.chapter_fact import ChapterFact
            from src.infra.llm_client import LlmUsage
            from src.extraction.chapter_fact_extractor.types import ExtractionMeta
            candidate = await fact_revision_store.get_candidate(novel_id, current["id"], source_digest(chapter_text))
            if upgrading and not candidate:
                previous = await chapter_fact_store.get_extraction_trace(novel_id, chapter_num)
                if previous and previous["source_digest"] == source_digest(chapter_text):
                    trace = previous["trace"]
                    candidate = {"fact_json": active_data, "extraction_trace": trace,
                        "context_digest": trace.get("context_digest"), "segment_count": 1}
            if candidate and candidate.get("context_digest") == context_digest:
                data = candidate["fact_json"]
                trace = candidate.get("extraction_trace")
                from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
                if (4 <= data.get("memory_contract_version", 0) < MEMORY_CONTRACT_VERSION
                        and isinstance(trace, dict)
                        and trace.get("source_sha256") == source_digest(chapter_text)
                        and trace.get("context_digest") == context_digest):
                    # A previous review may have folded identities. Recover its
                    # paid pre-review proposal, not that destructive projection.
                    for stage in trace.get("stages", []):
                        proposal = stage.get("data") if stage.get("stage") == "source_grounding.input" else None
                        if isinstance(proposal, dict):
                            data = deepcopy(proposal)
                            data["source_digest"] = source_digest(chapter_text)
                            break
                    else:
                        data = None
                elif 4 <= data.get("memory_contract_version", 0) < MEMORY_CONTRACT_VERSION:
                    data = None
                if data is None:
                    record("candidate.upgrade_reuse_unavailable", reason="missing_paid_pre_review_source_snapshot")
                else:
                    restored = ChapterFact.model_validate(data)
                    if restored.source_digest == source_digest(chapter_text):
                        meta = ExtractionMeta(trace=deepcopy(candidate.get("extraction_trace")),
                            segment_count=candidate.get("segment_count", 1), context_digest=context_digest)
                        with recording(meta.trace):
                            record("candidate.reused", previous_paid_primary=True)
                        return chapter_text, restored, LlmUsage(), meta
        logger.info("分析阶段 llm 开始 novel=%s ch=%s", novel_id, chapter_num)
        try:
            fact, usage, meta = await asyncio.wait_for(
                self.extractor.extract(
                    novel_id=novel_id,
                    chapter_id=chapter_num,
                    chapter_text=chapter_text,
                    context_summary=context,
                    genre_hint=genre,
                ),
                timeout=_CHAPTER_EXTRACT_TIMEOUT_S,
            )
        except asyncio.TimeoutError as exc:
            error = ExtractionError(
                f"事实抽取超时（{_CHAPTER_EXTRACT_TIMEOUT_S}s），本章未落库"
            )
            error.error_type = "stage_timeout"
            raise error from exc
        logger.info("分析阶段 llm 完成 novel=%s ch=%s", novel_id, chapter_num)
        if hasattr(meta, "context_digest"):
            meta.context_digest = context_digest
        if getattr(meta, "trace", None) is not None:
            meta.trace["context_digest"] = context_digest
        return chapter_text, fact, usage, meta

    async def _run_loop(
        self,
        task_id: str,
        novel_id: str,
        chapter_start: int,
        chapter_end: int,
        force: bool = False,
        task_chapter_start: int | None = None,
        target_chapters: list[int] | None = None,
        deep_review_mode: bool | None = None,
    ) -> None:
        """Main analysis loop. Runs as a background asyncio task."""
        self._active_loops.add(task_id)
        try:
            await self._run_loop_inner(
                task_id, novel_id, chapter_start, chapter_end, force,
                task_chapter_start=task_chapter_start,
                target_chapters=target_chapters,
                deep_review_mode=deep_review_mode,
            )
        except Exception as e:
            # 兜底：循环体之外的异常（DB 错误、后处理 KeyError 等）不应让任务卡死为 running
            logger.error("Analysis loop crashed for task %s: %s", task_id, e, exc_info=True)
            try:
                if not await analysis_task_store.finalize_task_if_running(task_id, "completed_with_errors"):
                    return
                # 崩溃详情落库：只有状态没有详情，排查只能靠翻日志
                _err_type, _err_msg = _classify_error(e)
                await analysis_task_store.append_timing_errors(task_id, [{
                    "stage": "loop_crash",
                    "error_type": _err_type,
                    "error": _err_msg[:500],
                    "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }])
                await manager.broadcast(novel_id, {"type": "task_status", "status": "completed_with_errors"})
            except Exception:
                logger.exception("Failed to mark crashed task %s as completed_with_errors", task_id)
        finally:
            self._active_loops.discard(task_id)
            self._task_signals.pop(task_id, None)
            self._live_timing.pop(novel_id, None)
            if target_chapters is not None:
                progress = getattr(self, "_retry_progress", {}).get(novel_id, {})
                if progress.get("task_id") == task_id:
                    self._retry_progress.pop(novel_id, None)
                try:
                    task = await analysis_task_store.get_task(task_id)
                    if task and task["status"] in ("completed", "completed_with_errors"):
                        valid = {fact.chapter_id: fact.source_digest for fact in await _load_chapter_facts(
                            novel_id, chapter_end=chapter_end,
                        ) if fact.source_digest}
                        succeeded, failed, incomplete, skipped = 0, 0, 0, 0
                        for number in sorted(set(target_chapters)):
                            chapter = await analysis_task_store.get_chapter_content(novel_id, number)
                            if (not chapter or chapter.get("is_excluded")
                                    or _is_front_back_matter(chapter.get("title"))
                                    or _is_blank_analysis_text(chapter.get("content"))):
                                skipped += 1
                            elif (chapter.get("analysis_status") in ("completed", "done")
                                    and valid.get(number) == source_digest(chapter["content"])):
                                succeeded += 1
                            elif chapter.get("analysis_status") == "failed":
                                failed += 1
                            else:
                                incomplete += 1
                        await manager.broadcast(novel_id, {
                            "type": "retry_done", "task_id": task_id,
                            "total": len(set(target_chapters)), "succeeded": succeeded,
                            "failed": failed, "incomplete": incomplete, "skipped": skipped,
                        })
                except Exception:
                    logger.warning("Failed to finalize retry progress for task %s", task_id, exc_info=True)

    async def _run_loop_inner(
        self,
        task_id: str,
        novel_id: str,
        chapter_start: int,
        chapter_end: int,
        force: bool = False,
        task_chapter_start: int | None = None,
        target_chapters: list[int] | None = None,
        deep_review_mode: bool | None = None,
    ) -> None:
        """Inner analysis loop body."""
        if target_chapters is not None and (
            not isinstance(target_chapters, list)
            or any(type(number) is not int or number <= 0 or not chapter_start <= number <= chapter_end
                   for number in target_chapters)
        ):
            raise ValueError("Invalid retry chapter selection")
        chapter_numbers = (list(range(chapter_start, chapter_end + 1))
                           if target_chapters is None else sorted(set(target_chapters)))
        selected_chapters = set(chapter_numbers)
        total = len(chapter_numbers)
        stats = {"entities": 0, "relations": 0, "events": 0}
        existing_counts: dict[int, tuple[int, int, int]] = {}
        existing_facts_by_chapter = {}

        # Timing tracking
        _chapter_times: list[int] = []
        _analysis_start_ms = int(time.time() * 1000)
        # Track chapters that failed during this run (for auto-retry)
        _failed_in_run: list[dict] = []
        # Error details for timing_summary (completed_with_errors 必须可查因)
        _run_errors: list[dict] = []
        _run_warnings: list[dict] = []
        # Quality tracking
        _quality_stats = {"truncated_count": 0, "segmented_count": 0, "total_segments": 0}
        # 预算闸门触发后不再自动重试：重试同样烧钱，且剩余章节已无法推进。
        _budget_exhausted = False

        # Cost tracking (cloud mode only: 激活端点非本地 Ollama)
        is_cloud = _is_cloud_endpoint()
        cost_stats: dict = {
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_cost_usd": 0.0,
            "total_cost_cny": 0.0,
            "estimated_remaining_usd": 0.0,
            "estimated_remaining_cny": 0.0,
            "is_cloud": is_cloud,
            "monthly_used_cny": 0.0,
            "monthly_budget_cny": 0.0,
        }
        if is_cloud:
            _input_price, _output_price = get_pricing(_current_model_name())
            # Load initial monthly usage and budget
            _monthly_usage = await get_monthly_usage()
            _monthly_budget = await get_monthly_budget()
            cost_stats["monthly_used_cny"] = _monthly_usage.get("cny", 0.0)
            cost_stats["monthly_budget_cny"] = _monthly_budget
        else:
            _input_price, _output_price = 0.0, 0.0
        _chapters_done_with_cost = 0

        async def record_analysis_usage(usage, remaining: int, *, count_chapter: bool = True) -> tuple[float, float]:
            nonlocal _chapters_done_with_cost
            if not is_cloud:
                return 0.0, 0.0
            spent_usd = (
                (usage.prompt_tokens / 1_000_000) * _input_price
                + (usage.completion_tokens / 1_000_000) * _output_price
            )
            spent_cny = spent_usd * 7.2
            cost_stats["total_input_tokens"] += usage.prompt_tokens
            cost_stats["total_output_tokens"] += usage.completion_tokens
            cost_stats["total_cost_usd"] = round(cost_stats["total_cost_usd"] + spent_usd, 4)
            cost_stats["total_cost_cny"] = round(cost_stats["total_cost_usd"] * 7.2, 2)
            if count_chapter:
                _chapters_done_with_cost += 1
            if remaining > 0:
                average = cost_stats["total_cost_usd"] / _chapters_done_with_cost
                cost_stats["estimated_remaining_usd"] = round(average * remaining, 4)
                cost_stats["estimated_remaining_cny"] = round(average * remaining * 7.2, 2)
            else:
                cost_stats["estimated_remaining_usd"] = 0.0
                cost_stats["estimated_remaining_cny"] = 0.0
            # This updates the analyzer's estimate in app_settings. The provider
            # separately writes its per-request UsageLog; no second charge is made.
            monthly = await add_monthly_usage(
                spent_usd, spent_cny, usage.prompt_tokens, usage.completion_tokens,
            )
            cost_stats["monthly_used_cny"] = monthly.get("cny", 0.0)
            cost_stats["monthly_budget_cny"] = await get_monthly_budget()
            return round(spent_usd, 6), round(spent_cny, 4)

        # Pre-compute stats from existing chapter facts so resumed analysis
        # shows cumulative counts (not zeros) for already-completed chapters.
        if not force:
            existing_facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end)
            for fact in existing_facts:
                existing_facts_by_chapter[fact.chapter_id] = fact
                if fact.chapter_id in selected_chapters:
                    counts = (len(fact.characters) + len(fact.locations),
                              len(fact.relationships), len(fact.events))
                    existing_counts[fact.chapter_id] = counts
                    for key, count in zip(("entities", "relations", "events"), counts):
                        stats[key] += count

        # ws 由 store 直读（2026-09-19 归档后不再有 WorldStructureAgent）：
        # 只有「层级重建链」需要 agent，而它的产出仍留在库里，这里读同一份数据。
        ws = await world_structure_store.load(novel_id)

        from src.extraction.genre import normalize_genre_hint

        _raw_genre = ws.novel_genre_hint if ws and ws.novel_genre_hint else None
        if not _raw_genre:
            try:
                _novel_meta = await novel_store.get_novel(novel_id)
                _raw_genre = _novel_meta.get("genre") if isinstance(_novel_meta, dict) else None
            except Exception:
                _raw_genre = None
        _genre = normalize_genre_hint(_raw_genre) or None

        # Create a per-analysis validator to avoid shared state between concurrent novels
        validator = FactValidator(genre=_genre)

        # Broadcast initial state immediately so frontend shows total count
        await manager.broadcast(novel_id, {
            "type": "progress",
            "chapter": chapter_start,
            "total": total,
            "done": 0,
            "stats": stats,
        })

        # Chapter identity only learns from committed predecessors. A whole-book
        # prescan can contain a later reveal, and dropping a numeric prefix is
        # a spelling guess, not alias evidence.
        name_resolver = NameResolver()
        for preceding_fact in await _load_chapter_facts(novel_id, chapter_end=chapter_start - 1):
            name_resolver.accumulate_from_chapter(preceding_fact)

        # Each chapter must see its predecessor's committed facts/foreshadowing.
        # Different books may run concurrently; causally dependent chapters may not.
        _CONCURRENT_WINDOW = 1
        _prefetch: dict[int, asyncio.Task | None] = {}

        def cancel_prefetch(chapter_num: int) -> None:
            task = _prefetch.pop(chapter_num, None)
            if task is not None and not task.done():
                task.cancel()

        for done_count, chapter_num in enumerate(chapter_numbers, 1):
            # Check for pause/cancel signal
            signal = self._task_signals.get(task_id, "running")
            # 跨进程取消/暂停：控制端点可能由另一个 worker 处理，进程内信号
            # 看不到；每章开跑前以库里的状态为准（单章一次查询，代价可忽略）。
            if signal == "running":
                try:
                    db_task = await analysis_task_store.get_task(task_id)
                    if db_task and db_task["status"] in ("paused", "cancelled"):
                        signal = db_task["status"]
                        self._task_signals[task_id] = signal
                except Exception:  # noqa: BLE001 读不到状态不应中断分析
                    logger.debug("Task %s status recheck failed", task_id, exc_info=True)
            if signal in ("paused", "cancelled"):
                for _t in _prefetch.values():
                    if _t is not None:
                        _t.cancel()
                if signal == "cancelled":
                    # DB status and broadcast already handled by cancel()
                    logger.info("Task %s loop stopping (cancelled) at chapter %d", task_id, chapter_num)
                    self._task_signals.pop(task_id, None)
                    self._live_timing.pop(novel_id, None)
                else:
                    # DB status and broadcast already handled by pause()
                    logger.info("Task %s loop stopping (paused) at chapter %d", task_id, chapter_num)
                return

            # 预算闸门：月预算不是装饰数字，用尽后必须在章节边界停下，
            # 否则一本 300 章的书会把额度一路烧穿。
            if (is_cloud and cost_stats["monthly_budget_cny"] > 0
                    and cost_stats["monthly_used_cny"] >= cost_stats["monthly_budget_cny"]):
                _run_errors.append({
                    "chapter": chapter_num, "stage": "budget",
                    "error_type": "budget_exhausted",
                    "error": (
                        f"本月分析预算已用尽（已用 ¥{cost_stats['monthly_used_cny']:.2f}"
                        f" / 预算 ¥{cost_stats['monthly_budget_cny']:.2f}），"
                        f"已停在第 {chapter_num} 章前"
                    ),
                })
                logger.warning("Task %s stopped at chapter %d: monthly budget exhausted", task_id, chapter_num)
                _budget_exhausted = True
                break

            try:
                await analysis_task_store.update_task_stage(task_id, "提取中", chapter_num)
            except Exception:  # noqa: BLE001 阶段展示失败不影响主链
                logger.debug("Stage persistence failed for task %s", task_id, exc_info=True)

            if target_chapters is not None:
                self._retry_progress[novel_id] = {"task_id": task_id, "total": total,
                    "done": done_count - 1, "current_chapter": chapter_num}
                await manager.broadcast(novel_id, {"type": "retry_progress", "task_id": task_id,
                    "chapter": chapter_num, "done": done_count - 1, "total": total})
                # Sparse retries skip completed gaps. Their canonical aliases
                # must still be available, and may only come from predecessors.
                name_resolver = NameResolver()
                for preceding_fact in await _load_chapter_facts(novel_id, chapter_end=chapter_num - 1):
                    name_resolver.accumulate_from_chapter(preceding_fact)

            # 抽取埋点：本章的 prefetch 与主抽取都记到 (story, chapter)，
            # 并统计调用次数。prefetch 用 create_task 创建，contextvars 会随任务
            # 复制，所以必须在建任务之前进入作用域。
            _usage_state = enter_analysis_scope(novel_id, chapter_num)
            deep_review = _should_deep_review(
                chapter_num, chapter_start, chapter_end, force, explicit=deep_review_mode,
            )
            _metric_mode = "deep" if deep_review else "light"
            _metric_status = "completed"
            _metric_prompt = 0
            _metric_completion = 0

            # Start only this chapter: the next context must see this one's
            # committed facts and any verified foreshadowing resolution.
            for _n in range(chapter_num, min(chapter_num + _CONCURRENT_WINDOW, chapter_end + 1)):
                if _n in _prefetch:
                    continue
                try:
                    _nch = await analysis_task_store.get_chapter_content(novel_id, _n)
                except Exception:
                    _nch = None
                _extractable = (
                    _nch
                    and not _is_blank_analysis_text(_nch.get("content"))
                    and not _nch.get("is_excluded")
                    and not _is_front_back_matter(_nch.get("title", ""))
                    and (force or _nch.get("analysis_status") != "completed"
                         or _n not in existing_facts_by_chapter)
                )
                if _extractable:
                    _prefetch[_n] = asyncio.create_task(
                        self._prefetch_extract(
                            novel_id, _n, _nch["content"], _genre, ws,
                            chapter_meta=_nch,
                        )
                    )
                else:
                    _prefetch[_n] = None  # excluded/missing → handled by main loop

            # Get chapter content
            chapter = await analysis_task_store.get_chapter_content(novel_id, chapter_num)
            # 空章不抽取（2026-09-22）：正文为空/占位时，抽取 LLM 会把**提示词里的
            # few-shot 示例**当成章节内容「抽」出来（实测书 108 空的首章抽出
            # 「韩立…七玄门」，污染事实库、写下一章时把示例人名写进正文）。
            # 空章没有事实可抽，直接标记 completed 跳过，不进 LLM。
            _raw = (chapter or {}).get("content") if chapter else None
            if chapter and _is_blank_analysis_text(_raw):
                cancel_prefetch(chapter_num)
                logger.info("空章跳过抽取 novel=%s ch=%s", novel_id, chapter_num)
                stats["skipped"] = stats.get("skipped", 0) + 1
                try:
                    await analysis_task_store.update_chapter_analysis_status(
                        novel_id, chapter_num, "completed",
                    )
                except Exception:  # noqa: BLE001
                    pass
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
                exit_analysis_scope(_usage_state)
                continue
            if not chapter:
                cancel_prefetch(chapter_num)
                logger.warning("Chapter %d not found for novel %s, skipping", chapter_num, novel_id)
                # Still broadcast progress so frontend updates
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
                exit_analysis_scope(_usage_state)
                continue

            # Skip excluded chapters (user decision — always skip, even with force)
            if chapter.get("is_excluded") or _is_front_back_matter(chapter.get("title", "")):
                cancel_prefetch(chapter_num)
                _reason = "用户排除" if chapter.get("is_excluded") else "序言/后记"
                logger.info(
                    "Skipping chapter %d (%s): %s", chapter_num, _reason,
                    chapter.get("title"),
                )
                if not chapter.get("is_excluded") and chapter.get("analysis_status") != "skipped":
                    try:
                        await analysis_task_store.update_chapter_analysis_status(
                            novel_id, chapter_num, "skipped",
                        )
                    except Exception:  # noqa: BLE001
                        pass
                await analysis_task_store.update_task_progress(task_id, chapter_num)
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
                exit_analysis_scope(_usage_state)
                continue

            # Skip already-completed chapters unless force=True
            if (not force and chapter["analysis_status"] == "completed"
                    and chapter_num in existing_facts_by_chapter):
                cancel_prefetch(chapter_num)
                existing_fact = existing_facts_by_chapter[chapter_num]
                name_resolver.accumulate_from_chapter(existing_fact)
                if existing_fact.source_digest:
                    warning = await self._ensure_fact_vectors_bounded(novel_id, chapter_num, existing_fact)
                    if warning:
                        _run_warnings.append(warning)
                    current = await _chapter_content_matches(novel_id, chapter_num, chapter["content"])
                    await analysis_task_store.update_chapter_analysis_status(
                        novel_id, chapter_num, "completed" if current else "pending",
                        **({"error_msg": warning["error"], "error_type": warning["error_type"]}
                           if warning and current else {}),
                    )
                logger.debug("Skipping already-completed chapter %d", chapter_num)
                await analysis_task_store.update_task_progress(task_id, chapter_num)
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
                exit_analysis_scope(_usage_state)
                continue

            # Broadcast "processing" before LLM call so UI shows current chapter
            await manager.broadcast(novel_id, {
                "type": "processing",
                "chapter": chapter_num,
                "total": total,
                **({"timing": self._live_timing[novel_id]} if novel_id in self._live_timing else {}),
            })

            chapter_pk = chapter["id"]
            start_ms = int(time.time() * 1000)
            primary_usage_recorded = False
            support_usage_recorded = False

            try:
                # Build context summary (inject location hierarchy if available)
                # Skip when the prefetch window already built it for this chapter.
                _prefetched = chapter_num in _prefetch and _prefetch[chapter_num] is not None
                if not _prefetched:
                    await self._broadcast_stage(novel_id, chapter_num, "构建上下文")

                # Extract facts for this chapter's captured source version.
                await self._broadcast_stage(novel_id, chapter_num, "AI 提取中")
                if _prefetched:
                    extracted_content, fact, chapter_usage, extraction_meta = await _prefetch.pop(chapter_num)
                else:
                    extracted_content, fact, chapter_usage, extraction_meta = await self._prefetch_extract(
                        novel_id, chapter_num, chapter["content"], _genre, ws,
                        chapter_meta=chapter,
                    )
                # Track quality stats
                if extraction_meta.is_truncated:
                    _quality_stats["truncated_count"] += 1
                if extraction_meta.segment_count > 1:
                    _quality_stats["segmented_count"] += 1
                _quality_stats["total_segments"] += extraction_meta.segment_count

                _ch_cost_usd, _ch_cost_cny = await record_analysis_usage(
                    chapter_usage, total - done_count,
                )
                primary_usage_recorded = True

                # 预取窗口持有的是启动时的正文；模型返回前作者可能改写或清空章节。
                # 旧结果不能覆盖新版本，最新版本由保存路径的延迟同步接手。
                if not await _chapter_content_matches(novel_id, chapter_num, extracted_content):
                    raise _StaleChapterContent

                # Validate
                await self._broadcast_stage(novel_id, chapter_num, "验证数据")
                extraction_trace = getattr(extraction_meta, "trace", None)
                with recording(extraction_trace):
                    record("validator.input", fact)
                    fact = validator.validate(fact)
                    record("validator.output", fact)
                    # Resolve name variants → canonical (upstream alias unification)
                    fact = name_resolver.resolve(fact)
                    record("name_resolver.output", fact)
                fact = fact.model_copy(update={"source_digest": source_digest(extracted_content)})
                support_review = getattr(self.extractor, "review_support", None)
                if support_review is not None and deep_review:
                    await self._broadcast_stage(novel_id, chapter_num, "复核原文支持")
                    with recording(extraction_trace):
                        support_usage = await self._run_stage(
                            "复核原文支持", support_review(fact, extracted_content),
                            _SUPPORT_REVIEW_TIMEOUT_S,
                            novel_id=novel_id, chapter_num=chapter_num,
                        )
                    support_usd, support_cny = await record_analysis_usage(
                        support_usage, total - done_count, count_chapter=False,
                    )
                    support_usage_recorded = True
                    chapter_usage.prompt_tokens += support_usage.prompt_tokens
                    chapter_usage.completion_tokens += support_usage.completion_tokens
                    chapter_usage.total_tokens += support_usage.total_tokens
                    _ch_cost_usd += support_usd
                    _ch_cost_cny += support_cny
                    if not await _chapter_content_matches(novel_id, chapter_num, extracted_content):
                        raise _StaleChapterContent
                    from src.extraction.semantic_review import review_complete
                    if not review_complete(fact):
                        from src.db import fact_revision_store
                        candidate_id = await fact_revision_store.save_candidate(novel_id, chapter_pk, {
                            "fact_json": fact.model_dump(), "llm_model": extraction_trace.get("model") if extraction_trace else _current_model_name(),
                            "extraction_trace": extraction_trace, "segment_count": extraction_meta.segment_count,
                            "context_digest": getattr(extraction_meta, "context_digest", ""),
                            "input_tokens": chapter_usage.prompt_tokens, "output_tokens": chapter_usage.completion_tokens,
                            "cost_usd": _ch_cost_usd, "cost_cny": _ch_cost_cny,
                        }, extracted_content, task_id)
                        if candidate_id is None:
                            raise _StaleChapterContent
                        failure = ExtractionError("语义复核未完成，已保留付费候选和旧记忆；重试将优先复核候选")
                        failure.error_type = "semantic_review"
                        failure.extraction_trace = extraction_trace
                        raise failure
                elif support_review is not None and not deep_review:
                    # 轻量模式：跳过 grounding（实测占单章 98% 耗时），
                    # 只保留主抽取结果。事实仍参与写作锚点，但没有逐句原文复核。
                    # 合同版本必须一起打上：否则会被 classify_memory 判成 legacy。
                    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION

                    fact = fact.model_copy(update={
                        "review_mode": "light",
                        "memory_contract_version": MEMORY_CONTRACT_VERSION,
                        "source_review_complete": False,
                        "semantic_reviews": [],
                    })
                with recording(extraction_trace):
                    record("store.input", fact)

                # 2026-09-19 归档：逐章 process_chapter 已移除 —— 它在前 5 章每章必调 LLM，
                # 且与「分析完成的自动重建」背靠背往同一份数据里写两种结果。
                # 层级数据仍由 world_structure_store 读取（数据没删）。
                world_structure_updated = False

                await self._broadcast_stage(novel_id, chapter_num, "保存数据")
                elapsed_ms = int(time.time() * 1000) - start_ms
                _metric_prompt = chapter_usage.prompt_tokens
                _metric_completion = chapter_usage.completion_tokens
                _chapter_times.append(elapsed_ms)
                self._update_live_timing(novel_id, _chapter_times, _analysis_start_ms, total, done_count)

                # Store fact first (upsert on (novel_id, chapter_id) creates the row)
                saved = await chapter_fact_store.insert_chapter_fact(
                    novel_id=novel_id,
                    chapter_id=chapter_pk,
                    fact=fact,
                    llm_model=(extraction_trace.get("model") if extraction_trace and extraction_trace.get("model")
                               else _current_model_name()),
                    extraction_ms=elapsed_ms,
                    input_tokens=chapter_usage.prompt_tokens,
                    output_tokens=chapter_usage.completion_tokens,
                    cost_usd=_ch_cost_usd,
                    cost_cny=_ch_cost_cny,
                    is_truncated=extraction_meta.is_truncated,
                    segment_count=extraction_meta.segment_count,
                    expected_content=extracted_content,
                    task_id=task_id,
                    extraction_trace=extraction_trace,
                )
                if not saved:
                    raise _StaleChapterContent
                name_resolver.accumulate_from_chapter(fact)

                # Scene extraction —— 2026-09-15 起改为「按需」，不再随分析每章自动跑。
                #
                # 为什么停：它不是「世界观抽取」。ChapterFact 的十类字段（人物/关系/
                # 地点/空间关系/事件/物品/组织/概念/伏笔/世界声明）一次调用全出，服务
                # 六个工作台 tab；而场景是**另一次独立的 LLM 调用**，只服务两个展示型
                # 消费者（场景库页 / 编辑世界的地点详情），两者都不在这六个 tab 里。
                # 也就是说：主链路每章都在为「用户可能永远不点开的页面」付一次 LLM。
                #
                # 为什么零损失：规则版实现（services/scene_extractor/）产出**字段完全
                # 相同**（index/title/location/characters/summary/emotional_tone/
                # character_roles），且吃的是主链路已有的 fact 数据 —— 零额外调用。
                # 场景库页本就写着「LLM 优先 → 规则回退」，往下会自然落到规则版。
                #
                # 按需入口：场景库页的「用 AI 精修本章」按钮
                #   → POST /api/analysis/novels/{novel_id}/scenes/{chapter_num}/extract
                #
                # 要恢复自动：在此调一次 extract_scenes_llm(novel_id, chapter_pk,
                # chapter_num, chapter["content"], fact) 即可 —— 它就是原先
                # _run_scene_extraction 的实现，已搬到 scene_extractor/api.py
                # 供按需端点共用（此时需自行 create_task 并持有引用防 GC）。

                warning = await self._ensure_fact_vectors_bounded(
                    novel_id, chapter_num, fact, chapter_text=extracted_content,
                )
                if warning:
                    _run_warnings.append(warning)
                if not await _chapter_content_matches(novel_id, chapter_num, extracted_content):
                    raise _StaleChapterContent

                # Update chapter status
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, chapter_num, "completed",
                    **({"error_msg": warning["error"], "error_type": warning["error_type"]} if warning else {}),
                )

                # Update cumulative stats
                prior_counts = existing_counts.get(chapter_num, (0, 0, 0))
                current_counts = (len(fact.characters) + len(fact.locations),
                                  len(fact.relationships), len(fact.events))
                for key, old_count, new_count in zip(
                    ("entities", "relations", "events"), prior_counts, current_counts,
                ):
                    stats[key] += new_count - old_count
                existing_counts[chapter_num] = current_counts

                # Broadcast chapter done
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": chapter_num,
                    "status": "completed",
                    "world_structure_updated": world_structure_updated,
                    **({"embedding_warning": warning} if warning else {}),
                })

            except _StaleChapterContent:
                _metric_status = "stale"
                logger.info("丢弃过期事实 novel=%s ch=%s", novel_id, chapter_num)
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, chapter_num, "pending"
                )
                stats["skipped"] = stats.get("skipped", 0) + 1
                await manager.broadcast(novel_id, {
                    "type": "chapter_done", "chapter": chapter_num, "status": "pending",
                })

            except ExtractionError as e:
                _metric_status = "failed"
                _err_usage = getattr(e, "usage", None)
                if _err_usage is not None:
                    _metric_prompt = getattr(_err_usage, "prompt_tokens", 0)
                    _metric_completion = getattr(_err_usage, "completion_tokens", 0)
                if getattr(e, "usage", None) is not None and not primary_usage_recorded:
                    await record_analysis_usage(e.usage, 0, count_chapter=False)
                elapsed_ms = int(time.time() * 1000) - start_ms
                _chapter_times.append(elapsed_ms)
                self._update_live_timing(novel_id, _chapter_times, _analysis_start_ms, total, done_count)
                err_type, err_msg = getattr(e, "error_type", "parse_error"), str(e)[:500]
                logger.error("Extraction failed for chapter %d [%s]: %s", chapter_num, err_type, e)
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, chapter_num, "failed",
                    error_msg=err_msg, error_type=err_type,
                )
                _failed_in_run.append({**chapter, "error_type": err_type})
                _run_errors.append({
                    "chapter": chapter_num, "stage": "extract",
                    "error_type": err_type, "error": err_msg[:200],
                    "extraction_trace": getattr(e, "extraction_trace", None),
                })
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": chapter_num,
                    "status": "failed",
                    "error": err_msg,
                    "error_type": err_type,
                })

            except Exception as e:
                _metric_status = "failed"
                if getattr(e, "usage", None) is not None and (not primary_usage_recorded or not support_usage_recorded):
                    await record_analysis_usage(e.usage, 0, count_chapter=False)
                elapsed_ms = int(time.time() * 1000) - start_ms
                _chapter_times.append(elapsed_ms)
                self._update_live_timing(novel_id, _chapter_times, _analysis_start_ms, total, done_count)
                err_type, err_msg = _classify_error(e)
                logger.error("Unexpected error for chapter %d [%s]: %s", chapter_num, err_type, e)
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, chapter_num, "failed",
                    error_msg=err_msg, error_type=err_type,
                )
                _failed_in_run.append({**chapter, "error_type": err_type})
                _run_errors.append({
                    "chapter": chapter_num, "stage": "extract",
                    "error_type": err_type, "error": err_msg[:200],
                    "extraction_trace": getattr(e, "extraction_trace", None),
                })
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": chapter_num,
                    "status": "failed",
                    "error": err_msg,
                    "error_type": err_type,
                })

            # 抽取埋点：一章结束落一条可聚合的结构化日志。
            # calls 由 contextvar 在每次 LLM 调用时累加（含 prefetch / 主抽取 /
            # 复核 / 截断重试）；tokens 与耗时同口径写入 chapter_facts。
            logger.info(
                "extract_metrics novel=%s ch=%s status=%s review=%s calls=%s "
                "prompt_tokens=%s completion_tokens=%s elapsed_ms=%s",
                novel_id, chapter_num, _metric_status, _metric_mode, _usage_state[0][0],
                _metric_prompt, _metric_completion, int(time.time() * 1000) - start_ms,
            )
            exit_analysis_scope(_usage_state)

            # Update task progress
            await analysis_task_store.update_task_progress(task_id, chapter_num)

            # Broadcast overall progress
            progress_msg: dict = {
                "type": "progress",
                "chapter": chapter_num,
                "total": total,
                "done": done_count,
                "stats": stats,
            }
            if is_cloud:
                progress_msg["cost"] = cost_stats
            if _chapter_times:
                avg_ms = sum(_chapter_times) // len(_chapter_times)
                remaining = total - done_count
                progress_msg["timing"] = {
                    "last_chapter_ms": _chapter_times[-1],
                    "avg_chapter_ms": avg_ms,
                    "elapsed_total_ms": int(time.time() * 1000) - _analysis_start_ms,
                    "eta_ms": avg_ms * remaining,
                }
            await manager.broadcast(novel_id, progress_msg)

        # ── Auto-retry failed chapters (1 attempt) ──
        if _failed_in_run and not _budget_exhausted:
            logger.info("Auto-retrying %d failed chapters", len(_failed_in_run))
            await self._broadcast_stage(novel_id, chapter_end, f"重试 {len(_failed_in_run)} 个失败章节")
            for retry_ch in _failed_in_run:
                if self._task_signals.get(task_id, "running") in ("paused", "cancelled"):
                    return
                # chapter dict comes from get_chapter_content (column: chapter_num);
                # accept both key spellings to avoid KeyError crashing the run loop
                retry_num = retry_ch.get("chapter_number") or retry_ch["chapter_num"]
                # N28.3: content_policy chapters will always be rejected — skip retry
                if retry_ch.get("error_type") in ("content_policy", "embedding_dimension", "semantic_review"):
                    logger.info(
                        "Skipping retry for chapter %d: %s (config-level, retry won't help)",
                        retry_num, retry_ch.get("error_type"),
                    )
                    continue
                retry_start = int(time.time() * 1000)
                retry_primary_recorded = False
                retry_support_recorded = False
                try:
                    _, fact, usage, retry_meta = await self._prefetch_extract(
                        novel_id, retry_num, retry_ch["content"], _genre, ws,
                        chapter_meta=retry_ch,
                    )
                    retry_trace = getattr(retry_meta, "trace", None)
                    retry_cost_usd, retry_cost_cny = await record_analysis_usage(usage, 0)
                    retry_primary_recorded = True
                    if not await _chapter_content_matches(novel_id, retry_num, retry_ch["content"]):
                        logger.info("跳过过期事实重试 novel=%s ch=%s", novel_id, retry_num)
                        await analysis_task_store.update_chapter_analysis_status(
                            novel_id, retry_num, "pending"
                        )
                        continue
                    with recording(retry_trace):
                        record("validator.input", fact)
                        fact = validator.validate(fact)
                        record("validator.output", fact)
                    # The normal resolver has already seen later chapters.
                    # Rebuild from valid predecessors so a retry cannot learn
                    # aliases or identity decisions from the future.
                    retry_name_resolver = NameResolver()
                    for preceding_fact in await _load_chapter_facts(novel_id, chapter_end=retry_num - 1):
                        retry_name_resolver.accumulate_from_chapter(preceding_fact)
                    with recording(retry_trace):
                        fact = retry_name_resolver.resolve(fact)
                        record("name_resolver.output", fact)
                    fact = fact.model_copy(update={"source_digest": source_digest(retry_ch["content"])})
                    support_review = getattr(self.extractor, "review_support", None)
                    if support_review is not None:
                        with recording(retry_trace):
                            extra = await self._run_stage(
                                "复核原文支持（重试）", support_review(fact, retry_ch["content"]),
                                _SUPPORT_REVIEW_TIMEOUT_S,
                                novel_id=novel_id, chapter_num=retry_num,
                            )
                        extra_usd, extra_cny = await record_analysis_usage(extra, 0, count_chapter=False)
                        retry_support_recorded = True
                        usage.prompt_tokens += extra.prompt_tokens
                        usage.completion_tokens += extra.completion_tokens
                        usage.total_tokens += extra.total_tokens
                        retry_cost_usd += extra_usd
                        retry_cost_cny += extra_cny
                        from src.extraction.semantic_review import review_complete
                        if not review_complete(fact):
                            from src.db import fact_revision_store
                            await fact_revision_store.save_candidate(novel_id, retry_ch["id"], {
                                "fact_json": fact.model_dump(), "llm_model": (retry_trace or {}).get("model") or _current_model_name(),
                                "extraction_trace": retry_trace, "segment_count": retry_meta.segment_count,
                                "context_digest": getattr(retry_meta, "context_digest", ""),
                                "input_tokens": usage.prompt_tokens, "output_tokens": usage.completion_tokens,
                                "cost_usd": retry_cost_usd, "cost_cny": retry_cost_cny,
                            }, retry_ch["content"], task_id)
                            error = ExtractionError("自动重试的语义复核仍未完成，保留旧记忆和候选")
                            error.error_type = "semantic_review"
                            raise error
                    with recording(retry_trace):
                        record("store.input", fact)
                    retry_elapsed = int(time.time() * 1000) - retry_start
                    saved = await chapter_fact_store.insert_chapter_fact(
                        novel_id=novel_id,
                        chapter_id=retry_ch["id"],
                        fact=fact,
                        llm_model=(retry_trace or {}).get("model") or _current_model_name(),
                        extraction_ms=retry_elapsed,
                        input_tokens=usage.prompt_tokens,
                        output_tokens=usage.completion_tokens,
                        cost_usd=retry_cost_usd,
                        cost_cny=retry_cost_cny,
                        is_truncated=retry_meta.is_truncated,
                        segment_count=retry_meta.segment_count,
                        expected_content=retry_ch["content"],
                        task_id=task_id,
                        extraction_trace=retry_trace,
                    )
                    if not saved:
                        logger.info("重试落库时正文已变 novel=%s ch=%s", novel_id, retry_num)
                        await analysis_task_store.update_chapter_analysis_status(
                            novel_id, retry_num, "pending"
                        )
                        continue
                    retry_name_resolver.accumulate_from_chapter(fact)
                    warning = await self._ensure_fact_vectors_bounded(
                        novel_id, retry_num, fact, chapter_text=retry_ch["content"],
                    )
                    if warning:
                        _run_warnings.append(warning)
                    if not await _chapter_content_matches(novel_id, retry_num, retry_ch["content"]):
                        await analysis_task_store.update_chapter_analysis_status(novel_id, retry_num, "pending")
                        continue
                    await analysis_task_store.update_chapter_analysis_status(
                        novel_id, retry_num, "completed",
                        **({"error_msg": warning["error"], "error_type": warning["error_type"]} if warning else {}),
                    )
                    prior_counts = existing_counts.get(retry_num, (0, 0, 0))
                    current_counts = (len(fact.characters) + len(fact.locations),
                                      len(fact.relationships), len(fact.events))
                    for key, old_count, new_count in zip(
                        ("entities", "relations", "events"), prior_counts, current_counts,
                    ):
                        stats[key] += new_count - old_count
                    existing_counts[retry_num] = current_counts
                    await manager.broadcast(novel_id, {
                        "type": "chapter_done",
                        "chapter": retry_num,
                        "status": "retry_success",
                        **({"embedding_warning": warning} if warning else {}),
                    })
                    logger.info("Auto-retry succeeded for chapter %d", retry_num)
                except Exception as e:
                    if getattr(e, "usage", None) is not None and (not retry_primary_recorded or not retry_support_recorded):
                        await record_analysis_usage(e.usage, 0, count_chapter=False)
                    err_type, err_msg = _classify_error(e)
                    err_type = getattr(e, "error_type", err_type)
                    logger.warning("Auto-retry failed for chapter %d [%s]: %s", retry_num, err_type, e)
                    await analysis_task_store.update_chapter_analysis_status(
                        novel_id, retry_num, "failed",
                        error_msg=err_msg, error_type=err_type,
                    )
                    _run_errors.append({
                        "chapter": retry_num, "stage": "retry",
                        "error_type": err_type, "error": err_msg[:200],
                    })

        # ── Persist timing summary ──
        if _chapter_times or _run_warnings or _run_errors:
            timing_summary = {
                "total_ms": int(time.time() * 1000) - _analysis_start_ms,
                "avg_chapter_ms": sum(_chapter_times) // len(_chapter_times) if _chapter_times else 0,
                "min_chapter_ms": min(_chapter_times) if _chapter_times else 0,
                "max_chapter_ms": max(_chapter_times) if _chapter_times else 0,
                "chapters_processed": len(_chapter_times),
                # 终态阶段：预算中断要能和正常完成区分开
                "stage": "budget_exhausted" if _budget_exhausted else "done",
                # 失败章节详情：completed_with_errors 时可从任务接口直接看到原因
                "errors": _run_errors,
                "failed_chapters": sorted({e["chapter"] for e in _run_errors}),
                "warnings": _run_warnings,
            }
            if target_chapters is not None:
                timing_summary["target_chapters"] = sorted(set(target_chapters))
            await analysis_task_store.save_timing_summary(task_id, timing_summary)

        # ── 2026-09-19 归档：分析尾的「层级增强」整块已移除 ──
        # 原内容：零 LLM 的场景转场投票 + 条件触发的 LLM 层级复核
        # （LocationHierarchyReviewer，orphan≥3 才跑）+ consolidate_hierarchy 合并回写。
        # 它属于「层级重建链」；归档后不再执行，库里既有层级数据保持不变。

        # Auto-generate synopsis if not already present
        try:
            await self._broadcast_stage(novel_id, chapter_end, "生成小说概要")
            novel_row = await novel_store.get_novel(novel_id)
            if novel_row and not novel_row.get("synopsis"):
                from src.extraction.synopsis_generator import SynopsisGenerator

                from shared.models.analyzer import AnalyzerNovel

                fact_rows = await _load_chapter_facts(novel_id)
                events, characters, locations = [], set(), set()
                for fact in fact_rows:
                    if fact.chapter_id <= 0:
                        continue
                    events.extend(event.summary for event in fact.events
                        if event.importance in ("high", "medium"))
                    characters.update(character.name for character in fact.characters if character.name)
                    locations.update(location.name for location in fact.locations if location.name)

                if events or characters or locations:
                    gen = SynopsisGenerator(llm=self.extractor.llm)
                    synopsis = await asyncio.wait_for(gen.generate(
                        title=novel_row["title"],
                        author=novel_row.get("author"),
                        high_importance_events=events,
                        main_characters=sorted(characters)[:20],
                        main_locations=sorted(locations)[:15],
                    ), timeout=120)
                    # An edit during generation must not publish a synopsis made
                    # from the old facts. Don't hold a DB session during the LLM call.
                    if synopsis and fact_rows == await _load_chapter_facts(novel_id):
                        async with async_session() as session:
                            novel = await session.get(AnalyzerNovel, novel_id)
                            if novel and not novel.synopsis:
                                novel.synopsis = synopsis
                                await session.commit()
                                logger.info("Synopsis auto-generated for novel %s", novel_id)
        except asyncio.TimeoutError:
            logger.warning("Synopsis auto-generation timed out (>120s), skipping")
        except Exception as e:
            logger.warning("Synopsis auto-generation failed: %s", e)

        # All chapters processed — check for remaining failures
        await self._broadcast_stage(novel_id, chapter_end, "完成分析")
        # 写入终态前检查信号：若在收尾阶段被暂停/取消，不覆盖用户看到的 paused/cancelled
        if self._task_signals.get(task_id, "running") in ("paused", "cancelled"):
            logger.info("Task %s was paused/cancelled during finalization, skip final_status overwrite", task_id)
            self._task_signals.pop(task_id, None)
            self._live_timing.pop(novel_id, None)
            return
        original_start = task_chapter_start if task_chapter_start is not None else chapter_start
        unfinished = []
        for row in await analysis_task_store.get_unfinished_chapters(novel_id, original_start, chapter_end):
            number = row["chapter_num"]
            if target_chapters is not None and number not in target_chapters:
                continue
            # Blank, excluded, removed and front/back matter chapters are
            # deliberate skips. Recheck live text so an author edit during the
            # model call cannot turn a pending source version into success.
            current = await analysis_task_store.get_chapter_content(novel_id, number)
            if (not current or current.get("is_excluded")
                    or _is_front_back_matter(current.get("title"))
                    or _is_blank_analysis_text(current.get("content"))):
                continue
            if current.get("analysis_status") not in ("completed", "done"):
                unfinished.append({**row, "analysis_status": current.get("analysis_status")})
        pending = [row for row in unfinished if row["analysis_status"] != "failed"]
        if pending:
            await analysis_task_store.append_timing_errors(task_id, [{
                "chapter": row["chapter_num"], "stage": "source_sync",
                "error_type": "incomplete", "error": "当前正文版本的事实尚未完成同步",
            } for row in pending])
        final_status = "completed_with_errors" if unfinished else "completed"
        if not await analysis_task_store.finalize_task_if_running(task_id, final_status):
            logger.info("Task %s no longer running; leave its user-selected status intact", task_id)
            return
        # 分析完成：失效别名缓存与实体档案缓存，让后续聚合/百科/图谱读到最新别名组
        try:
            from src.services.alias_resolver import invalidate_alias_cache
            from src.services import entity_aggregator
            from src.services.org_alias_resolver import invalidate_org_alias_cache
            from src.services.foreshadowing_service import invalidate_fs_cache
            invalidate_alias_cache(novel_id)
            invalidate_org_alias_cache(novel_id)
            invalidate_fs_cache(novel_id)
            entity_aggregator.invalidate_cache(novel_id)
        except Exception:
            logger.warning("缓存失效失败 for novel %s", novel_id, exc_info=True)
        completed_msg: dict = {
            "type": "task_status",
            "status": final_status,
            "stats": stats,
            **({"warnings": _run_warnings} if _run_warnings else {}),
        }
        if is_cloud:
            completed_msg["cost"] = cost_stats
        await manager.broadcast(novel_id, completed_msg)
        self._task_signals.pop(task_id, None)
        self._live_timing.pop(novel_id, None)
        logger.info("Task %s completed for novel %s", task_id, novel_id)

        # 2026-09-19 归档：分析完成后的两个自动任务已移除 ——
        #   ① _auto_rebuild_hierarchy（纯算法重算层级）
        #   ② _auto_spatial_completion（LLM，最多 10 批 / 300s，每本书一次）
        # 它们与「逐章重建」是同一条链的三套实现，互相覆盖同一份数据。
        # 移除后：分析更快更省；既有书数据不变；新书退回「抽取自带」口径。
