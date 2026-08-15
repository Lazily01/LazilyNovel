"""七猫市场扫榜服务：调用 node 抓取脚本（纯 HTTP，无浏览器），输出结构化数据。

脚本是 qimao-novel-scraper skill 的产品化移植（backend/scripts/qimao_scrape.mjs），
坑点（curl 而非 undici、eval NUXT、chapter-detail-article 后缀 class）都在脚本里封装。
服务层只负责：子进程调度、超时、结果解析、短 TTL 缓存。
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from app.core.logging import get_logger
from app.exceptions import UpstreamError

logger = get_logger("services.market")

_SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "qimao_scrape.mjs"
_UA_TIMEOUT = 90  # 单次抓取（curl + 多页递推）最长等待

# 短 TTL 缓存：避免用户连点按钮反复打七猫（ponytail: 简单 dict，容量 32，够用）
_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_TTL = 300  # 秒


def _cache_get(key: str) -> Any | None:
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    _CACHE.pop(key, None)
    return None


def _cache_put(key: str, value: Any) -> None:
    if len(_CACHE) >= 32:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = (time.time(), value)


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
    *, sex: str = "boy", type_: str = "new", time_: str = "date", top: int = 20
) -> dict[str, Any]:
    """抓榜单。缓存 key 含全部参数。"""
    key = f"rank:{sex}:{type_}:{time_}:{top}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    result = await _run_script("rank", f"--sex={sex}", f"--type={type_}", f"--time={time_}", f"--top={top}", "--json")
    _cache_put(key, result)
    return result


async def fetch_book(book_id: str, *, chapters: int = 3) -> dict[str, Any]:
    """抓书详情 + 前 N 章原文（供预览与拆解）。"""
    key = f"book:{book_id}:{chapters}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    result = await _run_script("book", book_id, f"--chapters={chapters}", "--json")
    _cache_put(key, result)
    return result
