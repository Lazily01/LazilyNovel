"""市场扫榜服务：按平台调用 node 抓取脚本，输出统一榜单与书籍结构。

七猫继续使用 qimao_scrape.mjs；番茄、起点使用 platform_scrape.mjs。
服务层只负责：子进程调度、超时、结果解析、**日级缓存**。

缓存策略（避免频繁请求目标站）：
- 内存 dict 快速命中 + 磁盘 JSON 持久化（重启不丢）
- TTL 24 小时：同一平台/榜单一天最多实抓一次
- force=True 时绕过缓存（前端「重新扫榜」按钮）
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.exceptions import UpstreamError

logger = get_logger("services.market")

_SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "qimao_scrape.mjs"
_PLATFORM_SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "platform_scrape.mjs"
_CACHE_FILE = Path(__file__).resolve().parent.parent.parent / "var" / "market_cache.json"
_UA_TIMEOUT = 120  # 单次抓取最长等待（含浏览器后备/分页）
_PLATFORMS = {"qimao": "七猫", "fanqie": "番茄", "qidian": "起点"}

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


def _is_executable(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _fallback_node_binaries() -> list[Path]:
    home = Path.home()
    candidates = [
        Path("/opt/homebrew/bin/node"),
        Path("/usr/local/bin/node"),
        home / ".easycode-user/tools/node/bin/node",
        home / ".volta/bin/node",
        home / ".asdf/shims/node",
        home / ".local/bin/node",
    ]
    candidates.extend(sorted(home.glob(".nvm/versions/node/*/bin/node"), reverse=True))
    return candidates


def _resolve_node_binary() -> str:
    """定位 Node：显式配置优先，其次 PATH，最后探测常见安装位置。"""
    configured = settings.lazily_node_bin.strip()
    if configured:
        path = Path(configured).expanduser()
        if _is_executable(path):
            return str(path)
        raise UpstreamError(
            f"LAZILY_NODE_BIN 指向的 Node 不可执行：{path}；"
            "请改成有效的 node 绝对路径后重启后端"
        )

    discovered = shutil.which("node")
    if discovered:
        return discovered

    for path in _fallback_node_binaries():
        if _is_executable(path):
            return str(path)

    raise UpstreamError(
        "找不到 Node 可执行文件，扫榜无法运行；"
        "请在 backend/.env 配置 LAZILY_NODE_BIN=/opt/homebrew/bin/node 后重启后端"
    )


def _node_subprocess_env(node_bin: str) -> dict[str, str]:
    """让抓取脚本内部调用的 `node` 也能命中同一个可执行文件。"""
    env = os.environ.copy()
    node_dir = str(Path(node_bin).parent)
    current_path = env.get("PATH", "")
    env["PATH"] = f"{node_dir}{os.pathsep}{current_path}" if current_path else node_dir
    return env


async def _run_node_script(script: Path, label: str, *args: str) -> Any:
    """运行 node 脚本并解析其 stdout JSON。非零退出 → UpstreamError。"""
    node_bin = _resolve_node_binary()
    try:
        proc = await asyncio.create_subprocess_exec(
            node_bin, str(script), *args,
            env=_node_subprocess_env(node_bin),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise UpstreamError(f"Node 可执行文件不可用：{node_bin}") from exc
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=_UA_TIMEOUT)
    except TimeoutError as exc:
        proc.kill()
        raise UpstreamError(f"{label}响应超时，请稍后重试") from exc
    if proc.returncode != 0:
        detail = stderr.decode("utf-8", errors="replace").strip()[-500:]
        logger.warning("%s scraper failed: %s", label, detail)
        raise UpstreamError(f"{label}抓取失败：{detail or '未知错误'}")
    try:
        return json.loads(stdout.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise UpstreamError(f"{label}返回数据解析失败") from exc


async def _run_script(*args: str) -> Any:
    """兼容既有七猫调用与测试替身。"""
    return await _run_node_script(_SCRIPT, "七猫", *args)


async def _run_platform_script(platform: str, command: str, *args: str) -> Any:
    label = _PLATFORMS[platform]
    return await _run_node_script(
        _PLATFORM_SCRIPT,
        label,
        command,
        f"--platform={platform}",
        *args,
    )


async def fetch_rank(
    *, platform: str = "qimao", sex: str = "boy", type_: str = "new", time_: str = "date",
    top: int = 20, category: str = "", force: bool = False,
) -> dict[str, Any]:
    """抓榜单。缓存 key 含全部参数；force 绕过缓存读，但仍走同一把锁防并发。"""
    if platform not in _PLATFORMS:
        raise UpstreamError(f"不支持的平台：{platform}")
    key = f"rank:v3:{platform}:{sex}:{type_}:{time_}:{top}:{category or 'all'}"
    lock = _get_fetch_lock(key)
    await lock.acquire()
    try:
        # double-check：拿到锁后可能已被并发请求填好缓存
        if not force:
            cached = _cache_get(key)
            if cached is not None and _valid_rank(cached):
                return cached
        if platform == "qimao":
            fetch_top = 50 if category else top
            result = await _run_script(
                "rank", f"--sex={sex}", f"--type={type_}", f"--time={time_}",
                f"--top={fetch_top}", "--json",
            )
            all_books = result.get("books") or []
            names = []
            for book in all_books:
                name = str(book.get("category1") or "").strip()
                if name and name not in names:
                    names.append(name)
            for book in all_books:
                book["metric_label"] = "热度"
            if category:
                result = {
                    **result,
                    "books": [
                        {**book, "rank": index + 1}
                        for index, book in enumerate(
                            book for book in all_books if book.get("category1") == category
                        )
                    ][:top],
                }
            result["categories"] = [{"id": name, "name": name} for name in names]
            result["active_category"] = category
            result["supports_all"] = True
        else:
            result = await _run_platform_script(
                platform,
                "rank",
                f"--sex={sex}",
                f"--type={type_}",
                f"--time={time_}",
                f"--top={top}",
                *([f"--category={category}"] if category else []),
            )
        if not _valid_rank(result):
            raise UpstreamError(f"{_PLATFORMS[platform]}榜单为空或格式异常，请稍后重新扫榜")
        _cache_put(key, result)
        return result
    finally:
        lock.release()


async def fetch_book(
    book_id: str, *, platform: str = "qimao", chapters: int = 3, force: bool = False,
) -> dict[str, Any]:
    """抓书详情 + 前 N 章原文（供预览与拆解）。force 仍走同一把锁防并发。"""
    if platform not in _PLATFORMS:
        raise UpstreamError(f"不支持的平台：{platform}")
    key = f"book:{platform}:{book_id}:{chapters}"
    lock = _get_fetch_lock(key)
    await lock.acquire()
    try:
        if not force:
            cached = _cache_get(key)
            if cached is not None and _valid_book(cached):
                return cached
        if platform == "qimao":
            result = await _run_script("book", book_id, f"--chapters={chapters}", "--json")
        else:
            result = await _run_platform_script(
                platform,
                "book",
                book_id,
                f"--chapters={chapters}",
            )
        if not _valid_book(result):
            raise UpstreamError(f"{_PLATFORMS[platform]}书籍正文抓取不完整，请稍后重试或更换标杆书")
        _cache_put(key, result)
        return result
    finally:
        lock.release()
