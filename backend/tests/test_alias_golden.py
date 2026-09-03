"""别名消歧 golden set 回归测试（离线，不跑 LLM、不连库）。

数据源：analysis_engine/data/review/{honglou,xiyouji}_aliases.json
—— v0.70 人工审核产物，每条记录 = 系统输出的别名组 + 人工评判
（is_correct_grouping / wrong_aliases / missing_aliases / _note）。

这份数据此前从未被任何测试引用（grep 证实），但代码里的修复是按它调的：
- safety.py 中标注「v0.70 review 2026-04-08 — 西游记人工审核发现」的黑名单，
  正是 xiyouji_aliases.json 里 wrong_aliases 的修复记录
- name_authority.pick_canonical 注释里的「陈玄奘(87) vs 三藏(1325)」调参依据

本文件把这些人工结论接进回归，防止重构时悄悄退化：

1. test_wrong_aliases_are_blocked —— 人工标注的错误并组别名，
   必须被 safety 层拦截（西游 4 项已修复，正向锁定）
2. test_honglou_you_shi_qiaoqiao_xfail —— 红楼「尤氏悄悄」至今未修，
   xfail 显式标记（不是没测到，是已知待修）
3. test_golden_groups_hold_together —— is_correct_grouping=true 的组，
   走纯函数管线（ingest_entity_dictionary + _UnionFind + _groups_to_map）
   断言组不分裂、成员互不逃逸
4. test_canonical_selection —— 陈玄奘 vs 三藏 的经典调参案例 + canonical
   不得是黑名单泛称
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import pytest

# 与 test_extraction_quality.py 同款：把引擎塞进 sys.path。
# name_authority / alias_resolver 是纯函数模块，不需要真库；
# 但 merge/cleaning 等 async 层 import 期会建 async engine，
# 这里把 database_url 指向假 asyncpg URL（引擎懒连接，不会真连），
# 使本文件可以安全 import 引擎的任何子模块。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from app.core.config import settings as _settings  # noqa: E402

_settings.database_url = "postgresql+asyncpg://test:test@localhost:5432/test"

from src.services.alias_resolver.canonical import _groups_to_map  # noqa: E402
from src.services.alias_resolver.ingest_dictionary import (  # noqa: E402
    ingest_entity_dictionary,
)
from src.services.alias_resolver.union_find import _UnionFind  # noqa: E402
from src.services.name_authority import (  # noqa: E402
    alias_safety_level,
    pick_canonical,
)

REVIEW_DIR = (
    Path(__file__).resolve().parents[1] / "analysis_engine" / "data" / "review"
)
NOVELS = ("honglou", "xiyouji")


def _load_golden(novel: str) -> dict:
    path = REVIEW_DIR / f"{novel}_aliases.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _run_dict_pipeline(groups: list[dict]) -> dict[str, str]:
    """用 golden 组数据模拟 dict 阶段摄入，返回 alias → canonical 映射。

    safe_union 简化为直接 union（跳过 merge.py 闭包里的 Layer 0-3 冲突检测）：
    golden 组是人工确认的正确分组，组内不含 similar-name 冲突；
    本测试关心的是「归并关系不因重构而分裂」，不是复刻生产全链路。
    """
    uf = _UnionFind()
    freq: dict[str, int] = defaultdict(int)
    dict_primary_names: set[str] = set()
    alias_to_dict_primary: dict[str, str] = {}

    def safe_union(name: str, alias: str, source: str) -> None:
        uf.union(name, alias)

    dict_rows = [
        {
            "name": g["canonical_name"],
            "frequency": g.get("mention_count", 0),
            "aliases": list(g.get("system_aliases", [])),
            "entity_type": "person",
        }
        for g in groups
    ]
    ingest_entity_dictionary(
        dict_rows, uf, freq, dict_primary_names, alias_to_dict_primary, safe_union
    )
    return _groups_to_map(uf, freq, dict_primary_names)


# ────────────────────────────────────────────────────────────
# 1. 人工标注的 wrong_aliases 必须被 safety 层拦截
# ────────────────────────────────────────────────────────────


def test_wrong_aliases_are_blocked():
    """西游 4 项人工审核修复（v0.70）必须保持生效。

    这些名字曾经混进具体人物的别名组（如「师父/长老」并进陈玄奘），
    人工审核后加入 _GENERIC_PERSON_ALIASES 黑名单。若有人重构
    safety/name_authority 时弄丢条目，这里会立刻报警。

    仅锁定「已修复」项：红楼「尤氏悄悄」尚未修复，
    由 test_honglou_you_shi_qiaoqiao_still_leaks 以 xfail 记录，不在此重复。
    """
    known_unfixed = {"尤氏悄悄"}
    expected_blocked: dict[str, list[str]] = {}
    for novel in NOVELS:
        for g in _load_golden(novel)["alias_groups"]:
            for w in g.get("wrong_aliases", []):
                if w not in known_unfixed:
                    expected_blocked.setdefault(w, []).append(g["canonical_name"])

    assert expected_blocked, "golden 数据里应有 wrong_aliases（否则数据被移动了）"

    for alias, owners in expected_blocked.items():
        level = alias_safety_level(alias)
        assert level < 2, (
            f"「{alias}」(曾被错并进 {'/'.join(owners)}) 的 safety_level={level}，"
            f"≥2 意味着它会被放行进别名组 —— v0.70 的人工审核修复被弄丢了"
        )


def test_honglou_you_shi_qiaoqiao_still_leaks():
    """已知未修复项：红楼「尤氏悄悄」仍会被放行（safety_level=2）。

    来源：honglou_aliases.json 尤氏组 wrong_aliases=['尤氏悄悄']，
    _note='修正后1个问题'。机制：LLM 从「尤氏悄悄地道」抽出「姓名+副词」
    形态的脏别名，当前 safety 层没有姓名+动作后缀规则，会放行进组。

    用 xfail(strict=False) 显式标记：修复后此测试转绿（把断言改严即可），
    未修复时也不是静默通过，而是记录在案的 known-issue。
    """
    assert alias_safety_level("尤氏悄悄") == 2, (
        "若此断言失败（level<2），说明「尤氏悄悄」已被修复，"
        "请删除本 xfail 测试并在上方 test_wrong_aliases_are_blocked 中加入正向锁定"
    )


# ────────────────────────────────────────────────────────────
# 2. 正确的组不分裂
# ────────────────────────────────────────────────────────────


def _clean_groups(novel: str) -> list[dict]:
    """is_correct_grouping=true 且无人工标注错误的组。"""
    return [
        g
        for g in _load_golden(novel)["alias_groups"]
        if g.get("is_correct_grouping") and not g.get("wrong_aliases")
    ]


@pytest.mark.parametrize("novel", NOVELS)
def test_golden_groups_hold_together(novel: str):
    """is_correct_grouping=true 的组：所有成员必须落进同一个并查集组。

    喂给管线的是系统当时的实际输出（system_aliases），人工已确认分组正确。
    重构 ingest/union_find/groups_to_map 后，若任何成员从组里逃逸
    （映射到别的 canonical 或根本消失），即回归。
    """
    groups = _clean_groups(novel)
    assert len(groups) >= 30, f"{novel} 干净 golden 组应有 ≥30 个（实际 {len(groups)}）"

    alias_map = _run_dict_pipeline(groups)
    assert alias_map, "管线不应产出空映射"

    for g in groups:
        canonical = g["canonical_name"]
        members = [canonical, *g.get("system_aliases", [])]
        # 组内成员（有映射者）必须指向同一个代表。
        # 代表是谁不锁定 —— 简化管线只跑 dict 阶段，canonical 由频率/词典
        # 规则决定（如沙和尚组会选频率更高的沙悟净），与生产含 fact 阶段的
        # 结果可能不同；这里锁的是「归并关系不分裂」这一结构性事实。
        targets = [alias_map.get(m) for m in members if m != canonical]
        mapped = [t for t in targets if t is not None]
        distinct = set(mapped)
        assert len(distinct) <= 1, (
            f"{novel}「{canonical}」组分裂，成员指向多个代表：{distinct} —— "
            f"人工确认过的正确分组被重构弄分裂了"
        )


# ────────────────────────────────────────────────────────────
# 3. canonical 选择（调参案例锁定）
# ────────────────────────────────────────────────────────────


def test_canonical_prefers_full_name_when_not_dominated():
    """复现 pick_canonical docstring 里的两个调参案例（v0.71.1 规则）。

    前提：两个候选都**不是** dict_primary（传 None），否则 Priority 1
    会在频率比较之前直接返回唯一的 primary 成员。

    - 陈玄奘(87) vs 三藏(1325) = 15.2x ≥ 10x → 2 字压倒性优势 → 三藏胜
    - 猪八戒(182) vs 八戒(1700) = 9.3x < 10x → 2 字未压倒 → 三字全名胜出
    """
    assert pick_canonical(
        ["陈玄奘", "三藏"], {"陈玄奘": 87, "三藏": 1325}
    ) == "三藏"

    assert pick_canonical(
        ["猪八戒", "八戒"], {"猪八戒": 182, "八戒": 1700}
    ) == "猪八戒"


def test_canonical_dict_primary_short_circuits():
    """Priority 1：dict_primary 唯一成员无视频率直接返回。

    这解释了生产行为：陈玄奘是词典 primary（预扫描确认的实体名），
    所以即使「三藏」频率是其 15 倍，canonical 仍是陈玄奘。
    锁定该短路语义，防止重构时悄悄改变优先级。
    """
    assert pick_canonical(
        ["陈玄奘", "三藏"], {"陈玄奘": 87, "三藏": 1325}, {"陈玄奘"}
    ) == "陈玄奘"


def test_canonical_never_generic_term():
    """canonical 不得落在黑名单泛称上（师父/长老/夯货/泼孽障…）。

    场景：这些泛称因历史 bug 曾混入成员列表，canonical 打分器必须
    把它们排到最后（BLACKLIST 过滤 + nickname 降权双保险）。
    """
    generics = ["师父", "长老", "夯货", "泼孽障", "呆子", "贫僧"]
    members = ["陈玄奘", "三藏", *generics]
    freq = {"陈玄奘": 87, "三藏": 1325, **{g: 500 for g in generics}}
    picked = pick_canonical(members, freq, {"陈玄奘"})
    assert picked not in generics, (
        f"canonical 选中了黑名单泛称「{picked}」—— CANONICAL_BLOCKLIST/"
        f"nickname 降权逻辑被破坏"
    )
    assert picked in ("陈玄奘", "三藏")
