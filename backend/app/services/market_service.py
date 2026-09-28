"""七猫市场扫榜服务：调用 node 抓取脚本（纯 HTTP + 无头浏览器后备），输出结构化数据。

脚本是 qimao-novel-scraper skill 的产品化移植（backend/scripts/qimao_scrape.mjs），
WAF 绕过（curl → cookie 快路径 → 无头浏览器）在脚本里封装。
服务层只负责：子进程调度、超时、结果解析、**日级缓存**。

缓存策略（避免触发七猫风控）：
- 内存 dict 快速命中 + 磁盘 JSON 持久化（重启不丢）
- TTL 24 小时：同一榜单一天最多实抓一次
- force=True 时绕过缓存（前端「重新扫榜」按钮）
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

from app.core.logging import get_logger
from app.exceptions import UpstreamError

logger = get_logger("services.market")

_SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "qimao_scrape.mjs"
_CACHE_FILE = Path(__file__).resolve().parent.parent.parent / "var" / "market_cache.json"
_UA_TIMEOUT = 120  # 单次抓取最长等待（含浏览器后备）

_CACHE_TTL = 24 * 3600  # 日级缓存：一天最多实抓一次
_LOCK = threading.Lock()

# 内存缓存：{key: (fetched_at, value)}，启动时从磁盘加载
_CACHE: dict[str, tuple[float, Any]] = {}

# ─── singleflight：防同 key 并发重复实抓七猫（风控风险） ─────────
# 按缓存 key 各持一把 asyncio.Lock；加锁后再查一次缓存（double-check），
# miss 才实抓，抓完写缓存。锁字典封顶 64，超出时清理无等待者的锁，
# 仍满则复用一把全局兜底锁（牺牲并发、保安全）。
_FETCH_LOCKS: dict[str, "asyncio.Lock"] = {}
_FETCH_LOCKS_GUARD = threading.Lock()
_FETCH_LOCK_CAP = 64
_OVERFLOW_LOCK: "asyncio.Lock | None" = None


def _get_fetch_lock(key: str) -> "asyncio.Lock":
    """获取（或创建）指定 key 的 singleflight 锁，确保锁字典不无限增长。"""
    with _FETCH_LOCKS_GUARD:
        lock = _FETCH_LOCKS.get(key)
        if lock is not None:
            return lock
        # 超过上限：先清理无等待者的锁回收空间
        if len(_FETCH_LOCKS) >= _FETCH_LOCK_CAP:
            for k in [k for k, lk in _FETCH_LOCKS.items() if not lk.locked()]:
                _FETCH_LOCKS.pop(k, None)
        if len(_FETCH_LOCKS) < _FETCH_LOCK_CAP:
            lock = asyncio.Lock()
            _FETCH_LOCKS[key] = lock
            return lock
        # 实在超过上限：复用一把全局兜底锁（仍保证串行，最坏仅降低并发度）
        global _OVERFLOW_LOCK
        if _OVERFLOW_LOCK is None:
            _OVERFLOW_LOCK = asyncio.Lock()
        return _OVERFLOW_LOCK


def _load_disk_cache() -> None:
    try:
        data = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
        for key, item in data.items():
            if isinstance(item, list) and len(item) == 2:
                _CACHE[key] = (float(item[0]), item[1])
    except (OSError, json.JSONDecodeError):
        pass


def _persist() -> None:
    try:
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(json.dumps(_CACHE, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        logger.warning("market cache persist failed: %s", exc)


_load_disk_cache()


def _cache_get(key: str) -> Any | None:
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    _CACHE.pop(key, None)
    return None


def _cache_put(key: str, value: Any) -> None:
    with _LOCK:
        if len(_CACHE) >= 200:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = (time.time(), value)
        _persist()


def _valid_rank(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("books"), list)
        and bool(value["books"])
        and all(isinstance(book, dict) and book.get("book_id") and book.get("title") for book in value["books"])
    )


def _valid_book(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and bool(value.get("title"))
        and isinstance(value.get("chapters"), list)
        and bool(value["chapters"])
        and all(isinstance(chapter, dict) and isinstance(chapter.get("text"), str)
                and chapter["text"].strip() for chapter in value["chapters"])
    )


async def _run_script(*args: str) -> Any:
    """运行 node 脚本并解析其 stdout JSON。非零退出 → UpstreamError。"""
    try:
        proc = await asyncio.create_subprocess_exec(
            "node", str(_SCRIPT), *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise UpstreamError("本机未安装 node，无法执行扫榜脚本") from exc
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=_UA_TIMEOUT)
    except TimeoutError as exc:
        proc.kill()
        raise UpstreamError("扫榜超时（七猫响应慢），请稍后重试") from exc
    if proc.returncode != 0:
        detail = stderr.decode("utf-8", errors="replace").strip()[-500:]
        logger.warning("qimao script failed: %s", detail)
        raise UpstreamError(f"七猫抓取失败：{detail or '未知错误'}")
    try:
        return json.loads(stdout.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise UpstreamError("七猫返回数据解析失败") from exc


async def fetch_rank(
    *, sex: str = "boy", type_: str = "new", time_: str = "date", top: int = 20,
    force: bool = False,
) -> dict[str, Any]:
    """抓榜单。缓存 key 含全部参数；force 绕过缓存读，但仍走同一把锁防并发。"""
    key = f"rank:{sex}:{type_}:{time_}:{top}"
    lock = _get_fetch_lock(key)
    await lock.acquire()
    try:
        # double-check：拿到锁后可能已被并发请求填好缓存
        if not force:
            cached = _cache_get(key)
            if cached is not None and _valid_rank(cached):
                return cached
        result = await _run_script("rank", f"--sex={sex}", f"--type={type_}", f"--time={time_}", f"--top={top}", "--json")
        if not _valid_rank(result):
            raise UpstreamError("七猫榜单为空或格式异常，请稍后重新扫榜")
        _cache_put(key, result)
        return result
    finally:
        lock.release()


async def fetch_book(book_id: str, *, chapters: int = 3, force: bool = False) -> dict[str, Any]:
    """抓书详情 + 前 N 章原文（供预览与拆解）。force 仍走同一把锁防并发。"""
    key = f"book:{book_id}:{chapters}"
    lock = _get_fetch_lock(key)
    await lock.acquire()
    try:
        if not force:
            cached = _cache_get(key)
            if cached is not None and _valid_book(cached):
                return cached
        result = await _run_script("book", book_id, f"--chapters={chapters}", "--json")
        if not _valid_book(result):
            raise UpstreamError("七猫书籍正文抓取不完整，请稍后重试或更换标杆书")
        _cache_put(key, result)
        return result
    finally:
        lock.release()
