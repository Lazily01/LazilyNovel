"""结果过滤与层审校(由原 spatial_completion_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class PostprocessMixin:
    def _filter_relations(
        self,
        new_relations: list[dict],
        existing: dict,
    ) -> list[dict]:
        """Filter out contradictions and low-confidence results."""
        filtered = []
        existing_directions: dict[tuple[str, str], str] = {}
        for (src, tgt, rtype), rel in existing.items():
            if rtype == "direction":
                existing_directions[(src, tgt)] = rel["value"]

        skipped_malformed = 0
        skipped_low_conf = 0
        skipped_unknown = 0
        skipped_contradiction = 0
        for rel in new_relations:
            # Skip malformed entries
            if not isinstance(rel, dict):
                skipped_malformed += 1
                continue
            if not rel.get("source") or not rel.get("target"):
                skipped_malformed += 1
                continue
            # Normalize: some LLMs use "type" instead of "relation_type"
            if "relation_type" not in rel and "type" in rel:
                rel["relation_type"] = rel["type"]
            # Fix: LLM sometimes puts direction value in relation_type
            _direction_values = {
                "north_of", "south_of", "east_of", "west_of",
                "northeast_of", "northwest_of", "southeast_of", "southwest_of",
            }
            if rel.get("relation_type") in _direction_values:
                rel["value"] = rel["relation_type"]
                rel["relation_type"] = "direction"
            # Fix: LLM sometimes puts distance value in relation_type
            _distance_values = {"adjacent", "near", "far", "contains"}
            if rel.get("relation_type") in _distance_values:
                rel["value"] = rel["relation_type"]
                rel["relation_type"] = "distance"
            if not rel.get("relation_type"):
                skipped_malformed += 1
                continue
            # Skip low confidence
            if rel.get("confidence") == "low":
                skipped_low_conf += 1
                continue
            # Skip unknown/unresolvable
            if rel.get("value") in ("unknown", "无法推断", "无法判断"):
                skipped_unknown += 1
                continue

            src, tgt = rel["source"], rel["target"]

            # Direction contradiction check
            if rel["relation_type"] == "direction":
                opposite = _DIRECTION_OPPOSITES.get(rel["value"])
                # Check if reverse direction already exists
                existing_dir = existing_directions.get((tgt, src))
                if existing_dir and existing_dir == rel["value"]:
                    skipped_contradiction += 1
                    continue  # Contradicts: A→B=north but B→A=north
                if existing_dir == opposite:
                    skipped_contradiction += 1
                    continue  # Redundant: already have the reverse
                # Check self-contradiction within new relations
                existing_new = existing_directions.get((src, tgt))
                if existing_new and existing_new != rel["value"]:
                    skipped_contradiction += 1
                    continue  # Contradicts previous new relation

                existing_directions[(src, tgt)] = rel["value"]

            filtered.append(rel)

        logger.info(
            "Filter stats: %d input → %d passed, %d malformed, %d low_conf, %d unknown, %d contradiction",
            len(new_relations), len(filtered), skipped_malformed, skipped_low_conf,
            skipped_unknown, skipped_contradiction,
        )
        if new_relations and not filtered:
            # Log sample of what was filtered for debugging
            sample = new_relations[:3]
            logger.warning("All relations filtered! Sample: %s", sample)
        return filtered

    def _merge_completed_relations(
        self,
        existing: list[dict],
        new_relations: list[dict],
    ) -> tuple[list[dict], int]:
        """把本次 LLM 结果**并入**已有关系，返回 (合并后的列表, 实际新增条数)。

        为什么必须合并而不是覆盖：`completed_spatial_relations` 有第二个写入者 ——
        层级重建的骨架路径（`world_structure/rebuild.py` 的 skeleton_directions）
        会 **append** 方位锚定到同一字段。此前 `run()` 里用 `=` 整体赋值，而
        赋值来源只含本次 LLM 推断的结果，于是**每跑一次补全就把骨架写入的方位整体丢掉**
        （注释写着 "Persist results"，行为却是丢弃 —— 典型静默丢数据）。

        去重键与骨架路径保持一致：`(source, target, value)`。

        截断：对**合并后的全集**按 confidence 排序取前 MAX_COMPLETED_RELATIONS
        （与合并前同一策略，只是作用域从「本次结果」扩到「全量」）。
        """
        merged: list[dict] = list(existing)
        seen: set[tuple[str, str, str]] = {
            (r.get("source", ""), r.get("target", ""), r.get("value", "")) for r in merged
        }
        for r in new_relations:
            item = {
                "source": r.get("source", ""),
                "target": r.get("target", ""),
                "relation_type": r.get("relation_type", ""),
                "value": r.get("value", ""),
                "confidence": r.get("confidence", "medium"),
                "evidence_chapters": r.get("evidence_chapters", []),
            }
            key = (item["source"], item["target"], item["value"])
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)

        added = len(merged) - len(existing)

        if len(merged) > MAX_COMPLETED_RELATIONS:
            conf_rank = {"high": 3, "medium": 2, "low": 1}
            merged.sort(key=lambda x: conf_rank.get(x.get("confidence", "medium"), 0), reverse=True)
            merged = merged[:MAX_COMPLETED_RELATIONS]

        return merged, added

    def _find_unassigned_locations(self, ws, loc_context: dict) -> list[str]:
        """Find locations still on overworld that might belong to a different layer."""
        unassigned = []
        for loc_name in loc_context["locations"]:
            layer = ws.location_layer_map.get(loc_name, "overworld")
            if layer == "overworld":
                # Check if parent is on a non-overworld layer
                parent = ws.location_parents.get(loc_name)
                if parent and ws.location_layer_map.get(parent, "overworld") != "overworld":
                    unassigned.append(loc_name)
        return unassigned

    async def _review_layers(
        self,
        unassigned: list[str],
        loc_context: dict,
        emit,
    ) -> dict[str, str]:
        """LLM review of layer assignments for ambiguous locations."""
        if not unassigned:
            return {}

        llm = get_llm_client()
        budget = get_budget()

        # Build location list with descriptions
        loc_lines = []
        for name in unassigned[:50]:  # Cap to prevent huge prompts
            descs = loc_context["loc_descriptions"].get(name, [])
            desc = descs[0][:100] if descs else "（无描述）"
            loc_lines.append(f"- {name}: {desc}")

        prompt = (
            "以下地点目前被分配在主世界(overworld)层，但它们的父级地点在其他层。\n"
            "请判断这些地点应该属于哪个层：\n\n"
            + "\n".join(loc_lines)
            + "\n\n层选项：overworld（地表主世界）、celestial（天界/天空）、"
            "underworld（冥界/地下）、underwater（海底/龙宫）、pocket（秘境/副本）\n\n"
            "默认原则：除非有明确叙事证据，否则保持 overworld。"
        )

        try:
            result, _usage = await llm.generate(
                system="你是一个小说世界观分析专家。请严格按照 JSON 格式输出。",
                prompt=prompt,
                format=_LAYER_REVIEW_SCHEMA,
                temperature=0.1,
                max_tokens=2048,
                timeout=budget.hierarchy_timeout,
            )

            if isinstance(result, str):
                result = json.loads(result)

            changes: dict[str, str] = {}
            for assignment in result.get("assignments", []):
                if assignment["confidence"] in ("high", "medium"):
                    new_layer = assignment["layer"]
                    if new_layer != "overworld":
                        changes[assignment["location"]] = new_layer

            logger.info("Layer review: %d changes from %d candidates", len(changes), len(unassigned))
            return changes
        except Exception:
            logger.warning("Layer review LLM failed, skipping", exc_info=True)
            await emit("layers", "层审校 LLM 失败，跳过")
            return {}
