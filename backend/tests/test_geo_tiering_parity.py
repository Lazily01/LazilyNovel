"""地名分类函数抽取的等价性回归（2026-09-19）。

背景：归档冻结区（ADR-0002 的层级重建链）时，把地图读路径唯一依赖的
两个分类函数（原 `WorldStructureAgent._classify_tier` / `._classify_icon`）
连同其 8 张数据表抽到 `services/geo_tiering.py`，让地图不再依赖冻结区。

抽取必须**行为不变**，否则归档会悄悄改变地图上的地名分层与图标。
本测试用归档前抓取的黄金输出（`tests/fixtures/geo_tiering_golden.json`，
真实书 96/69 的 294 组 地名×类型）逐组断言 —— 当时新旧两条路径实测完全一致。
"""
from __future__ import annotations

import json
import pathlib
import sys

_FIXTURE = pathlib.Path(__file__).resolve().parent / "fixtures" / "geo_tiering_golden.json"


def _load() -> tuple[dict, list[dict]]:
    data = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    return data["books"], data["cases"]


def _load_cases() -> list[dict]:
    return _load()[1]


def test_golden_fixture_is_present_and_non_trivial() -> None:
    cases = _load_cases()
    assert len(cases) >= 200, f"黄金样本太少（{len(cases)}），抽取等价性就没被真正守住"
    assert all({"name", "loc_type", "tier", "icon"} <= set(c) for c in cases)


def test_classify_functions_match_pre_archive_output() -> None:
    """不依赖 DB：黄金样本里连 structure 的两个依赖字段一起存了
    （novel_genre_hint / type_hierarchy），这里用轻量 stub 还原当时条件。"""
    import types

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "analysis_engine"))
    from src.services import geo_tiering

    books, cases = _load()
    mismatches = []
    for case in cases:
        meta = books[case["book"]]
        structure = types.SimpleNamespace(
            novel_genre_hint=meta["genre_hint"],
            type_hierarchy=meta["type_hierarchy"],
            location_tiers=meta["location_tiers"],
        )
        tier = geo_tiering.classify_tier(
            structure,
            case["name"],
            case["loc_type"],
            case.get("parent"),
            0,
            llm_tier=case.get("llm_tier", ""),
        )
        icon = geo_tiering.classify_icon(case["name"], case["loc_type"])
        if tier != case["tier"] or icon != case["icon"]:
            mismatches.append((case["name"], case["loc_type"], case["tier"], tier, case["icon"], icon))
    assert not mismatches, f"分类结果偏离归档前基线 {len(mismatches)} 组，前 5: {mismatches[:5]}"


def test_map_module_no_longer_depends_on_frozen_zone() -> None:
    """地图读路径必须已与冻结区脱钩 —— 否则归档会把地图弄断。"""
    map_src = (
        pathlib.Path(__file__).resolve().parents[1]
        / "analysis_engine/src/services/visualization_service/map.py"
    ).read_text(encoding="utf-8")
    import_lines = [
        line for line in map_src.splitlines()
        if line.lstrip().startswith(("import ", "from ")) and "world_structure_agent" in line
    ]
    assert not import_lines, f"map.py 仍在 import 冻结区: {import_lines}"
    assert "geo_tiering" in map_src, "map.py 没有改指向抽取出的 geo_tiering"
