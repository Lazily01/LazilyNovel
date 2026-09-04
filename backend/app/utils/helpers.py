"""通用 helpers。"""
from __future__ import annotations

import datetime
import json
from typing import Any


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.timezone.utc)


def iso(dt: datetime.datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def safe_json_loads(raw: str | None, default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def parse_str_list(raw: str | list | None) -> list[str]:
    """plots / moods 等存为 JSON 字符串数组的字段统一解析。

    2026-09：plots 迁移为 JSONB/JSON 列后 ORM 直接返回 list，这里同步收 list 输入
    （仍只保留字符串项，行为与旧字符串解析一致）；moods 等 Text 字段不受影响。
    """
    if not raw:
        return []
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, str)]
    if not isinstance(raw, str):
        return []
    raw = raw.strip()
    if not raw:
        return []
    parsed = safe_json_loads(raw, default=[])
    if isinstance(parsed, list):
        return [str(x) for x in parsed if isinstance(x, str)]
    return []


def dump_str_list(values: list[str] | None) -> str:
    return json.dumps(values or [], ensure_ascii=False)
