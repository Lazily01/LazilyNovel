from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import os
from src.models.entity_dict import EntityDictEntry
class LlmMixin:
    async def _classify_with_llm(
        self, candidates: list[EntityDictEntry]
    ) -> list[EntityDictEntry]:
        """Phase 2: Use LLM to classify candidates and identify aliases."""
        from src.extraction.prescan_prompts import build_classification_prompt
        from src.infra.llm_client import LLMOutputTruncatedError, get_llm_client

        if not candidates:
            return candidates

        llm = get_llm_client()
        merged_entities: list[dict] = []
        merged_groups: list[list[str]] = []
        merged_rejected: list[str] = []
        raw_genre: str | None = None
        sent_names: set[str] = set()

        # 覆盖前 240 个高频候选（分批 ≤120，截断退避到 80），避免 121+ 候选绕过审核直接写进词典
        offset = 0
        cap = min(len(candidates), 240)
        while offset < cap:
            batch_result = None
            batch_size = 0
            for max_cand, budget_tok in ((120, 12288), (80, 16384)):
                chunk = candidates[offset:offset + max_cand]
                if not chunk:
                    break
                system_prompt, user_prompt = build_classification_prompt(chunk, max_candidates=len(chunk))
                try:
                    batch_result, _usage = await llm.generate(
                        system=system_prompt,
                        prompt=user_prompt,
                        format={"type": "object"},
                        # env override for multi-seed / temperature-sensitivity experiments
                        temperature=float(os.environ.get("LLM_EXTRACTION_TEMPERATURE", "0.1")),
                        max_tokens=budget_tok,
                        timeout=180,
                    )
                    batch_size = len(chunk)
                    sent_names.update(c.name for c in chunk)
                    break
                except LLMOutputTruncatedError:
                    if max_cand == 80:
                        raise
            if batch_size == 0:
                break
            offset += batch_size
            if isinstance(batch_result, str):
                import json
                batch_result = json.loads(batch_result)
            if isinstance(batch_result, dict):
                if not raw_genre and batch_result.get("genre_hint"):
                    raw_genre = batch_result.get("genre_hint")
                merged_entities.extend(batch_result.get("entities") or [])
                merged_groups.extend(batch_result.get("alias_groups") or [])
                merged_rejected.extend(batch_result.get("rejected") or [])

        from src.extraction.genre import normalize_genre_hint

        self._detected_genre_hint = normalize_genre_hint(raw_genre)

        combined = {
            "genre_hint": raw_genre or "",
            "entities": merged_entities,
            "alias_groups": merged_groups,
            "rejected": merged_rejected,
        }
        return self._merge_llm_results(candidates, combined, sent_names=sent_names)

    def _merge_llm_results(
        self,
        candidates: list[EntityDictEntry],
        llm_result: dict,
        *,
        sent_names: set[str] | None = None,
    ) -> list[EntityDictEntry]:
        """Merge LLM classification results back into candidates."""
        from src.services.name_authority import _COMMON_SURNAMES_FOR_MS, is_nickname_or_title

        # Build lookup by name
        by_name: dict[str, EntityDictEntry] = {c.name: c for c in candidates}

        # Update entity types from LLM
        _VALID_TYPES = {"person", "location", "item", "org", "concept", "unknown"}
        _VALID_CONFIDENCE = {"high", "medium", "low"}
        confirmed_names: set[str] = set()
        for entity in llm_result.get("entities", []):
            name = entity.get("name", "") if isinstance(entity, dict) else ""
            if name in by_name:
                raw_type = entity.get("type")
                # 白名单校验：LLM 可能返回对象/非法值，非法则忽略（避免写库失败）
                if isinstance(raw_type, str) and raw_type in _VALID_TYPES:
                    by_name[name].entity_type = raw_type
                    if raw_type != "unknown":
                        confirmed_names.add(name)
                raw_conf = entity.get("confidence")
                if isinstance(raw_conf, str) and raw_conf in _VALID_CONFIDENCE:
                    by_name[name].confidence = raw_conf

        # Process alias groups — only include names that actually exist
        # in the candidate list. Promote formal 姓+名 (许一乐) over its 2-char
        # given name (一乐) when present in the same person alias group so
        # dict primary matches formal full names instead of splitting siblings.
        collapsed_short_dups: set[str] = set()
        alias_group_members: set[str] = set()
        for group in llm_result.get("alias_groups", []):
            if not isinstance(group, list) or len(group) < 2:
                continue
            valid_group = [n for n in group if n in by_name]
            if len(valid_group) < 2:
                continue
            alias_group_members.update(valid_group)
            group_set = set(valid_group)
            promoted_primary: str | None = None
            for cand in valid_group:
                if (
                    len(cand) == 3
                    and cand[0] in _COMMON_SURNAMES_FOR_MS
                    and cand[1:] in group_set
                    and not is_nickname_or_title(cand)
                    and by_name[cand].frequency * 10 > by_name[cand[1:]].frequency
                ):
                    promoted_primary = cand
                    break
                if (
                    "·" in cand
                    and not is_nickname_or_title(cand)
                    and cand.split("·", 1)[0] in group_set
                    and by_name[cand].frequency * 10 > by_name[cand.split("·", 1)[0]].frequency
                ):
                    promoted_primary = cand
                    break
            if promoted_primary:
                short_name = (
                    promoted_primary.split("·", 1)[0]
                    if "·" in promoted_primary
                    else promoted_primary[1:]
                )
                by_name[promoted_primary].frequency = max(
                    by_name[promoted_primary].frequency, by_name[short_name].frequency,
                )
                by_name[promoted_primary].aliases = [n for n in valid_group if n != promoted_primary]
                collapsed_short_dups.add(short_name)
                continue
            for name in valid_group:
                others = [n for n in valid_group if n != name]
                by_name[name].aliases = others

        # Remove rejected words, collapsed short surname-suffix duplicates,
        # common-noun/fragment candidates omitted in Phase 2, and any tail
        # candidate past the Phase 2 cap that stayed unclassified unknown.
        rejected = set(llm_result.get("rejected", [])) | collapsed_short_dups
        if sent_names is not None and confirmed_names:
            for entry in candidates:
                name = entry.name
                if name in sent_names:
                    if name in confirmed_names or entry.source == "naming":
                        continue
                    # Alias group member kept only if another confirmed member references it
                    if name in alias_group_members and entry.entity_type != "unknown":
                        continue
                    rejected.add(name)
                elif entry.entity_type == "unknown" and entry.source != "naming":
                    rejected.add(name)
        result = [c for c in candidates if c.name not in rejected]

        return result
