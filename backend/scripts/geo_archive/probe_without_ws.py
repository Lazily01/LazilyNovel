"""V5-b · 模拟「WorldStructure 数据不存在」时百科地点档案还剩什么。

等价于「归档后 + 一本没跑过重建管线的新书」的情形。
把 `_load_ws_parents` 打成返回空 dict —— 这是**最小侵入**的模拟方式，
不动 DB、不动代码，只在本次进程内 monkeypatch。

期望行为（2026-09-19 起）：
  · parent 退回抽取自带的结果（覆盖率 60~73%，不是 None）
  · siblings 从抽取事实反推（**旧代码在此情形下恒为 []**）
  · 不抛异常

用法（在 backend/ 下执行）：
    .venv/bin/python scripts/geo_archive/probe_without_ws.py
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "analysis_engine")

import app.models  # noqa: F401,E402
from app.core.analysis_engine import ensure_analysis_engine_importable  # noqa: E402

ensure_analysis_engine_importable()

from src.services.entity_aggregator import location as L  # noqa: E402

SAMPLES = (("96", "城里"), ("96", "胜利饭店"), ("69", "别院"), ("69", "老宅"))


async def _empty(novel_id: str) -> dict[str, str]:
    """等价于「WorldStructure 数据不存在」（新书，或该数据缺失时的降级状态）。"""
    return {}


async def main() -> int:
    L._load_ws_parents = _empty  # type: ignore[assignment]

    for novel, name in SAMPLES:
        profile = await L.aggregate_location(novel, name)
        children = profile.children or []
        siblings = profile.siblings or []
        print(f"[无 ws 数据] story {novel}《{name}》")
        print(f"    parent   = {profile.parent!r}")
        print(f"    children = {children[:5]}  (共 {len(children)})")
        print(f"    siblings = {siblings[:5]}  (共 {len(siblings)})")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
