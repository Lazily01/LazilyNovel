"""Chapter-by-chapter analysis pipeline (main loop)."""

from __future__ import annotations

import re  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging
import time

from src.db import analysis_task_store, chapter_fact_store, entity_dictionary_store
from src.db import novel_store, world_structure_store
from src.db.database import async_session
from src.extraction.chapter_fact_extractor import ExtractionError
from src.extraction.fact_validator import FactValidator
from src.extraction.name_resolver import NameResolver
from src.services import embedding_service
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


class _StaleChapterContent(Exception):
    """The chapter changed while its facts were being extracted."""


def _is_blank_analysis_text(content: str | None) -> bool:
    text = re.sub(r"<[^>]+>", "", content or "").strip()
    return text in ("", "（空）", "-", "无") or len(text) <= 1


class PipelineMixin:

    async def _prefetch_extract(
        self,
        novel_id: str,
        chapter_num: int,
        chapter_text: str,
        genre: str | None,
        ws,
    ):
        """Build context + run LLM extract for the next chapter in advance.

        Runs as a background task while the current chapter's post-processing
        is still in flight. Context is built from the DB state before the
        current chapter lands, so it misses at most one chapter of increment.
        """
        # 2026-09-19 归档后：ws 直接来自 world_structure_store（原来由 WorldStructureAgent 持有）。
        # 数据与注入行为不变（context_summary_builder 对 None/{} 同样按 `if not ...` 处理）。
        _loc_parents = ws.location_parents if ws else None
        _loc_tiers = dict(ws.location_tiers) if ws and ws.location_tiers else None
        context = await self.context_builder.build(
            novel_id, chapter_num,
            location_parents=_loc_parents,
            location_tiers=_loc_tiers,
        )
        fact, usage, meta = await self.extractor.extract(
            novel_id=novel_id,
            chapter_id=chapter_num,
            chapter_text=chapter_text,
            context_summary=context,
            genre_hint=genre,
        )
        return chapter_text, fact, usage, meta

    async def _run_loop(
        self,
        task_id: str,
        novel_id: str,
        chapter_start: int,
        chapter_end: int,
        force: bool = False,
        task_chapter_start: int | None = None,
    ) -> None:
        """Main analysis loop. Runs as a background asyncio task."""
        self._active_loops.add(task_id)
        try:
            await self._run_loop_inner(
                task_id, novel_id, chapter_start, chapter_end, force,
                task_chapter_start=task_chapter_start,
            )
        except Exception as e:
            # 兜底：循环体之外的异常（DB 错误、后处理 KeyError 等）不应让任务卡死为 running
            logger.error("Analysis loop crashed for task %s: %s", task_id, e, exc_info=True)
            try:
                await analysis_task_store.update_task_status(task_id, "completed_with_errors")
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

    async def _run_loop_inner(
        self,
        task_id: str,
        novel_id: str,
        chapter_start: int,
        chapter_end: int,
        force: bool = False,
        task_chapter_start: int | None = None,
    ) -> None:
        """Inner analysis loop body."""
        total = chapter_end - chapter_start + 1
        stats = {"entities": 0, "relations": 0, "events": 0}

        # Timing tracking
        _chapter_times: list[int] = []
        _analysis_start_ms = int(time.time() * 1000)
        # Track chapters that failed during this run (for auto-retry)
        _failed_in_run: list[dict] = []
        # Error details for timing_summary (completed_with_errors 必须可查因)
        _run_errors: list[dict] = []
        # Quality tracking
        _quality_stats = {"truncated_count": 0, "segmented_count": 0, "total_segments": 0}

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

        # Pre-compute stats from existing chapter facts so resumed analysis
        # shows cumulative counts (not zeros) for already-completed chapters.
        if not force:
            existing_facts = await chapter_fact_store.get_all_chapter_facts(novel_id)
            for ef in existing_facts:
                ch_id = ef.get("chapter_id", 0)
                if chapter_start <= ch_id <= chapter_end:
                    fact_data = ef.get("fact", {})
                    stats["entities"] += len(fact_data.get("characters", [])) + len(fact_data.get("locations", []))
                    stats["relations"] += len(fact_data.get("relationships", []))
                    stats["events"] += len(fact_data.get("events", []))

        # ws 由 store 直读（2026-09-19 归档后不再有 WorldStructureAgent）：
        # 只有「层级重建链」需要 agent，而它的产出仍留在库里，这里读同一份数据。
        ws = await world_structure_store.load(novel_id)

        # Create a per-analysis validator to avoid shared state between concurrent novels
        validator = FactValidator(
            genre=ws.novel_genre_hint if ws and ws.novel_genre_hint else None
        )

        # Broadcast initial state immediately so frontend shows total count
        await manager.broadcast(novel_id, {
            "type": "progress",
            "chapter": chapter_start,
            "total": total,
            "done": 0,
            "stats": stats,
        })

        # Build name corrections from entity dictionary (numeric-prefix fix).
        # E.g., if dictionary has "二愣子" and LLM extracts "愣子", correct it.
        _NUM_PREFIXES = frozenset("一二三四五六七八九十")
        try:
            _dict_entries = await entity_dictionary_store.get_all(novel_id)
            _corrections: dict[str, str] = {}
            _dict_names = {e.name for e in _dict_entries}
            for entry in _dict_entries:
                name = entry.name
                if (
                    len(name) >= 3
                    and name[0] in _NUM_PREFIXES
                    and entry.entity_type == "person"
                ):
                    short_form = name[1:]
                    # Only correct if the short form is NOT itself a
                    # legitimate entity in the dictionary
                    if short_form not in _dict_names:
                        _corrections[short_form] = name
            if _corrections:
                validator.set_name_corrections(_corrections)
                logger.info(
                    "Name corrections loaded: %s",
                    ", ".join(f"{k}→{v}" for k, v in _corrections.items()),
                )
        except Exception as e:
            logger.warning("Failed to build name corrections: %s", e)

        # NameResolver: unify character name variants at extraction time.
        # This prevents alias fragmentation (行者/孙悟空 → 孙悟空 everywhere).
        name_resolver = NameResolver()
        try:
            _dict_entries_for_resolver = await entity_dictionary_store.get_all(novel_id)
            name_resolver.load_from_entity_dictionary(_dict_entries_for_resolver)
        except Exception as e:
            logger.warning("Failed to load NameResolver from entity_dictionary: %s", e)

        # Pipeline prefetch window: up to _CONCURRENT_WINDOW chapters have their
        # (context build + LLM extract) in flight concurrently, hiding the
        # dominant ~30s LLM latency. Chapters inside the window build context
        # from the DB state at launch time, so they miss at most (window-1)
        # chapters of increment — an accepted quality tradeoff for speed.
        _CONCURRENT_WINDOW = 3
        _prefetch: dict[int, asyncio.Task | None] = {}
        _genre = ws.novel_genre_hint if ws else None

        def cancel_prefetch(chapter_num: int) -> None:
            task = _prefetch.pop(chapter_num, None)
            if task is not None and not task.done():
                task.cancel()

        for chapter_num in range(chapter_start, chapter_end + 1):
            # Check for pause/cancel signal
            signal = self._task_signals.get(task_id, "running")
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

            # Fill the concurrency window: launch (context + extract) for the
            # next few chapters in parallel.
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
                    and (force or _nch.get("analysis_status") != "completed")
                )
                if _extractable:
                    _prefetch[_n] = asyncio.create_task(
                        self._prefetch_extract(
                            novel_id, _n, _nch["content"], _genre, ws,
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
                done_count = chapter_num - chapter_start + 1
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
                continue
            if not chapter:
                cancel_prefetch(chapter_num)
                logger.warning("Chapter %d not found for novel %s, skipping", chapter_num, novel_id)
                # Still broadcast progress so frontend updates
                done_count = chapter_num - chapter_start + 1
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
                continue

            # Skip excluded chapters (user decision — always skip, even with force)
            if chapter.get("is_excluded") or _is_front_back_matter(chapter.get("title", "")):
                cancel_prefetch(chapter_num)
                _reason = "用户排除" if chapter.get("is_excluded") else "序言/后记"
                logger.info(
                    "Skipping chapter %d (%s): %s", chapter_num, _reason,
                    chapter.get("title"),
                )
                await analysis_task_store.update_task_progress(task_id, chapter_num)
                done_count = chapter_num - chapter_start + 1
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
                continue

            # Skip already-completed chapters unless force=True
            if not force and chapter["analysis_status"] == "completed":
                cancel_prefetch(chapter_num)
                logger.debug("Skipping already-completed chapter %d", chapter_num)
                await analysis_task_store.update_task_progress(task_id, chapter_num)
                done_count = chapter_num - chapter_start + 1
                await manager.broadcast(novel_id, {
                    "type": "progress",
                    "chapter": chapter_num,
                    "total": total,
                    "done": done_count,
                    "stats": stats,
                })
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

            try:
                # Build context summary (inject location hierarchy if available)
                # Skip when the prefetch window already built it for this chapter.
                _prefetched = chapter_num in _prefetch and _prefetch[chapter_num] is not None
                if not _prefetched:
                    await self._broadcast_stage(novel_id, chapter_num, "构建上下文")
                    _loc_parents = ws.location_parents if ws else None
                    _loc_tiers = dict(ws.location_tiers) if ws and ws.location_tiers else None
                    context = await self.context_builder.build(
                        novel_id, chapter_num,
                        location_parents=_loc_parents,
                        location_tiers=_loc_tiers,
                    )

                # Extract facts (pipelined prefetch hides the LLM latency)
                await self._broadcast_stage(novel_id, chapter_num, "AI 提取中")
                if _prefetched:
                    extracted_content, fact, chapter_usage, extraction_meta = await _prefetch.pop(chapter_num)
                else:
                    extracted_content = chapter["content"]
                    fact, chapter_usage, extraction_meta = await self.extractor.extract(
                        novel_id=novel_id,
                        chapter_id=chapter_num,
                        chapter_text=extracted_content,
                        context_summary=context,
                        genre_hint=_genre,
                    )
                # Track quality stats
                if extraction_meta.is_truncated:
                    _quality_stats["truncated_count"] += 1
                if extraction_meta.segment_count > 1:
                    _quality_stats["segmented_count"] += 1
                _quality_stats["total_segments"] += extraction_meta.segment_count

                # Accumulate cost (cloud mode)
                if is_cloud:
                    cost_stats["total_input_tokens"] += chapter_usage.prompt_tokens
                    cost_stats["total_output_tokens"] += chapter_usage.completion_tokens
                    spent_usd = (
                        (chapter_usage.prompt_tokens / 1_000_000) * _input_price
                        + (chapter_usage.completion_tokens / 1_000_000) * _output_price
                    )
                    spent_cny = spent_usd * 7.2
                    cost_stats["total_cost_usd"] = round(
                        cost_stats["total_cost_usd"] + spent_usd, 4
                    )
                    cost_stats["total_cost_cny"] = round(
                        cost_stats["total_cost_usd"] * 7.2, 2
                    )
                    _chapters_done_with_cost += 1
                    remaining = total - (chapter_num - chapter_start + 1)
                    if _chapters_done_with_cost > 0 and remaining > 0:
                        avg_cost = cost_stats["total_cost_usd"] / _chapters_done_with_cost
                        cost_stats["estimated_remaining_usd"] = round(avg_cost * remaining, 4)
                        cost_stats["estimated_remaining_cny"] = round(
                            cost_stats["estimated_remaining_usd"] * 7.2, 2
                        )
                    else:
                        cost_stats["estimated_remaining_usd"] = 0.0
                        cost_stats["estimated_remaining_cny"] = 0.0

                    # Persist to monthly usage
                    updated = await add_monthly_usage(
                        spent_usd, spent_cny,
                        chapter_usage.prompt_tokens,
                        chapter_usage.completion_tokens,
                    )
                    cost_stats["monthly_used_cny"] = updated.get("cny", 0.0)
                    # Refresh budget from DB (user may have changed it mid-analysis)
                    _monthly_budget = await get_monthly_budget()
                    cost_stats["monthly_budget_cny"] = _monthly_budget

                # 预取窗口持有的是启动时的正文；模型返回前作者可能改写或清空章节。
                # 旧结果不能覆盖新版本，最新版本由保存路径的延迟同步接手。
                if not await _chapter_content_matches(novel_id, chapter_num, extracted_content):
                    raise _StaleChapterContent

                # Validate
                await self._broadcast_stage(novel_id, chapter_num, "验证数据")
                fact = validator.validate(fact)

                # Resolve name variants → canonical (upstream alias unification)
                fact = name_resolver.resolve(fact)

                # 2026-09-19 归档：逐章 process_chapter 已移除 —— 它在前 5 章每章必调 LLM，
                # 且与「分析完成的自动重建」背靠背往同一份数据里写两种结果。
                # 层级数据仍由 world_structure_store 读取（数据没删）。
                world_structure_updated = False

                await self._broadcast_stage(novel_id, chapter_num, "保存数据")
                elapsed_ms = int(time.time() * 1000) - start_ms
                _chapter_times.append(elapsed_ms)
                self._update_live_timing(novel_id, _chapter_times, _analysis_start_ms, total, chapter_num - chapter_start + 1)

                # Per-chapter cost (cloud mode)
                _ch_cost_usd = 0.0
                _ch_cost_cny = 0.0
                if is_cloud:
                    _ch_cost_usd = round(
                        (chapter_usage.prompt_tokens / 1_000_000) * _input_price
                        + (chapter_usage.completion_tokens / 1_000_000) * _output_price,
                        6,
                    )
                    _ch_cost_cny = round(_ch_cost_usd * 7.2, 4)

                # Store fact first (upsert on (novel_id, chapter_id) creates the row)
                saved = await chapter_fact_store.insert_chapter_fact(
                    novel_id=novel_id,
                    chapter_id=chapter_pk,
                    fact=fact,
                    llm_model=_current_model_name(),
                    extraction_ms=elapsed_ms,
                    input_tokens=chapter_usage.prompt_tokens,
                    output_tokens=chapter_usage.completion_tokens,
                    cost_usd=_ch_cost_usd,
                    cost_cny=_ch_cost_cny,
                    is_truncated=extraction_meta.is_truncated,
                    segment_count=extraction_meta.segment_count,
                    expected_content=extracted_content,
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

                # Index embeddings in pgvector
                try:
                    fact_data = fact.model_dump()
                    fact_summary = embedding_service.build_fact_summary(fact_data)
                    await embedding_service.index_chapter(
                        novel_id, chapter_num, chapter["content"], fact_summary
                    )
                    await embedding_service.index_entities_from_fact(
                        novel_id, chapter_num, fact_data
                    )
                except embedding_service.EmbeddingDimensionError:
                    # 维度不匹配是配置级错误（embedding 模型与 pgvector 列不兼容），
                    # 静默跳过会让语义检索无数据且用户无感知；重新抛给章节失败路径。
                    raise
                except Exception as e:
                    logger.warning("Embedding indexing failed for chapter %d: %s", chapter_num, e)

                # Update chapter status
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, chapter_num, "completed"
                )

                # Update cumulative stats
                stats["entities"] += len(fact.characters) + len(fact.locations)
                stats["relations"] += len(fact.relationships)
                stats["events"] += len(fact.events)

                # Broadcast chapter done
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": chapter_num,
                    "status": "completed",
                    "world_structure_updated": world_structure_updated,
                })

            except _StaleChapterContent:
                logger.info("丢弃过期事实 novel=%s ch=%s", novel_id, chapter_num)
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, chapter_num, "pending"
                )
                stats["skipped"] = stats.get("skipped", 0) + 1
                await manager.broadcast(novel_id, {
                    "type": "chapter_done", "chapter": chapter_num, "status": "pending",
                })

            except ExtractionError as e:
                elapsed_ms = int(time.time() * 1000) - start_ms
                _chapter_times.append(elapsed_ms)
                self._update_live_timing(novel_id, _chapter_times, _analysis_start_ms, total, chapter_num - chapter_start + 1)
                err_type, err_msg = "parse_error", str(e)[:500]
                logger.error("Extraction failed for chapter %d [%s]: %s", chapter_num, err_type, e)
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, chapter_num, "failed",
                    error_msg=err_msg, error_type=err_type,
                )
                _failed_in_run.append({**chapter, "error_type": err_type})
                _run_errors.append({
                    "chapter": chapter_num, "stage": "extract",
                    "error_type": err_type, "error": err_msg[:200],
                })
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": chapter_num,
                    "status": "failed",
                    "error": err_msg,
                    "error_type": err_type,
                })

            except Exception as e:
                elapsed_ms = int(time.time() * 1000) - start_ms
                _chapter_times.append(elapsed_ms)
                self._update_live_timing(novel_id, _chapter_times, _analysis_start_ms, total, chapter_num - chapter_start + 1)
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
                })
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": chapter_num,
                    "status": "failed",
                    "error": err_msg,
                    "error_type": err_type,
                })

            # Update task progress
            await analysis_task_store.update_task_progress(task_id, chapter_num)

            # Broadcast overall progress
            done_count = chapter_num - chapter_start + 1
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
        if _failed_in_run:
            logger.info("Auto-retrying %d failed chapters", len(_failed_in_run))
            await self._broadcast_stage(novel_id, chapter_end, f"重试 {len(_failed_in_run)} 个失败章节")
            for retry_ch in _failed_in_run:
                # chapter dict comes from get_chapter_content (column: chapter_num);
                # accept both key spellings to avoid KeyError crashing the run loop
                retry_num = retry_ch.get("chapter_number") or retry_ch["chapter_num"]
                # N28.3: content_policy chapters will always be rejected — skip retry
                if retry_ch.get("error_type") in ("content_policy", "embedding_dimension"):
                    logger.info(
                        "Skipping retry for chapter %d: %s (config-level, retry won't help)",
                        retry_num, retry_ch.get("error_type"),
                    )
                    continue
                retry_start = int(time.time() * 1000)
                try:
                    _loc_parents = ws.location_parents if ws else None
                    _loc_tiers = dict(ws.location_tiers) if ws and ws.location_tiers else None
                    ctx = await self.context_builder.build(
                        novel_id, retry_num,
                        location_parents=_loc_parents,
                        location_tiers=_loc_tiers,
                    )
                    fact, usage, _retry_meta = await self.extractor.extract(
                        novel_id=novel_id,
                        chapter_id=retry_num,
                        chapter_text=retry_ch["content"],
                        context_summary=ctx,
                    )
                    if not await _chapter_content_matches(novel_id, retry_num, retry_ch["content"]):
                        logger.info("跳过过期事实重试 novel=%s ch=%s", novel_id, retry_num)
                        await analysis_task_store.update_chapter_analysis_status(
                            novel_id, retry_num, "pending"
                        )
                        continue
                    fact = validator.validate(fact)
                    retry_elapsed = int(time.time() * 1000) - retry_start
                    saved = await chapter_fact_store.insert_chapter_fact(
                        novel_id=novel_id,
                        chapter_id=retry_ch["id"],
                        fact=fact,
                        llm_model=_current_model_name(),
                        extraction_ms=retry_elapsed,
                        input_tokens=usage.prompt_tokens,
                        output_tokens=usage.completion_tokens,
                        cost_usd=0.0,
                        cost_cny=0.0,
                        expected_content=retry_ch["content"],
                    )
                    if not saved:
                        logger.info("重试落库时正文已变 novel=%s ch=%s", novel_id, retry_num)
                        await analysis_task_store.update_chapter_analysis_status(
                            novel_id, retry_num, "pending"
                        )
                        continue
                    await analysis_task_store.update_chapter_analysis_status(
                        novel_id, retry_num, "completed"
                    )
                    stats["entities"] += len(fact.characters) + len(fact.locations)
                    stats["relations"] += len(fact.relationships)
                    stats["events"] += len(fact.events)
                    await manager.broadcast(novel_id, {
                        "type": "chapter_done",
                        "chapter": retry_num,
                        "status": "retry_success",
                    })
                    logger.info("Auto-retry succeeded for chapter %d", retry_num)
                except Exception as e:
                    err_type, err_msg = _classify_error(e)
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
        if _chapter_times:
            timing_summary = {
                "total_ms": int(time.time() * 1000) - _analysis_start_ms,
                "avg_chapter_ms": sum(_chapter_times) // len(_chapter_times),
                "min_chapter_ms": min(_chapter_times),
                "max_chapter_ms": max(_chapter_times),
                "chapters_processed": len(_chapter_times),
                # 失败章节详情：completed_with_errors 时可从任务接口直接看到原因
                "errors": _run_errors,
                "failed_chapters": sorted({e["chapter"] for e in _run_errors}),
            }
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

                from sqlalchemy import select

                from shared.models.analyzer import AnalyzerChapterFact, AnalyzerNovel

                async with async_session() as session:
                    cur = await session.execute(
                        select(AnalyzerChapterFact.fact_json).where(
                            AnalyzerChapterFact.novel_id == novel_id
                        )
                    )
                    fact_rows = cur.fetchall()
                    events, characters, locations = [], set(), set()
                    for r in fact_rows:
                        fact = r[0]  # JSONB 直接是对象
                        if not fact:
                            continue
                        for evt in fact.get("events", []):
                            if evt.get("importance") in ("high", "medium"):
                                events.append(evt.get("summary", ""))
                        for ch in fact.get("characters", []):
                            name = ch.get("name", "")
                            if name:
                                characters.add(name)
                        for loc in fact.get("locations", []):
                            name = loc.get("name", "")
                            if name:
                                locations.add(name)

                    gen = SynopsisGenerator(llm=self.extractor.llm)
                    synopsis = await asyncio.wait_for(gen.generate(
                        title=novel_row["title"],
                        author=novel_row.get("author"),
                        high_importance_events=events,
                        main_characters=sorted(characters)[:20],
                        main_locations=sorted(locations)[:15],
                    ), timeout=120)
                    if synopsis:
                        novel = await session.get(AnalyzerNovel, novel_id)
                        if novel:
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
        remaining_failures = [
            chapter for chapter in await analysis_task_store.get_failed_chapters(novel_id)
            if original_start <= chapter["chapter_num"] <= chapter_end
        ]
        final_status = "completed_with_errors" if remaining_failures else "completed"
        await analysis_task_store.update_task_status(task_id, final_status)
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
