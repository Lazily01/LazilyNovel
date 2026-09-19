"""Golden set 完整性守卫：守住「抽取质量的量尺」（2026-09-19）。

为什么需要：`analysis_engine/data/review/` 下的人工审核数据是**评测抽取质量的唯一量尺**，
但此前 `.gitignore` 只放行了 `*_aliases.json`，其余 13 个文件从未入库 ——
全新 clone 拿不到量尺，等于无法评测，而且没有任何测试会因此变红。

本文件**不做真实 LLM 评测**（那需要 --run、要花钱、且要库里躺着对应原著，CI 跑不了），
只做「量尺本身有没有被弄坏」的检查：
结构、总量自洽、两个书覆盖同一套文件、以及跨文件一致性是否落在实测区间内。

⚠️ 一条重要实测结论（写进断言，防止后人误用）：
`*_characters.json` 是**人工审核过的子集**（80 条，带 is_valid_character / correct_name），
`*_spot_check.json` 是**逐章穷举的正确答案**。两者量纲不同 ——
spot_check 期望的人物里只有 ~50~75% 出现在 characters 清单中（红楼梦 76%、西游记 51%，
别名解析后仍如此），未命中多为次要角色（李守中/门子/木德星君…）。
所以**不能**把「人物交叉命中率」当召回率指标用；本测试只把它当「数据是否被重新生成坏了」的区间哨兵。
"""
from __future__ import annotations

import json
import pathlib

import pytest

REVIEW = pathlib.Path(__file__).resolve().parents[1] / "analysis_engine" / "data" / "review"
BOOKS = ("honglou", "xiyouji")
KINDS = {
    "characters": "characters",
    "locations": "locations",
    "relations": "relations",
    "spatial": "contains_relations",
    "spot_check": "chapters",
}
# 实测下限（留出安全边距，用于抓「被重新生成坏了」，不是质量门）
MIN_CHARACTERS = 50
MIN_LOCATIONS = 300
MIN_RELATIONS = 50
MIN_SPATIAL = 300
SPOT_CHAPTERS = 5
# 红楼梦实测 100%、西游记实测 100% → 取 90%
MIN_LOCATION_CROSS_HIT = 0.90
# 人物交叉命中：红楼梦 76% / 西游记 51%（别名解析后）→ 区间哨兵，不是召回率
CHAR_CROSS_BAND = (0.40, 0.95)


def _load(book: str, kind: str) -> dict:
    path = REVIEW / f"{book}_{kind}.json"
    assert path.exists(), f"缺失量尺文件：{path.name}（是否又被 .gitignore 挡住了？）"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("book", BOOKS)
def test_all_golden_files_present_and_self_consistent(book: str) -> None:
    for kind, payload in KINDS.items():
        data = _load(book, kind)
        assert isinstance(data.get("_instructions"), str) and data["_instructions"].strip()
        items = data.get(payload)
        assert isinstance(items, list) and items, f"{book}_{kind}: {payload} 为空或类型不对"
        if "_total" in data:
            assert data["_total"] == len(items), (
                f"{book}_{kind}: _total({data['_total']}) 与实际条数({len(items)}) 不一致"
            )
    for kind, suffix in (("hierarchy_tree", "txt"), ("aliases", "json")):
        path = REVIEW / f"{book}_{kind}.{suffix}"
        assert path.exists() and path.stat().st_size > 0, f"缺失 {path.name}"


@pytest.mark.parametrize("book", BOOKS)
def test_golden_volumes_are_non_trivial(book: str) -> None:
    counts = {
        kind: len(_load(book, kind)[payload]) for kind, payload in KINDS.items()
    }
    assert counts["characters"] >= MIN_CHARACTERS, counts
    assert counts["locations"] >= MIN_LOCATIONS, counts
    assert counts["relations"] >= MIN_RELATIONS, counts
    assert counts["spatial"] >= MIN_SPATIAL, counts
    assert counts["spot_check"] == SPOT_CHAPTERS, counts


@pytest.mark.parametrize("book", BOOKS)
def test_false_positive_labels_are_preserved(book: str) -> None:
    """假阳性标注是这套量尺最贵的部分（人工标出「这不是人物/地点」），不能被丢。"""
    chars = _load(book, "characters")["characters"]
    locs = _load(book, "locations")["locations"]
    assert all("is_valid_character" in c for c in chars)
    assert all("is_valid_location" in loc for loc in locs)
    assert all("correct_parent" in loc or "correct_tier" in loc for loc in locs)


@pytest.mark.parametrize("book", BOOKS)
def test_locations_cross_check_with_spot_check(book: str) -> None:
    """地点交叉命中实测 100% —— 这条可以当强断言（抓量尺被弄坏）。"""
    names = {loc["name"] for loc in _load(book, "locations")["locations"]}
    expected = [n for ch in _load(book, "spot_check")["chapters"] for n in ch.get("locations", [])]
    assert expected, "spot_check 里没有地点，量尺可能被改坏"
    hit = sum(1 for n in expected if n in names) / len(expected)
    assert hit >= MIN_LOCATION_CROSS_HIT, f"{book} 地点交叉命中率仅 {hit:.0%}"


@pytest.mark.parametrize("book", BOOKS)
def test_characters_cross_hit_stays_in_measured_band(book: str) -> None:
    """见模块 docstring：这不是召回率，只是「数据是否被重新生成坏了」的哨兵。"""
    names = {c["name"] for c in _load(book, "characters")["characters"]}
    resolve = {
        a: g["canonical_name"]
        for g in _load(book, "aliases")["alias_groups"]
        for a in (g.get("system_aliases") or [])
    }
    expected = [n for ch in _load(book, "spot_check")["chapters"] for n in ch.get("characters", [])]
    hit = sum(1 for n in expected if n in names or resolve.get(n) in names) / len(expected)
    lo, hi = CHAR_CROSS_BAND
    assert lo <= hit <= hi, (
        f"{book} 人物交叉命中率 {hit:.0%} 落在实测区间 {lo:.0%}~{hi:.0%} 之外 —— "
        "要么量尺被重新生成坏了，要么有人在拿它当召回率用"
    )


def test_alias_groups_carry_audit_verdicts() -> None:
    """别名组自带 is_correct_grouping / wrong_aliases / missing_aliases —— 这是别名消歧的答案。"""
    for book in BOOKS:
        groups = _load(book, "aliases")["alias_groups"]
        assert groups, f"{book} 别名组为空"
        assert any("is_correct_grouping" in g for g in groups)
        assert any(g.get("wrong_aliases") for g in groups), (
            f"{book} 没有任何 wrong_aliases —— 人工审核的负例被丢了？"
        )
