"""LLM 分批补全关系(由原 spatial_completion_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class LlmCompleteMixin:
    async def _llm_complete(
        self,
        gaps: list[dict],
        loc_context: dict,
        existing: dict,
        emit,
    ) -> list[dict]:
        """Run LLM completion in batches."""
        llm = get_llm_client()
        budget = get_budget()
        logger.info("SpatialCompletion LLM client: %s, model=%s",
                     type(llm).__name__, getattr(llm, 'model', '?'))
        from src.extraction.prompt_registry import get_prompt
        template = get_prompt(self._prompt_name)

        all_results: list[dict] = []
        batches = [gaps[i:i + PAIRS_PER_BATCH] for i in range(0, len(gaps), PAIRS_PER_BATCH)]
        batches = batches[:MAX_LLM_BATCHES]

        # Build known relations text (for context)
        known_lines = []
        for (src, tgt, rtype), rel in list(existing.items())[:100]:
            known_lines.append(f"  {src} → {tgt}: {rtype}={rel['value']} ({rel['confidence']})")
        known_text = "\n".join(known_lines) if known_lines else "（无）"

        for batch_idx, batch in enumerate(batches):
            await emit("llm", f"LLM 补全批次 {batch_idx + 1}/{len(batches)} ({len(batch)} 对)...")

            # Build pairs text with evidence
            pairs_lines = []
            for gap in batch:
                src, tgt = gap["source"], gap["target"]
                descs_src = loc_context["loc_descriptions"].get(src, [])
                descs_tgt = loc_context["loc_descriptions"].get(tgt, [])
                desc_text = ""
                if descs_src:
                    desc_text += f"  {src} 描述: {descs_src[0][:100]}\n"
                if descs_tgt:
                    desc_text += f"  {tgt} 描述: {descs_tgt[0][:100]}\n"
                chapters = gap.get("evidence_chapters", [])
                ch_text = f"  共现章节: {chapters}" if chapters else ""
                pairs_lines.append(f"- {src} ↔ {tgt} (类型: {gap['gap_type']})\n{desc_text}{ch_text}")

            pairs_text = "\n".join(pairs_lines)
            prompt = template.format(pairs_text=pairs_text, known_relations=known_text)

            try:
                result, _usage = await llm.generate(
                    system="你是一个小说地理分析专家。请严格按照 JSON 格式输出。",
                    prompt=prompt,
                    format=_COMPLETION_SCHEMA,
                    temperature=0.1,
                    max_tokens=budget.ws_max_tokens,
                    timeout=max(budget.ws_timeout, 180),  # at least 3 min per batch
                )

                if isinstance(result, str):
                    result = json.loads(result)

                # Handle both {relations: [...]} and direct [...] formats
                if isinstance(result, list):
                    relations = result
                else:
                    relations = result.get("relations", [])
                # Tag with evidence chapters from gap detection
                gap_map = {(g["source"], g["target"]): g for g in batch}
                gap_map.update({(g["target"], g["source"]): g for g in batch})
                for rel in relations:
                    if not isinstance(rel, dict):
                        continue
                    src = rel.get("source", "")
                    tgt = rel.get("target", "")
                    if src and tgt:
                        gap_info = gap_map.get((src, tgt))
                        if gap_info:
                            rel["evidence_chapters"] = gap_info.get("evidence_chapters", [])
                all_results.extend(relations)
                if relations:
                    logger.debug("Sample LLM relation: %s", relations[0])

                logger.info(
                    "Spatial completion batch %d/%d: %d relations",
                    batch_idx + 1, len(batches), len(relations),
                )
            except Exception as exc:
                logger.warning(
                    "Spatial completion batch %d failed: %s",
                    batch_idx + 1, exc,
                    exc_info=True,
                )
                await emit("llm", f"批次 {batch_idx + 1} 失败: {type(exc).__name__}: {str(exc)[:80]}")

        return all_results
