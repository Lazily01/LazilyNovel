from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import os
from src.models.entity_dict import EntityDictEntry
class LlmMixin:
    async def _classify_with_llm(
        self, candidates: list[EntityDictEntry]
    ) -> list[EntityDictEntry]:
        """Phase 2: Use LLM to classify candidates and identify aliases."""
        from src.extraction.prescan_prompts import build_classification_prompt
        from src.infra.llm_client import get_llm_client

        if not candidates:
            return candidates

        system_prompt, user_prompt = build_classification_prompt(candidates)

        llm = get_llm_client()
        result, _usage = await llm.generate(
            system=system_prompt,
            prompt=user_prompt,
            format={"type": "object"},
            # env override for multi-seed / temperature-sensitivity experiments
            temperature=float(os.environ.get("LLM_EXTRACTION_TEMPERATURE", "0.1")),
            max_tokens=8192,
            timeout=600,
        )

        if isinstance(result, str):
            import json
            result = json.loads(result)

        return self._merge_llm_results(candidates, result)

    def _merge_llm_results(
        self,
        candidates: list[EntityDictEntry],
        llm_result: dict,
    ) -> list[EntityDictEntry]:
        """Merge LLM classification results back into candidates."""
        # Build lookup by name
        by_name: dict[str, EntityDictEntry] = {c.name: c for c in candidates}

        # Update entity types from LLM
        _VALID_TYPES = {"person", "location", "item", "org", "concept", "unknown"}
        _VALID_CONFIDENCE = {"high", "medium", "low"}
        for entity in llm_result.get("entities", []):
            name = entity.get("name", "")
            if name in by_name:
                raw_type = entity.get("type")
                # 白名单校验：LLM 可能返回对象/非法值，非法则忽略（避免写库失败）
                if isinstance(raw_type, str) and raw_type in _VALID_TYPES:
                    by_name[name].entity_type = raw_type
                raw_conf = entity.get("confidence")
                if isinstance(raw_conf, str) and raw_conf in _VALID_CONFIDENCE:
                    by_name[name].confidence = raw_conf

        # Process alias groups — only include names that actually exist
        # in the candidate list. LLMs sometimes hallucinate alias group
        # members that were never in the input (e.g., adding "韩胖子" to
        # 韩立's group when 韩胖子 is a different character not in candidates).
        for group in llm_result.get("alias_groups", []):
            if not isinstance(group, list) or len(group) < 2:
                continue
            # Filter to candidates that exist in our list
            valid_group = [n for n in group if n in by_name]
            if len(valid_group) < 2:
                continue
            for name in valid_group:
                others = [n for n in valid_group if n != name]
                by_name[name].aliases = others

        # Remove rejected words
        rejected = set(llm_result.get("rejected", []))
        result = [c for c in candidates if c.name not in rejected]

        return result
