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


@lru_cache(maxsize=1)
def _pack_voice_families() -> dict[str, str]:
    """直接读 styles/*.json 的 voice_family 声明，避免反向调用 writing_packs.get_pack。

    历史回归：family_for_pack → writing_packs.get_pack → _load → _enrich_style_pack
    → family_for_pack 形成互递归；在部分 Python 运行时直接爆栈，其他运行时则靠
    RecursionError 被吞后回退，且每次都重复递归千层。这里只读原始 JSON 缓存映射。
    """
    folder = _DATA_FILE.parent / "styles"
    mapping: dict[str, str] = {}
    try:
        paths = sorted(folder.glob("*.json"))
    except OSError:
        return mapping
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 坏文件跳过
            continue
        if isinstance(data, dict) and data.get("id") and data.get("voice_family"):
            mapping[str(data["id"])] = str(data["voice_family"]).strip()
    return mapping


def family_for_pack(pack_id: str) -> dict[str, Any] | None:
    """文风包 → 声音家族。

    优先读文风包自身声明的 voice_family（与 UI 的 _enrich_style_pack 同一口径），
    再回退到家族的 packs 列表；避免两套映射一个查得到、一个查不到。
    """
    families = {item.get("id"): item for item in _load().get("families", [])}
    declared = _pack_voice_families().get(str(pack_id or "").strip(), "")
    if declared and declared in families:
        return dict(families[declared])
    for item in families.values():
        if pack_id in (item.get("packs") or []):
            return dict(item)
    return None


def voice_vector(family_id: str) -> dict[str, Any]:
    item = get_family(family_id) or {}
    return dict(item.get("voice_vector") or {})


def resolve_voice_vector(
    pack_id: str,
    constraint_params: dict[str, Any] | None = None,
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """文风包 + 声音家族合并后的唯一数值口径（2026-12-14）。

    优先使用建书/切换时冻结的 `snapshot`（constraint["voice_vector"]），保证
    家族数据更新不会悄悄改变老作品；没有快照的旧作品或新文风包再回退到实时
    家族向量 + 包 params 合并。显式 constraint_params 可覆盖同名向量键。
    """
    if isinstance(snapshot, dict) and snapshot:
        merged = {
            key: (list(value) if isinstance(value, (list, tuple)) else value)
            for key, value in snapshot.items()
        }
        params = dict(constraint_params or {})
    else:
        merged = dict((family_for_pack(pack_id) or {}).get("voice_vector") or {})
        try:
            from app.services.writing_packs import get_pack

            current_pack = get_pack("styles", pack_id) or {}
        except Exception:
            current_pack = {}
        params = {**(current_pack.get("params") or {}), **(constraint_params or {})}
    for key in list(merged.keys()):
        value = params.get(key)
        if isinstance(value, (list, tuple)) and len(value) == 2:
            merged[key] = [value[0], value[1]]
    if not isinstance(snapshot, dict) or not snapshot:
        for key in ("dialogue_ratio", "simile_per_1000"):
            value = params.get(key)
            if isinstance(value, (list, tuple)) and len(value) == 2 and key not in merged:
                merged[key] = [value[0], value[1]]
    return merged
