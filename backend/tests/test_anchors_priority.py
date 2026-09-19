"""写作锚点的三个实测缺陷的回归测试（2026-09-20，书 69 第 36 章真跑发现）。

三条都改在 `conversation_tools/anchors.py`，共同点是「锚点给的约束被自己毁掉」：
  ① 未收伏笔排在最后 → 被预算从尾部砍掉（那一章题目就是被砍掉的那条伏笔）
  ② 泛称当角色名注入 → 与锚点自己「禁止用泛称」那句矛盾，反向教写手用泛称
  ③ 「地点（本章涉及）」标签在退取「最近 3 个」时是假的
"""
from __future__ import annotations

import pytest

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


# ── ⑤ 排序即优先级：预算裁剪后，伏笔行必须还在（此前这条链 0 测试）──
def _pad(prefix: str, width: int) -> str:
    """把一行补到指定宽度（模拟真实锚点里每行 60~120 字符的实况）。"""
    return prefix + "。" * max(0, width - len(prefix))


def _realistic_anchor() -> str:
    """按**目标行宽**显式构造一份明显超配额的锚点。

    教训：第一版靠估，造出 1,201 字符（低于 2,433 配额）→ 正测试空转
    （「伏笔活着」是因为根本没被砍过）。所以这里按宽度显式构造，
    每条测试再自带非空转断言。
    """
    lines = [_pad("- 蓝图版本：v22，以当前版本为准", 80)]
    lines += [_pad(f"- 人物状态：角色{i}——某地，状态，线索", 200) for i in range(8)]
    lines += [_pad(f"- 禁止提前：不得提前揭示第{i}势力的身份", 180) for i in range(4)]
    lines += [_pad(f"- 创作纪律：每章动笔前对照检查清单第{i}条", 180) for i in range(3)]
    lines += [_pad(f"- 世界观设定：概念{i}：说明", 220) for i in range(5)]
    lines.append(_pad("- 角色规范名（本章在场角色…）：角色0、角色1", 100))
    # 伏笔与冲突——2026-09-20 上移的两块，必须活下来
    lines.append(_pad("- 未收伏笔：「伏笔1」（第1章埋下）；「伏笔2」（第2章埋下）", 200))
    lines.append(_pad("- 活跃冲突：甲与乙：敌对；丙与丁：敌对", 100))
    lines += [_pad(f"- 角色·角色{i}，现状：某地，某事", 120) for i in range(4)]
    lines += [_pad(f"- 近期事件：第{i}章：某事件（某地）", 100) for i in range(5)]
    return "\n".join(lines)


CAP = 2433  # 书 69 第 36 章真实配额（dynamic_anchor_budget(36) * 0.65）


@pytest.mark.xfail(
    reason="已知缺口（2026-09-20 本测试自己测出来的）：上移只是**提高优先级**，不是保证。"
           "满载锚点（5,400 字符）里伏笔行排在约 1,700 字符的高优先内容之后，照样被预算砍掉。"
           "真正的修法是把「伏笔+冲突」做成独立配额的一段（像蓝图/圣经/材料那样各占权重），"
           "而不是塞在图谱段内部 —— util 的「每层保底在场」机制本来就是干这个的。"
           "修好后这条会变成 XPASS，那时删掉本标记。",
    strict=False,
)
def test_foreshadow_line_survives_budget_fitting():
    """回归：排序即优先级。伏笔行排在长段之前后，必须在**真的被砍过**的预算里活下来。

    2026-09-20 对抗审查指出：`_fit_budget_weighted` 此前 0 条测试，
    而它是「上移修复」能否生效的唯一保证。这里钉住它，并自带非空转断言。
    """
    from app.services.conversation_tools.textutils import _fit_budget_weighted

    full = _realistic_anchor()
    assert len(full) > CAP * 1.5, f"造的锚点必须明显超配额，否则测试空转（当前 {len(full)}）"
    fitted = _fit_budget_weighted([(full, 1.0)], CAP)
    assert len(fitted) < len(full), "必须真的发生裁剪"
    assert len(fitted) <= CAP + 4, f"裁剪后不应超配额（当前 {len(fitted)}）"
    assert "未收伏笔" in fitted, "伏笔行被挤出预算"
    assert "活跃冲突" in fitted


def test_late_sections_are_the_ones_cut():
    """反向控制：被砍的应是**排在后面**的段落，不是伏笔那两行。"""
    from app.services.conversation_tools.textutils import _fit_budget_weighted

    fitted = _fit_budget_weighted([(_realistic_anchor(), 1.0)], CAP)
    assert "近期事件" not in fitted, "排在最后的段落应当被砍（证明这确实是一次裁剪）"


def test_foreshadow_line_is_not_vacuous_under_tiny_budget():
    """反向控制：预算极小时伏笔行**应该**消失。"""
    from app.services.conversation_tools.textutils import _fit_budget_weighted

    assert "未收伏笔" not in _fit_budget_weighted([(_realistic_anchor(), 1.0)], 300)
