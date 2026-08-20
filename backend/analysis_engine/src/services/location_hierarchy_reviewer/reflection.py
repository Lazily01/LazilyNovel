from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter, defaultdict
from pathlib import Path

from src.infra.context_budget import get_budget
from src.infra.llm_client import get_llm_client

logger = logging.getLogger("src.services.location_hierarchy_reviewer")

class ReflectionMixin:
    # ── Reflection constants ──
    _REFLECTION_BATCH_SIZE = 10
    _REFLECTION_MAX_BATCHES_LOCAL = 2   # Ollama: conservative LLM calls
    _REFLECTION_MAX_BATCHES_CLOUD = 4   # Cloud API: can afford more
    _REFLECTION_TIMEOUT = 60.0  # seconds per batch (v0.63.0: 30→60s)

    _REFLECTION_SCHEMA: dict = {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "child": {"type": "string"},
                        "parent": {"type": "string"},
                        "verdict": {
                            "type": "string",
                            "enum": ["correct", "sibling", "reverse", "uncertain"],
                        },
                        "reason": {"type": "string"},
                        "evidence": {"type": "string"},
                    },
                    "required": ["child", "parent", "verdict"],
                },
            },
        },
        "required": ["results"],
    }

    @property
    def _reflection_max_batches(self) -> int:
        """Return batch limit based on LLM provider (local vs cloud)."""
        from src.infra.openai_client import OpenAICompatibleClient
        from src.infra.anthropic_client import AnthropicClient
        if isinstance(self.llm, (OpenAICompatibleClient, AnthropicClient)):
            return self._REFLECTION_MAX_BATCHES_CLOUD
        return self._REFLECTION_MAX_BATCHES_LOCAL

    async def reflect_suspicious(
        self, title: str, suspicious: list[dict],
    ) -> list[dict]:
        """LLM reflection on suspicious parent-child pairs.

        Returns list of ``{child, parent, verdict, reason}`` for non-correct pairs.
        Verdicts: ``"sibling"`` (peers, not parent-child),
        ``"reverse"`` (direction inverted), ``"correct"`` (relationship is valid).

        Batches: up to 10 pairs per batch, max 2 batches.
        Timeout: 30s per batch. Failure returns empty list (graceful fallback).
        """
        if not suspicious:
            return []

        from src.extraction.prompt_registry import get_prompt
        template = get_prompt("hierarchy_reflection")

        _REASON_LABELS = {
            "same_suffix": "同后缀",
            "close_votes": "票数接近",
            "name_contained": "名称包含",
            "transitivity_violation": "传递性违背",
        }

        all_results: list[dict] = []
        remaining = list(suspicious)

        for batch_idx in range(self._reflection_max_batches):
            if not remaining:
                break
            batch = remaining[:self._REFLECTION_BATCH_SIZE]
            remaining = remaining[self._REFLECTION_BATCH_SIZE:]

            # Format pairs text
            lines = []
            for pair in batch:
                reason_str = ", ".join(
                    _REASON_LABELS.get(r, r) for r in pair.get("reasons", [])
                )
                lines.append(
                    f"  子: {pair['child']} [{pair.get('child_tier', '?')}] "
                    f"→ 父: {pair['parent']} [{pair.get('parent_tier', '?')}] "
                    f"(原因: {reason_str})"
                )
            pairs_text = "\n".join(lines)

            prompt = template.format(title=title, pairs_text=pairs_text)
            system = (
                "你是一个小说地理分析专家。请严格按照 JSON 格式输出。\n"
                "每条判定必须在 evidence 字段中引用小说原文片段或章节编号作为依据。\n"
                "如果找不到原文依据来支撑你的判定，verdict 应为 \"uncertain\" 而非 \"correct\" 或 \"reverse\"。"
            )
            budget = get_budget()

            try:
                result, _usage = await asyncio.wait_for(
                    self.llm.generate(
                        system=system,
                        prompt=prompt,
                        format=self._REFLECTION_SCHEMA,
                        temperature=0.1,
                        max_tokens=4096,  # v0.63.0: 2K→4K for evidence field
                        timeout=budget.hierarchy_timeout,
                        num_ctx=min(budget.context_window, 16384),
                    ),
                    timeout=self._REFLECTION_TIMEOUT,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    "Reflection batch %d timed out (%.0fs)",
                    batch_idx + 1, self._REFLECTION_TIMEOUT,
                )
                continue
            except Exception:
                logger.warning(
                    "Reflection batch %d failed", batch_idx + 1, exc_info=True,
                )
                continue

            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except json.JSONDecodeError:
                    logger.warning("Failed to parse reflection batch %d as JSON", batch_idx + 1)
                    continue

            # LLM may return [{...}] array instead of {"results": [{...}]}
            if isinstance(result, list):
                result = {"results": result}

            for item in result.get("results", []):
                verdict = item.get("verdict", "")
                evidence = item.get("evidence", "")
                # No evidence → downgrade to uncertain (Story 3.2)
                if verdict in ("sibling", "reverse") and not evidence:
                    verdict = "uncertain"
                if verdict in ("sibling", "reverse", "uncertain"):
                    all_results.append({
                        "child": item.get("child", ""),
                        "parent": item.get("parent", ""),
                        "verdict": verdict,
                        "reason": item.get("reason", ""),
                        "evidence": evidence,
                    })

            logger.info(
                "Reflection batch %d: %d pairs → %d non-correct verdicts",
                batch_idx + 1, len(batch),
                sum(1 for r in result.get("results", []) if r.get("verdict") != "correct"),
            )

        logger.info(
            "Reflection complete: %d suspicious pairs → %d corrections",
            len(suspicious), len(all_results),
        )
        return all_results
