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


def _realistic_main() -> str:
    """主体段：按目标行宽显式构造，明显超配额（教训：靠估会造出 1,201 字符导致测试空转）。"""
    lines = [_pad("- 蓝图版本：v22，以当前版本为准", 80)]
    lines += [_pad(f"- 人物状态：角色{i}——某地，状态，线索", 200) for i in range(8)]
    lines += [_pad(f"- 禁止提前：不得提前揭示第{i}势力的身份", 180) for i in range(4)]
    lines += [_pad(f"- 创作纪律：每章动笔前对照检查清单第{i}条", 180) for i in range(3)]
    lines += [_pad(f"- 世界观设定：概念{i}：说明", 220) for i in range(5)]
    lines.append(_pad("- 角色规范名（本章在场角色…）：角色0、角色1", 100))
    lines += [_pad(f"- 角色·角色{i}，现状：某地，某事", 120) for i in range(4)]
    lines += [_pad(f"- 近期事件：第{i}章：某事件（某地）", 100) for i in range(5)]
    return "\n".join(lines)


def _foreshadow_lines_text() -> str:
    """核心段（未收伏笔 + 活跃冲突）。

    摘要长度按**真实规模**写：书 69 第 36 章那行实测 218 字符。
    第一版这里只写「（说明）」，整行才 44 字符 —— 恰好卡进 0.15 配额，
    于是保底测试与控制测试双双空转（又一次）。所以长度本身也要断言。
    """
    out = _foreshadow_lines({
        "foreshadowing": [
            {"name": f"伏笔{i}的名字",
             "summary": f"第{i}章埋下：说明文字，交代来龙去脉与前因后果，足够长以逼近真实规模",
             "status": "pending"}
            for i in range(4)
        ],
        "conflicts": [{"fact": "甲与乙：敌对（说明）"}],
    })
    text = "\n".join(out)
    assert len(text) > 150, f"核心段太短（{len(text)}），保底测试会空转"
    return text


CAP = 2433


CORE_RATIO, MAIN_RATIO = 0.15, 0.50   # _context.py 的实际权重（合计仍为 0.65）


def test_core_part_survives_even_when_main_is_huge():
    """「保证」的回归测试（2026-09-20）：伏笔/冲突必须是**独立配额的一段**才叫保证。

    历史三阶段：①排在最后 → 被砍掉（只剩 2/4 条且断在句中）；②上移 → 只是提高优先级，
    满载时仍被砍（本测试的前身就是这样失败的，记成 xfail 过）；
    ③独立成段 → util 的「每层保底在场」生效，主段再长也砍不到它。
    """
    from app.services.conversation_tools.textutils import _fit_budget_weighted

    main = _realistic_main()
    core = _foreshadow_lines_text()
    assert len(main) > CAP * 1.5, f"主段必须明显超配额，否则测试空转（当前 {len(main)}）"
    fitted = _fit_budget_weighted([(core, CORE_RATIO), (main, MAIN_RATIO)], CAP)
    assert len(fitted) < len(core) + len(main), "必须真的发生裁剪"
    assert "未收伏笔" in fitted, "核心段被挤掉了 —— 「保底在场」没生效"
    assert "活跃冲突" in fitted


def test_without_the_split_the_core_is_lost():
    """反向控制：把核心段塞回主段尾部（旧写法），满载时**一定**被砍掉。

    这条钉住「为什么必须分成两段」——没有它，上一条测试只是碰巧通过。
    """
    from app.services.conversation_tools.textutils import _fit_budget_weighted

    merged = _realistic_main() + "\n" + _foreshadow_lines_text()
    fitted = _fit_budget_weighted([(merged, 1.0)], CAP)
    assert "未收伏笔" not in fitted


def test_core_part_fits_its_quota_for_the_real_budget():
    """真实配额下核心段装得下：书 69 第 36 章的 core ≈ 304 字符，配额 0.15×3744 ≈ 561。"""
    core = _foreshadow_lines_text()
    assert len(core) <= int(3744 * CORE_RATIO), f"核心段 {len(core)} 字符超出配额"


def test_core_part_is_actually_cut_under_tiny_budget():
    """反向控制：预算极小时核心段**真的**被裁（否则前面的测试是空转的）。

    注意断言的是第 4 条伏笔不见了，不是「未收伏笔」四个字不见了 ——
    整行装填失败时会退回 `ln[:remain]`，前缀仍在。
    """
    from app.services.conversation_tools.textutils import _fit_budget_weighted

    fitted = _fit_budget_weighted([(_foreshadow_lines_text(), CORE_RATIO),
                                   (_realistic_main(), MAIN_RATIO)], 300)
    assert "伏笔3" not in fitted, "预算这么小还能装下 4 条，说明这条测试测不到东西"


def test_pure_titles_are_not_usable_names():
    """纯职称不是名字（实测：书 69 规范名行同时列出「何秘书」与「秘书」）。"""
    from app.services.conversation_tools.anchors import _usable_person_name

    assert _usable_person_name("林渊") is True
    assert _usable_person_name("何秘书") is True    # 姓+职称，本语料的通行称呼
    assert _usable_person_name("秘书") is False      # 纯职称
    assert _usable_person_name("男人") is False
    assert _usable_person_name("") is False


def test_unused_quota_flows_to_later_parts():
    """配额是上限不是预留：前一段没用完的额度必须回流给后面的段。

    2026-09-20 实测的必要性：核心段（0.15=561 字符）实际只用 306，
    不回流＝白扔 255 字符，主体段被砍到「角色·X 卡只剩 1 条」（改之前 87 条）。
    """
    from app.services.conversation_tools.textutils import _fit_budget_weighted

    small_core = _pad("- 未收伏笔：短", 60)          # 远小于 0.15*CAP
    main = _realistic_main()
    without = _fit_budget_weighted([(main, 0.50)], CAP)
    with_flow = _fit_budget_weighted([(small_core, 0.15), (main, 0.50)], CAP)
    assert len(with_flow) > len(without), (
        f"核心段没用完的额度没回流：{len(with_flow)} 应大于 {len(without)}"
    )
    # 回流后主体段应能多装下内容（这里以总长为证），且核心段仍在
    assert "未收伏笔" in with_flow


def test_range_bounds_tolerates_null():
    """故事 92 的蓝图 range 是 [n, None] → 原写法抛 TypeError，那本书锚点整本失效。"""
    from app.services.conversation_tools.anchors import _range_bounds

    assert _range_bounds([3, 10]) == (3, 10)
    assert _range_bounds([3, None]) == (3, 10**9)   # 开放区间：不因缺上界丢锚点
    assert _range_bounds([None, None]) == (0, 10**9)
    assert _range_bounds(None) == (0, 10**9)
    assert _range_bounds([]) == (0, 10**9)
