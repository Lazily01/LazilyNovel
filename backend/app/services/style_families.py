"""声音家族层：把 24 个文风包收敛成 8 个可验收的声音家族。"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "writing_packs" / "style_families.json"


@lru_cache(maxsize=1)
def _load() -> dict[str, Any]:
    return json.loads(_DATA_FILE.read_text(encoding="utf-8"))


def list_families() -> list[dict[str, Any]]:
    return [dict(item) for item in _load().get("families", [])]


def get_family(family_id: str) -> dict[str, Any] | None:
    for item in _load().get("families", []):
        if item.get("id") == family_id:
            return dict(item)
    return None


def family_for_pack(pack_id: str) -> dict[str, Any] | None:
    for item in _load().get("families", []):
        if pack_id in (item.get("packs") or []):
            return dict(item)
    return None


def voice_vector(family_id: str) -> dict[str, Any]:
    item = get_family(family_id) or {}
    return dict(item.get("voice_vector") or {})
