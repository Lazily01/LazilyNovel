"""Hierarchy rebuild (SSE) route implementation.

The original 547-line event_stream generator is split into five sequential
stage generators sharing a _RebuildState context. Pure refactor: SSE events,
ordering, and control flow are unchanged.
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from shared.exceptions import NotFound
from fastapi.responses import StreamingResponse

from src.db import novel_store, world_structure_store, world_structure_override_store

from .helpers import _compute_hierarchy_diff, _count_roots, _redetect_genre, _sse

logger = logging.getLogger("src.api.routes.world_structure")


@dataclass
class _RebuildState:
    """SSE 重建流程各阶段共享的可变状态(原为 event_stream 的局部变量)。"""

    novel_id: str
    novel: dict
    ws: Any
    agent: Any
    scene_analysis: dict = field(default_factory=dict)
    scene_analysis_used: bool = False
    llm_review_used: bool = False
    skeleton_synonyms: list = field(default_factory=list)
    new_parents: dict = field(default_factory=dict)
    new_tiers: dict = field(default_factory=dict)
    resolved_parents: dict = field(default_factory=dict)


def _guard_realistic_preview(ctx: _RebuildState) -> tuple[int, int]:
    """Reject unsafe hierarchy mutations for realistic/unknown novels.

    Co-occurrence is useful for finding candidates, but it does not prove
    containment.  For a story without an explicit world root, LLM refinement
    may therefore validate absurd lateral edges (for example 医院 → 五星桥).
    Keep the deterministic resolver result and, when the main LLM review did
    not produce usable votes, preserve existing edges instead of deleting them.
    """
    if ctx.ws.novel_genre_hint in ("fantasy", "wuxia", "historical"):
        return 0, 0
    if any(tier == "world" for tier in ctx.new_tiers.values()):
        return 0, 0

    rejected = 0
    restored = 0
    known = set(ctx.new_tiers)

    # LLM reflection/validation is advisory.  A new lateral edge needs to have
    # survived the deterministic resolver; name containment is the one safe
    # exception we can establish without manuscript interpretation.
    for child, parent in list(ctx.new_parents.items()):
        resolved_parent = ctx.resolved_parents.get(child)
        if (
            (parent == resolved_parent and parent in known)
            or (parent in known and child.startswith(parent))
        ):
            continue
        if resolved_parent in known:
            ctx.new_parents[child] = resolved_parent
        else:
            del ctx.new_parents[child]
        rejected += 1

    # If the main review yielded no usable votes, deletion is not sufficiently
    # supported.  Existing valid edges remain the safer baseline for preview.
    if not ctx.llm_review_used:
        for child, parent in list(ctx.new_parents.items()):
            if child not in ctx.ws.location_parents and not child.startswith(parent):
                del ctx.new_parents[child]
                rejected += 1
        for child, parent in ctx.ws.location_parents.items():
            if child not in known or parent not in known:
                continue
            if ctx.new_parents.get(child) != parent:
                ctx.new_parents[child] = parent
                restored += 1

    return rejected, restored


async def _stage_init(ctx: _RebuildState) -> AsyncIterator[str]:
    """0-0.7: 类型重检测、过时层级修正、世界层级重检。"""
    novel_id = ctx.novel_id
    ws = ctx.ws
    agent = ctx.agent

    yield _sse("init", "正在重新检测小说类型...")

    # Re-detect genre from chapter texts
    await _redetect_genre(novel_id, agent)

    # Load user overrides so they take precedence
    overrides = await world_structure_override_store.load_overrides(novel_id)
    for ov in overrides:
        agent._overridden_keys.add((ov["override_type"], ov["override_key"]))

    # 0.5. Re-classify stale tiers using current (fixed) classification logic
    # Fixes locations that got "city" tier from old Layer 4 fallback
    retier_count = 0
    for loc_name in list(ws.location_tiers.keys()):
        if ("location_tier", loc_name) in agent._overridden_keys:
            continue
        parent = ws.location_parents.get(loc_name)
        level = 1 if parent else 0
        new_tier = agent._classify_tier(loc_name, "", parent, level)
        old_tier = ws.location_tiers[loc_name]
        if new_tier != old_tier:
            ws.location_tiers[loc_name] = new_tier
            retier_count += 1
    if retier_count:
        yield _sse("init", f"修正 {retier_count} 个过时的层级分类")

    # 0.7. Re-detect layers (realm/instance assignment)
    # Clears stale instance_* layers and re-runs detection with current keywords
    yield _sse("init", "正在重新检测世界层级...")
    from src.services.world_structure_agent import (
        _INSTANCE_NAME_KEYWORDS,
        _INSTANCE_TYPE_KEYWORDS as _itk,
    )
    # Remove stale instance_* layers and their assignments
    stale_instance_ids = {
        layer.layer_id for layer in ws.layers
        if layer.layer_id.startswith("instance_")
    }
    if stale_instance_ids:
        ws.layers = [layer for layer in ws.layers if layer.layer_id not in stale_instance_ids]
        for loc_name, lid in list(ws.location_layer_map.items()):
            if lid in stale_instance_ids:
                ws.location_layer_map[loc_name] = "overworld"

    # Re-run layer detection on all known locations
    layer_reassign_count = 0
    all_loc_names = set(ws.location_tiers.keys())
    # Build a simple type lookup from the latest chapter_facts
    loc_types: dict[str, str] = {}
    try:
        from src.db import chapter_fact_store as _cfs
        all_facts = await _cfs.get_all_chapter_facts(novel_id)
        for _f in all_facts:
            for _loc in _f.get("locations", []):
                _ln = _loc.get("name", "")
                if _ln and _ln not in loc_types:
                    loc_types[_ln] = _loc.get("type", "")
    except Exception:
        # 静默吞掉会让图层判定悄悄退化成「只靠名字关键词」——不报错，但结果变差。
        # 至少留一条 warning，别让退化无声无息（本项目高发「静默失效」）。
        logger.warning(
            "重建：读取 chapter_facts 构建地点类型表失败，图层判定将退回关键词检测（novel=%s）",
            novel_id, exc_info=True,
        )

    for loc_name in all_loc_names:
        if ("location_layer", loc_name) in agent._overridden_keys:
            continue
        loc_type = loc_types.get(loc_name, "")
        new_layer = agent._detect_layer(loc_name, loc_type)
        if new_layer:
            agent._ensure_layer_exists(new_layer)
            old_layer = ws.location_layer_map.get(loc_name, "overworld")
            if old_layer != new_layer:
                ws.location_layer_map[loc_name] = new_layer
                layer_reassign_count += 1
        elif ws.location_layer_map.get(loc_name) != "overworld":
            # Check instance keywords
            is_instance = (
                agent._is_instance_detection_enabled()
                and (
                    any(kw in loc_name for kw in _INSTANCE_NAME_KEYWORDS)
                    or any(kw in loc_type for kw in _itk)
                )
            )
            if is_instance:
                from src.models.world_structure import MapLayer, LayerType
                _pk_id = "pockets"
                if not agent._has_layer(_pk_id):
                    ws.layers.append(MapLayer(
                        layer_id=_pk_id, name="副本/秘境",
                        layer_type=LayerType.pocket,
                        description="秘境、禁地、洞天、幻境等独立空间",
                    ))
                ws.location_layer_map[loc_name] = _pk_id
                layer_reassign_count += 1
            else:
                # Reset non-matching to overworld
                old_layer = ws.location_layer_map.get(loc_name)
                if old_layer and old_layer != "overworld":
                    ws.location_layer_map[loc_name] = "overworld"
                    layer_reassign_count += 1

    if layer_reassign_count or stale_instance_ids:
        yield _sse("init", f"层级重检: 清理 {len(stale_instance_ids)} 个旧副本, 重新分配 {layer_reassign_count} 个地点")


async def _stage_signals(ctx: _RebuildState) -> AsyncIterator[str]:
    """1-3.5: 投票重建、别名归一、宏观骨架、场景分析、LLM 审查、并列票检测。"""
    novel_id = ctx.novel_id
    ws = ctx.ws
    agent = ctx.agent

    # 1. Rebuild parent votes
    yield _sse("votes", "正在从章节事实重建投票数据...")
    agent._parent_votes = await agent._rebuild_parent_votes()

    # Report frequency stats
    _freq = agent._location_frequencies
    _n_core = sum(1 for c in _freq.values() if c >= 10)
    _n_regular = sum(1 for c in _freq.values() if 3 <= c <= 9)
    _n_micro = sum(1 for c in _freq.values() if c <= 2)
    yield _sse("votes", f"频率分级: {_n_core} 核心(≥10) + {_n_regular} 常规(3-9) + {_n_micro} 微观(≤2)")

    # 1.1 Location alias normalization (Story 2.3)
    alias_merge_map = agent.normalize_location_aliases(agent._parent_votes)
    if alias_merge_map:
        yield _sse("votes", f"合并 {len(alias_merge_map)} 组地点名变体（如{'、'.join(f'{k}→{v}' for k, v in list(alias_merge_map.items())[:3])}）")

    # 1.5 Macro-skeleton generation
    yield _sse("skeleton", "正在生成宏观地理骨架...")
    skeleton_synonyms: list[tuple[str, str]] = []
    skeleton_directions: list[dict] = []
    try:
        import asyncio as _asyncio_skel
        from src.services.macro_skeleton_generator import MacroSkeletonGenerator
        skel_gen = MacroSkeletonGenerator()
        skeleton_votes, skeleton_synonyms, skeleton_directions = await _asyncio_skel.wait_for(
            skel_gen.generate(
                novel_title=ctx.novel.get("title", ""),
                novel_genre_hint=ws.novel_genre_hint,
                location_tiers=ws.location_tiers,
                current_parents=ws.location_parents,
                location_frequencies=agent._location_frequencies,
            ),
            timeout=500.0,  # v0.67.2: 300→500s for phased classification (multiple LLM calls)
        )
        parts = []
        if skeleton_votes:
            agent.inject_external_votes(skeleton_votes)
            parts.append(f"{len(skeleton_votes)} 个地点获得锚定")
        if skeleton_synonyms:
            parts.append(f"{len(skeleton_synonyms)} 组同义合并")
        if skeleton_directions:
            existing_keys = {
                (r["source"], r["target"], r.get("value", ""))
                for r in ws.completed_spatial_relations
            }
            for d in skeleton_directions:
                key = (d["source"], d["target"], d["value"])
                if key not in existing_keys:
                    ws.completed_spatial_relations.append(d)
            parts.append(f"{len(skeleton_directions)} 组方位锚定")
        if parts:
            # Cache successful skeleton for reuse on future timeouts
            ws.cached_skeleton = {
                "votes": {k: dict(v) for k, v in skeleton_votes.items()} if skeleton_votes else {},
                "synonyms": skeleton_synonyms,
                "directions": skeleton_directions,
            }
            # Persist cache immediately so future timeouts can reuse
            await world_structure_store.save(novel_id, ws)
            yield _sse("skeleton", f"骨架生成完成，{'，'.join(parts)}")
        else:
            # No continent/kingdom work was needed.  This is a valid no-op for
            # realistic stories, not an LLM failure.
            yield _sse("skeleton", "当前地点无需宏观地理骨架，已跳过")
    except (_asyncio_skel.TimeoutError, Exception) as _skel_err:
        is_timeout = isinstance(_skel_err, _asyncio_skel.TimeoutError)
        # v0.63.0: Reuse cached skeleton on timeout/failure
        if ws.cached_skeleton and ws.cached_skeleton.get("votes"):
            cached = ws.cached_skeleton
            cached_votes_raw = cached["votes"]
            # Rebuild Counter objects from cached dict
            skeleton_votes_cached: dict[str, Counter] = {}
            for k, v in cached_votes_raw.items():
                skeleton_votes_cached[k] = Counter(v)
            if skeleton_votes_cached:
                agent.inject_external_votes(skeleton_votes_cached)
            skeleton_synonyms = cached.get("synonyms", [])
            skeleton_directions = cached.get("directions", [])
            if skeleton_directions:
                existing_keys = {
                    (r["source"], r["target"], r.get("value", ""))
                    for r in ws.completed_spatial_relations
                }
                for d in skeleton_directions:
                    key = (d["source"], d["target"], d["value"])
                    if key not in existing_keys:
                        ws.completed_spatial_relations.append(d)
            label = "超时" if is_timeout else "失败"
            yield _sse("skeleton", f"骨架生成{label}，使用缓存骨架（{len(cached_votes_raw)} 个锚定）")
            logger.info(
                "Skeleton %s, using cached skeleton (%d votes) for %s",
                "timed out" if is_timeout else "failed",
                len(cached_votes_raw), novel_id,
            )
        else:
            if is_timeout:
                logger.warning("Macro skeleton generation timed out for %s (no cache)", novel_id)
                yield _sse("skeleton", "骨架生成超时，无缓存可用")
            else:
                logger.warning("Macro skeleton generation failed for %s (no cache)", novel_id, exc_info=True)
                yield _sse("skeleton", "骨架生成失败，无缓存可用")

    ctx.skeleton_synonyms = skeleton_synonyms

    # 2. Scene transition analysis
    scene_analysis_used = False
    scene_analysis: dict = {}
    try:
        from src.db import chapter_fact_store
        all_scenes = await chapter_fact_store.get_all_scenes(novel_id)
        if all_scenes:
            yield _sse("scene", f"正在分析场景转换 ({len(all_scenes)} 个场景)...")
            from src.services.scene_transition_analyzer import SceneTransitionAnalyzer
            analyzer = SceneTransitionAnalyzer()
            scene_votes, scene_analysis = analyzer.analyze(all_scenes)
            if scene_votes:
                agent.inject_external_votes(scene_votes)
                scene_analysis_used = True
            # Propagate parent votes within sibling groups
            if scene_analysis.get("sibling_groups"):
                agent.propagate_sibling_parents(scene_analysis["sibling_groups"])
        else:
            yield _sse("scene", "无场景数据，跳过场景分析")
    except Exception:
        logger.warning("Scene transition analysis failed for %s", novel_id, exc_info=True)
        yield _sse("scene", "场景分析失败，已跳过")

    ctx.scene_analysis = scene_analysis
    ctx.scene_analysis_used = scene_analysis_used

    # 3. LLM hierarchy review (only if orphan roots >= 3)
    llm_review_used = False
    temp_parents = agent._resolve_parents()
    temp_root_count, _ = _count_roots(temp_parents)
    if temp_root_count >= 3:
        from src.db import main_app_bridge
        ep = main_app_bridge.fetch_active_text_endpoint_sync()
        model_name = ep.get("model") if ep else None
        provider_label = ("Cloud" if (ep and "11434" not in (ep.get("base_url") or "")) else "Ollama")
        yield _sse(
            "llm",
            f"正在调用 LLM 审查层级 ({provider_label}: {model_name})...",
            model=model_name,
            provider=provider_label,
        )
        try:
            import asyncio as _asyncio_review
            from src.services.location_hierarchy_reviewer import LocationHierarchyReviewer
            reviewer = LocationHierarchyReviewer()
            review_votes = await _asyncio_review.wait_for(
                reviewer.review(
                    ws.location_tiers,
                    temp_parents,
                    ctx.scene_analysis,
                    ws.novel_genre_hint,
                ),
                timeout=360.0,  # reasoning fallback may retry once with a larger budget
            )
            if review_votes:
                agent.inject_external_votes(review_votes)
                llm_review_used = True
                yield _sse("llm", f"LLM 审查完成，获得 {len(review_votes)} 条建议")
            else:
                yield _sse("llm", "LLM 审查完成，无新建议")
        except _asyncio_review.TimeoutError:
            logger.warning("LLM hierarchy review timed out for %s", novel_id)
            yield _sse("llm", "LLM 审查超时(>90s)，使用纯算法结果")
        except Exception:
            logger.warning("LLM hierarchy review failed for %s", novel_id, exc_info=True)
            yield _sse("llm", "LLM 审查失败，使用纯算法结果")
    else:
        yield _sse("llm", f"根节点仅 {temp_root_count} 个，跳过 LLM 审查")

    ctx.llm_review_used = llm_review_used

    # 3.5 Close-vote detection (Story 3.1 FR9) — feed into suspicious pairs
    _close_vote_pairs = 0
    for child, counter in agent._parent_votes.items():
        if len(counter) >= 2:
            top2 = counter.most_common(2)
            first_votes = top2[0][1]
            second_votes = top2[1][1]
            if first_votes > 0 and second_votes / first_votes > 0.8:
                agent._suspicious_pairs.append({
                    "child": child,
                    "parent": top2[0][0],
                    "reasons": ["close_votes"],
                    "child_tier": ws.location_tiers.get(child, "unknown"),
                    "parent_tier": ws.location_tiers.get(top2[0][0], "unknown"),
                    "alternative_parent": top2[1][0],
                })
                _close_vote_pairs += 1
    if _close_vote_pairs:
        yield _sse("votes", f"检测到 {_close_vote_pairs} 对并列票地点，将交由 LLM 裁决")


async def _stage_resolve(ctx: _RebuildState) -> AsyncIterator[str]:
    """4-4.1b: 最终解析、consolidate、传递性校验、大洲保护。"""
    ws = ctx.ws
    agent = ctx.agent

    # 4. Final resolution
    yield _sse("consolidate", "正在合并与优化层级结构...")
    new_parents = agent._resolve_parents()

    from src.services.hierarchy_consolidator import consolidate_hierarchy
    new_parents, new_tiers = consolidate_hierarchy(
        new_parents,
        dict(ws.location_tiers),
        novel_genre_hint=ws.novel_genre_hint,
        parent_votes=agent._parent_votes,
        saved_parents=dict(ws.location_parents),
        synonym_pairs=ctx.skeleton_synonyms,
    )

    # 4.1a. Transitivity check (Story 2.1)
    from src.services.world_structure_agent import WorldStructureAgent as _WSA
    transitivity_violations = _WSA._check_transitivity(new_parents)
    if transitivity_violations:
        fixed = _WSA.fix_transitivity_violations(new_parents, transitivity_violations)
        yield _sse("transitivity_check", f"传递性校验：检测到 {len(transitivity_violations)} 处违背，修复 {fixed} 处")
        # Feed violations into suspicious pairs for LLM reflection
        for ancestor, descendant in transitivity_violations:
            agent._suspicious_pairs.append({
                "child": descendant, "parent": ancestor,
                "reasons": ["transitivity_violation"],
                "child_tier": new_tiers.get(descendant, "unknown"),
                "parent_tier": new_tiers.get(ancestor, "unknown"),
            })
    else:
        yield _sse("transitivity_check", "传递性校验：层级链一致，无违背")

    # 4.1b. Continent protection: continents must be direct children of uber_root
    _uber = None
    for loc, tier in new_tiers.items():
        if tier == "world":
            _uber = loc
            break
    if _uber:
        _fixed_continents = 0
        for loc, tier in new_tiers.items():
            if tier == "continent" and new_parents.get(loc) not in (_uber, None):
                logger.info("Continent protection: %s parent %s → %s",
                            loc, new_parents.get(loc), _uber)
                new_parents[loc] = _uber
                _fixed_continents += 1
        if _fixed_continents:
            yield _sse("consolidate",
                       f"修正 {_fixed_continents} 个大洲归属（大洲必须是顶级子节点）")

    ctx.new_parents = new_parents
    ctx.new_tiers = new_tiers
    ctx.resolved_parents = dict(new_parents)


async def _stage_refine(ctx: _RebuildState) -> AsyncIterator[str]:
    """4.2-4.95: LLM 反思、层级验证、幻影父节点清理、最终环检测。"""
    novel_id = ctx.novel_id
    novel = ctx.novel
    ws = ctx.ws
    agent = ctx.agent
    new_parents = ctx.new_parents
    new_tiers = ctx.new_tiers

    # 4.2. LLM Reflection on suspicious parent-child pairs
    try:
        import asyncio as _asyncio_reflect
        from src.services.location_hierarchy_reviewer import LocationHierarchyReviewer as _ReflReviewer
        suspicious = agent._suspicious_pairs
        if suspicious:
            yield _sse("reflection", f"LLM 反思验证 {len(suspicious)} 对可疑关系...")
            _reflect_reviewer = _ReflReviewer()
            reflections = await _asyncio_reflect.wait_for(
                _reflect_reviewer.reflect_suspicious(
                    novel.get("title", ""), suspicious,
                ),
                timeout=180.0,  # v0.67: 60→180s
            )
            reflection_applied = 0
            for r in reflections:
                child = r.get("child", "")
                parent = r.get("parent", "")
                verdict = r.get("verdict", "")
                if not child or not parent:
                    continue
                if verdict in ("correct", "uncertain", ""):
                    continue  # Story 3.2: uncertain = no action
                if verdict == "sibling":
                    from src.services.world_structure_agent import _find_common_parent
                    known_locs = set(new_tiers.keys())
                    common = _find_common_parent(
                        child, parent, agent._parent_votes, known_locs,
                    )
                    if common:
                        new_parents[child] = common
                        new_parents[parent] = common
                        reflection_applied += 1
                        logger.info(
                            "Reflection sibling: %s ↔ %s → common parent %s",
                            child, parent, common,
                        )
                elif verdict == "reverse":
                    if child in new_parents:
                        new_parents[parent] = new_parents[child]  # B gets A's old parent
                        del new_parents[child]  # A becomes root
                        reflection_applied += 1
                        logger.info(
                            "Reflection reverse: %s → %s (was %s → %s)",
                            parent, child, child, parent,
                        )
            yield _sse(
                "reflection",
                f"反思完成：{len(reflections)} 条建议，{reflection_applied} 条应用",
            )
        else:
            yield _sse("reflection", "无可疑关系，跳过反思")
    except _asyncio_reflect.TimeoutError:
        logger.warning("LLM reflection timed out for %s", novel_id)
        yield _sse("reflection", "LLM 反思超时，已跳过")
    except Exception:
        logger.warning("LLM reflection failed for %s", novel_id, exc_info=True)
        yield _sse("reflection", "LLM 反思失败，已跳过")

    # 4.5. LLM hierarchy validation (post-consolidation)
    try:
        import asyncio as _asyncio
        from src.services.location_hierarchy_reviewer import LocationHierarchyReviewer
        yield _sse("validate", "正在进行 LLM 层级合理性验证...")
        _val_reviewer = LocationHierarchyReviewer()
        corrections = await _asyncio.wait_for(
            _val_reviewer.validate_hierarchy(
                new_parents, new_tiers, ws.novel_genre_hint,
            ),
            timeout=180.0,  # v0.67: 60→180s
        )
        if corrections:
            for corr in corrections:
                new_parents[corr["child"]] = corr["correct_parent"]
            yield _sse("validate", f"LLM 验证修正 {len(corrections)} 处")
        else:
            yield _sse("validate", "LLM 验证完成，层级结构合理")
    except _asyncio.TimeoutError:
        logger.warning("LLM hierarchy validation timed out for %s", novel_id)
        yield _sse("validate", "LLM 层级验证超时，已跳过")
    except Exception:
        logger.warning("LLM hierarchy validation failed for %s", novel_id, exc_info=True)
        yield _sse("validate", "LLM 层级验证失败，已跳过")

    # 4.9. Clean phantom parents — parent values that don't exist as known locations
    # (e.g., "薛姨妈室、里间" which is in location_parents but not location_tiers)
    _uber_root = agent._find_uber_root(new_parents) if new_parents else None
    phantom_cleaned = 0
    for _child, _parent in list(new_parents.items()):
        if _parent not in new_tiers and _parent != _uber_root:
            del new_parents[_child]
            phantom_cleaned += 1
    if phantom_cleaned:
        logger.info("Cleaned %d phantom parent entries", phantom_cleaned)
        yield _sse("validate", f"清理 {phantom_cleaned} 个幻影父节点")

    # 4.95. Final cycle detection — catch cycles introduced by reflection/validation
    _final_cycles = agent._detect_and_break_cycles(new_parents)
    if _final_cycles:
        logger.warning("Final cycle sweep broke %d cycles after LLM mutations", _final_cycles)
        yield _sse("validate", f"最终检查：修复 {_final_cycles} 个循环依赖")


async def _stage_finish(ctx: _RebuildState) -> AsyncIterator[str]:
    """5: 计算 diff、安全降级、汇总并发出 done 事件。"""
    novel_id = ctx.novel_id
    ws = ctx.ws
    agent = ctx.agent
    new_parents = ctx.new_parents
    new_tiers = ctx.new_tiers

    rejected, restored = _guard_realistic_preview(ctx)
    if rejected or restored:
        # Restoring a saved edge can theoretically recreate a legacy cycle, so
        # run the existing deterministic cycle breaker once more before diffing.
        cycles = agent._detect_and_break_cycles(new_parents)
        logger.info(
            "Realistic preview guard: rejected %d LLM mutations, restored %d saved edges, "
            "broke %d cycles",
            rejected, restored, cycles,
        )
        yield _sse(
            "validate",
            f"现实题材安全检查：拦截 {rejected} 项低证据修改，保留 {restored} 项已有关系",
        )

    # 5. Compute diff (use new_tiers as known location set for validation)
    old_parents = dict(ws.location_parents)
    known_locations = set(new_tiers.keys())
    changes = _compute_hierarchy_diff(old_parents, new_parents, known_locations)

    # v0.63.0 Safety: downgrade lateral "changed" auto_select when LLM review
    # is unavailable. Even when skeleton succeeded, lateral moves (between
    # non-uber_root parents) are risky without LLM validation.
    if not ctx.llm_review_used:
        _uber_for_safety = agent._find_uber_root(new_parents) if new_parents else None
        downgraded = 0
        for c in changes:
            if c["change_type"] == "changed" and c["auto_select"]:
                old_p = c.get("old_parent", "")
                new_p = c.get("new_parent", "")
                # Allow: moves FROM uber_root to a specific parent (consolidate/skeleton rescue)
                if old_p == _uber_for_safety and new_p != _uber_for_safety:
                    continue
                # Allow: moves FROM None/missing to a parent (orphan adoption)
                if not old_p:
                    continue
                # v0.67.1: Do NOT auto-approve moves TO uber_root.
                # Previously allowed as "cleanup", but this flattens the
                # hierarchy when LLM review fails — locations get pulled
                # from specific parents to uber_root, destroying depth.
                c["auto_select"] = False
                c["reason"] = "LLM审查未成功，横向修改需人工确认"
                downgraded += 1
        if downgraded:
            logger.info(
                "Safety downgrade: %d lateral 'changed' auto_select → false (no LLM review)",
                downgraded,
            )
            yield _sse("consolidate", f"安全保护：{downgraded} 项横向修改降级为手动确认（LLM审查未生效）")

    old_root_count, _ = _count_roots(old_parents)
    new_root_count, _ = _count_roots(new_parents)

    added = sum(1 for c in changes if c["change_type"] == "added")
    changed = sum(1 for c in changes if c["change_type"] == "changed")
    removed = sum(1 for c in changes if c["change_type"] == "removed")

    logger.info(
        "Hierarchy rebuild preview for %s: %d changes (added=%d changed=%d removed=%d), "
        "roots %d→%d, scene=%s, llm=%s",
        novel_id, len(changes), added, changed, removed,
        old_root_count, new_root_count, ctx.scene_analysis_used, ctx.llm_review_used,
    )

    result = {
        "changes": changes,
        "location_tiers": new_tiers,
        "summary": {
            "added": added,
            "changed": changed,
            "removed": removed,
            "total": len(changes),
            "old_root_count": old_root_count,
            "new_root_count": new_root_count,
            "scene_analysis_used": ctx.scene_analysis_used,
            "llm_review_used": ctx.llm_review_used,
        },
    }
    yield _sse("done", "重建完成", result=result)


async def rebuild_hierarchy(novel_id: str):
    """Preview hierarchy rebuild with SSE progress streaming.

    Integrates SceneTransitionAnalyzer and LocationHierarchyReviewer for
    improved hierarchy quality. Streams progress events, then returns a
    diff for user confirmation as the final 'done' event.
    """
    # Validate upfront (before entering the generator) so errors return proper HTTP status
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    ws = await world_structure_store.load(novel_id)
    if not ws:
        raise NotFound("WorldStructure 不存在，请先分析小说")

    async def event_stream():
        try:
            from src.services.world_structure_agent import WorldStructureAgent

            agent = WorldStructureAgent(novel_id)
            agent.structure = ws
            ctx = _RebuildState(novel_id=novel_id, novel=novel, ws=ws, agent=agent)

            async for ev in _stage_init(ctx):
                yield ev
            async for ev in _stage_signals(ctx):
                yield ev
            async for ev in _stage_resolve(ctx):
                yield ev
            async for ev in _stage_refine(ctx):
                yield ev
            async for ev in _stage_finish(ctx):
                yield ev
        except Exception as e:
            logger.error("Hierarchy rebuild failed for %s", novel_id, exc_info=True)
            yield _sse("error", f"重建失败: {str(e)[:200]}")

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
