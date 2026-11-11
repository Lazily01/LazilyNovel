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


def render_example_block(family_id: str, *, limit: int = 700) -> str:
    """把声音家族的第一条原文范例渲染成 few-shot 段。"""
    items = examples_for_family(family_id)
    if not items:
        return ""
    item = items[0]
    path = _PROJECT_ROOT / str(item.get("path") or "")
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if not text:
        return ""
    text = text[:limit].strip()
    if not text:
        return ""
    return f"【原文范例·{item.get('scene') or '参考'}】\n{text}"
