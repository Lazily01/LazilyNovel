"""F4 复现 · 量化「WorldStructure 的 location_parents」vs「抽取自带的 loc.parent」的差距。

这是判断"归档会不会让百科层级退化"的关键数据：两份数据谁更全、在哪些地点上分歧。

用法（在 backend/ 下执行）：
    .venv/bin/python scripts/geo_archive/probe_hierarchy_diff.py
    .venv/bin/python scripts/geo_archive/probe_hierarchy_diff.py 96 69 73

不联网、不调 LLM，只读 chpater_facts + analyzer_world_structures。
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "analysis_engine")

import app.models  # noqa: F401,E402  — 必须先导入，让 ORM 注册到同一个 Base
from app.core.analysis_engine import ensure_analysis_engine_importable  # noqa: E402

ensure_analysis_engine_importable()

from src.services.alias_resolver import build_alias_map  # noqa: E402
from src.services.entity_aggregator import _load_chapter_facts  # noqa: E402
from src.services.entity_aggregator import location as L  # noqa: E402

DEFAULT_NOVELS = ("96", "69")


async def run(novel: str) -> None:
    facts = await _load_chapter_facts(novel)
    amap = await build_alias_map(novel)
    ws = await L._load_ws_parents(novel)

    fact_parent: dict[str, str] = {}
    all_names: set[str] = set()
    for fact in facts:
        for loc in fact.locations:
            name = amap.get(loc.name, loc.name)
            all_names.add(name)
            if loc.parent and name not in fact_parent:
                fact_parent[name] = amap.get(loc.parent, loc.parent)

    same = diff = 0
    samples: list[tuple[str, str | None, str | None]] = []
    for name in sorted(all_names):
        old = ws.get(name) or fact_parent.get(name)  # 口径 A：ws 优先（= 现状）
        new = fact_parent.get(name) or ws.get(name)  # 口径 B：抽取优先
        if old == new:
            same += 1
        else:
            diff += 1
            if len(samples) < 8:
                samples.append((name, old, new))

    total = max(1, len(all_names))
    print(f"story {novel}: 地点 {len(all_names)} 个 | 抽取有 parent {len(fact_parent)} | ws 条目 {len(ws)}")
    print(f"    两种口径一致 {same} / 不同 {diff}（{diff * 100 // total}%）")
    for name, old, new in samples:
        print(f"      {name}: {old!r} → {new!r}")
    print()


async def main() -> int:
    novels = tuple(sys.argv[1:]) or DEFAULT_NOVELS
    for novel in novels:
        await run(novel)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
