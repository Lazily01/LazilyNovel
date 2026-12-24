"""story.style_constraint 的唯一 schema / 校验 / 读写入口。

背景：style_constraint 是核心文风状态（建书包、声音家族、作者样章、手感调校、
平台参数、归档），历史上至少 5 个入口各自 json.loads/改字段再写回，坏 JSON 或
字段类型漂移会在不同入口静默变空。这里把所有读写收敛到同一份 schema：

- 读：`parse_constraint(raw)` 永远返回合法 dict（坏 JSON 返回 {}），字段类型归一；
- 写：`dump_constraint(data)` 校验归一后序列化，并带上 schema_version；
- 旧字段保持兼容（unknown keys 保留），新字段：
  - `schema_version`: 整数版本；
  - `voice_vector`: 建书/切换时冻结的声音家族数值快照（防止家族数据更新改变老作品）。
"""
from __future__ import annotations

import json
from typing import Any

SCHEMA_VERSION = 1
_MAX_SAMPLE_EXCERPT = 1200
_STRING_KEYS = (
    "tone", "style_pack_id", "platform_pack_id", "platform", "style_source",
)
_DICT_KEYS = (
    "params", "platform_params", "style_profile", "style_profile_archive", "voice_vector", "calibration",
)
_LIST_KEYS = ("rules", "tuning_rules")


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def normalize_constraint(data: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    out = dict(data)
    for key in _STRING_KEYS:
        if key in out:
            value = out.get(key)
            out[key] = "" if value is None else str(value)
    for key in _LIST_KEYS:
        if key in out:
            out[key] = _str_list(out[key])
    if len(out.get("tuning_rules") or []) > 6:
        out["tuning_rules"] = out["tuning_rules"][-6:]
    for key in _DICT_KEYS:
        if key in out and not isinstance(out[key], dict):
            out.pop(key, None)
    if "sample_excerpt" in out:
        out["sample_excerpt"] = str(out.get("sample_excerpt") or "").strip()[:_MAX_SAMPLE_EXCERPT]
    if "sample_excerpt_archive" in out:
        out["sample_excerpt_archive"] = str(out.get("sample_excerpt_archive") or "").strip()[:_MAX_SAMPLE_EXCERPT]
    if "vibe_confirmed" in out:
        out["vibe_confirmed"] = bool(out.get("vibe_confirmed"))
    return out


def parse_constraint(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    """宽松解析：坏 JSON/非 dict 返回 {}（读路径永不因坏数据崩）。"""
    if isinstance(raw, dict):
        return normalize_constraint(raw)
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return normalize_constraint(parsed if isinstance(parsed, dict) else {})


def dump_constraint(data: dict[str, Any] | None) -> str:
    """写路径统一入口：归一 + schema_version 后序列化。"""
    out = normalize_constraint(data)
    out["schema_version"] = SCHEMA_VERSION
    return json.dumps(out, ensure_ascii=False)


def constraint_schema_version(raw: str | dict[str, Any] | None) -> int:
    data = parse_constraint(raw)
    try:
        return int(data.get("schema_version") or 0)
    except (TypeError, ValueError):
        return 0
