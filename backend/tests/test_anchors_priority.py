"""写作锚点的三个实测缺陷的回归测试（2026-09-20，书 69 第 36 章真跑发现）。

三条都改在 `conversation_tools/anchors.py`，共同点是「锚点给的约束被自己毁掉」：
  ① 未收伏笔排在最后 → 被预算从尾部砍掉（那一章题目就是被砍掉的那条伏笔）
  ② 泛称当角色名注入 → 与锚点自己「禁止用泛称」那句矛盾，反向教写手用泛称
  ③ 「地点（本章涉及）」标签在退取「最近 3 个」时是假的
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from app.services.conversation_tools.anchors import (  # noqa: E402
    _foreshadow_lines,
    _generic_person_words,
    _rel_counterpart,
    _rel_counterpart_known,
)


# ── ① 伏笔/冲突必须能被单独取出来（可测），且条数完整 ──
def test_foreshadow_lines_keeps_all_four():
    world = {
        "foreshadowing": [
            {"name": f"伏笔{i}", "summary": "s", "attributes": {"status": "pending"}}
            for i in range(6)  # 多于 4 条：只取前 4
        ]
        + [{"name": "已回收", "summary": "s", "attributes": {"status": "paid_off"}}],
        "conflicts": [{"fact": "甲与乙：敌对"}],
    }
    lines = _foreshadow_lines(world)
    assert len(lines) == 2
    assert lines[0].startswith("未收伏笔：")
    assert lines[0].count("「") == 4                      # 前 4 条都在
    assert "已回收" not in lines[0]                        # 已回收的不进
    assert lines[1] == "活跃冲突：甲与乙：敌对"


def test_foreshadow_lines_empty_when_nothing_pending():
    assert _foreshadow_lines({}) == []
    assert _foreshadow_lines({"foreshadowing": [{"name": "x", "attributes": {"status": "paid_off"}}]}) == []


# ── ② 泛称不得当角色名（这是那条自相矛盾的根因）──
def test_modern_generics_are_in_the_list():
    """原表按红楼梦/西游记建，缺现代日常泛称 —— 实测书 69 漏了这四个。"""
    g = _generic_person_words()
    for w in ("男人", "女人", "老人", "女孩"):
        assert w in g, f"{w} 应视为泛称"
    assert "老太太" in g                                  # 原有的不能删掉
    assert "林渊" not in g and "苏晚晴" not in g            # 真名不能误判


def test_rel_counterpart_parse_and_filter():
    assert _rel_counterpart("林渊与男人：陌生人（林渊被男人拽着") == "男人"
    assert _rel_counterpart("林渊与苏晚晴：主仆（苏晚晴扶住") == "苏晚晴"
    assert _rel_counterpart("") == ""

    known = {"林渊", "苏晚晴", "男人"}  # 「男人」真的被图谱存成了角色实体
    assert _rel_counterpart_known("苏晚晴", known) is True
    assert _rel_counterpart_known("男人", known) is False   # 靠 known 挡不住，必须再查泛称表
    assert _rel_counterpart_known("路人甲", known) is False  # 不在图谱里也不给过


# ── ④ 状态字段读错位置：已回收的伏笔不该出现在「未收伏笔」里（2026-09-20 实测）──
def test_paid_off_foreshadow_is_not_listed_as_pending():
    """状态在顶层 `status`；`attributes.status` 全库 384 条都是 None。

    原写法读 attributes.status 并给默认值 "pending" → 过滤条件形同不存在，
    已回收的伏笔会被当成「未收伏笔」注入，教写手去推进一条已经收掉的线。
    """
    world = {
        "foreshadowing": [
            {"name": "已回收的", "status": "paid_off"},
            {"name": "attributes 里写着已回收", "attributes": {"status": "paid_off"}},
            {"name": "真未收", "status": "pending"},
        ]
    }
    lines = _foreshadow_lines(world)
    assert len(lines) == 1
    assert "真未收" in lines[0]
    assert "已回收的" not in lines[0]
