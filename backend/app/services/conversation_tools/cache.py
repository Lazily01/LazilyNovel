"""跨轮查询缓存（进程内 TTL，写入时失效）+ 节拍卡缓存。"""
from __future__ import annotations

import time as _time
from threading import Lock

_CACHE_LOCK = Lock()
_CACHE_EPOCH = 0


def _cache_epoch() -> int:
    with _CACHE_LOCK:
        return _CACHE_EPOCH


_CACHE_FAIL_MARKERS = ("（图谱检索失败）", "（图谱", "（大纲读取失败）")
_CACHE_MAX_ENTRIES = 200
def _cache_set(key: str, val: str, *, epoch: int | None = None) -> None:
    if any(m in val for m in _CACHE_FAIL_MARKERS):
        return  # 失败/降级结果不缓存
    with _CACHE_LOCK:
        if epoch is not None and epoch != _CACHE_EPOCH:
            return  # 读取期间发生过写入，旧结果不能重新填回缓存
        _TOOL_CACHE[key] = (_time.monotonic(), val)
        if len(_TOOL_CACHE) > _CACHE_MAX_ENTRIES:
            oldest = min(_TOOL_CACHE, key=lambda k: _TOOL_CACHE[k][0])
            _TOOL_CACHE.pop(oldest, None)
_BEATS_TTL = 600
def _cache_get(key: str) -> str | None:
    with _CACHE_LOCK:
        item = _TOOL_CACHE.get(key)
        if item is None:
            return None
        ts, val = item
        if _time.monotonic() - ts > _CACHE_TTL_SECONDS:
            _TOOL_CACHE.pop(key, None)
            return None
        return val
def _invalidate_story_cache(story_id: int) -> None:
    """剧情变更（章节创建/追加/重写）后，清空该故事的全部查询缓存与节拍缓存。"""
    global _CACHE_EPOCH
    prefix = f"{story_id}:"
    with _CACHE_LOCK:
        _CACHE_EPOCH += 1
        for key in [k for k in _TOOL_CACHE if k.startswith(prefix)]:
            _TOOL_CACHE.pop(key, None)
        for key in [k for k in _BEATS_CACHE if k[0] == story_id]:
            _BEATS_CACHE.pop(key, None)


# ─── 检索工具 ─────────────────────────────────────────
_BEATS_CACHE: dict[tuple[int, int, str, tuple[str, ...]], tuple[float, str]] = {}
_CACHE_TTL_SECONDS = 300
_TOOL_CACHE: dict[str, tuple[float, str]] = {}
