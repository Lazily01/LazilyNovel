"""声音家族的原文范例索引。"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "writing_packs" / "style_examples.json"
_PROJECT_ROOT = Path(__file__).resolve().parents[4]


@lru_cache(maxsize=1)
def _load() -> dict[str, Any]:
    return json.loads(_DATA_FILE.read_text(encoding="utf-8"))


def examples_for_family(family_id: str) -> list[dict[str, Any]]:
    return [dict(item) for item in (_load().get("examples") or {}).get(family_id, [])]


def _read_excerpt(item: dict[str, Any], limit: int) -> str:
    path = _PROJECT_ROOT / str(item.get("path") or "")
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if not text:
        return ""
    return text[:limit].strip()


def render_example_block(
    family_id: str,
    *,
    scene_hint: str = "",
    limit: int = 900,
) -> str:
    """按场景需求挑选声音家族的 1~2 条真人/精校范例渲染成 few-shot 段。"""
    items = examples_for_family(family_id)
    if not items:
        return ""
    hint = (scene_hint or "").strip()
    if hint and len(items) > 1:
        def _score(item: dict[str, Any]) -> int:
            tags = item.get("tags") or []
            return sum(1 for tag in tags if tag and str(tag) in hint)

        items = sorted(items, key=_score, reverse=True)

    blocks: list[str] = []
    remaining = limit
    for item in items[:2]:
        if remaining < 220:
            break
        per_cap = min(remaining, 520 if len(items) > 1 else remaining)
        excerpt = _read_excerpt(item, per_cap)
        if not excerpt:
            continue
        label = item.get("label") or item.get("scene") or "参考"
        blocks.append(f"【原文范例·{label}】\n{excerpt}")
        remaining -= len(excerpt)
    return "\n\n".join(blocks)
