"""world_structure 环检测回归测试（纯函数，不连库）。

覆盖一个真实缺陷：user override 的 `location_parent` 是「读时」应用的
（`_apply_overrides`），而 `save()` 里的 `_break_cycles` 只在「写」路径生效，
覆盖不到它，因此 override 可以造出环。

**真实后果（实测，不是推测）**：不是地点消失 —— `_sort_by_hierarchy` 末尾有兜底，
会把未访问到的节点以 `depth=0` 追加到列表末尾。所以后果是
**层级缩进与列表位置丢失**：一条 甲→乙→丙 的链一旦成环，三者全被压成 depth=0
并挪到列表最后，用户看到的是「层级视图里这几个地点掉出来、不再嵌套」。

修复：`load_with_overrides` 在应用 override 之后补一次 `_break_cycles`。
"""
from __future__ import annotations

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.db.world_structure_store import _apply_overrides, _break_cycles  # noqa: E402
from src.models.world_structure import WorldStructure  # noqa: E402
from src.services.encyclopedia_service import _sort_by_hierarchy  # noqa: E402


def _layout(names: list[str], parents: dict[str, str]) -> list[tuple[str, int]]:
    """把「全部地点名 + 父级映射」喂给层级排序，返回 (名字, depth) 的顺序。"""
    entries = [
        {"name": n, "type": "location", "parent": parents.get(n)} for n in names
    ]
    return [(e["name"], e["depth"]) for e in _sort_by_hierarchy(entries)]


def _has_cycle(parents: dict[str, str]) -> bool:
    for start in parents:
        seen: set[str] = set()
        node = start
        while node in parents:
            if node in seen:
                return True
            seen.add(node)
            node = parents[node]
    return False


def test_cycle_flattens_hierarchy_and_moves_nodes_to_the_end():
    """红基线：成环让环内节点的层级被拍平、并挪到列表末尾。

    刻意断言当前（修复前的读取语义）行为。若 _sort_by_hierarchy 将来改成
    能容忍环，这条会失败 —— 届时重新评估 load_with_overrides 的断环是否仍必要。
    """
    names = ["甲", "乙", "丙"]
    parents = {"甲": "乙", "乙": "丙", "丙": "甲"}  # 环
    assert _layout(names, parents) == [("甲", 0), ("乙", 0), ("丙", 0)], (
        "成环时三者全被压成 depth=0（层级信息丢失）"
    )

    # 与正常链对比：同一个"三层"结构，无环时嵌套是 0/1/2。
    # 乙→丙→甲 中 甲 无父级，是唯一的 root。
    assert _layout(["甲", "乙", "丙"], {"乙": "丙", "丙": "甲"}) == [
        ("甲", 0),
        ("丙", 1),
        ("乙", 2),
    ]

    # 环内节点还会被挪到"正常树"后面
    ordered = _layout(["甲", "乙", "森林", "树"], {"甲": "乙", "乙": "甲", "树": "森林"})
    assert ordered == [("森林", 0), ("树", 1), ("甲", 0), ("乙", 0)], (
        "环节点被追加到列表末尾，而不是留在它们本来的层级位置"
    )


def test_break_cycles_restores_nesting():
    """断环后嵌套恢复（这是 load_with_overrides 补的那一步的效果）。"""
    names = ["甲", "乙", "丙"]
    parents = {"甲": "乙", "乙": "丙", "丙": "甲"}
    assert _has_cycle(parents)

    broken = _break_cycles(parents)
    assert broken == 1, "应当检测到 1 个环"
    assert not _has_cycle(parents), "断环后不应再有环"

    layout = _layout(names, parents)
    assert len(layout) == 3, "三个地点都必须在，一个都不能少"
    depths = [d for _, d in layout]
    assert depths == [0, 1, 2], f"断环后应当恢复成三层嵌套，实得 depths={depths}"


def test_break_cycles_handles_self_loop_multi_cycle_and_acyclic():
    """_break_cycles 的单测 —— 此前完全无覆盖（相关测试都要 Postgres，本地 skip）。"""
    self_loop = {"A": "A"}
    assert _break_cycles(self_loop) == 1
    assert not _has_cycle(self_loop)

    two_cycles = {"A": "B", "B": "A", "C": "D", "D": "C"}
    assert _break_cycles(two_cycles) == 2
    assert not _has_cycle(two_cycles)

    # 无环时不得误删任何边
    acyclic = {"A": "B", "B": "C"}
    assert _break_cycles(acyclic) == 0
    assert acyclic == {"A": "B", "B": "C"}


def test_override_created_cycle_is_broken_on_read():
    """端到端复现修复点：override 造环 → 读路径断环 → 层级恢复嵌套。

    镜像 load_with_overrides 现在做的事：_apply_overrides 之后补 _break_cycles。
    """
    ws = WorldStructure.create_default("novel-cycle-test")
    ws.location_parents = {"甲": "乙", "乙": "丙"}  # 甲 → 乙 → 丙

    # 用户在世界观编辑器把「丙」的父级设为「甲」：甲→乙→丙→甲 成环
    ws = _apply_overrides(
        ws,
        [
            {
                "override_type": "location_parent",
                "override_key": "丙",
                "override_json": {"parent": "甲"},
            }
        ],
    )

    assert ws.location_parents["丙"] == "甲", "override 本身应当生效"
    assert _has_cycle(ws.location_parents), "此刻已成环 —— 这正是修复前的状态"

    names = ["甲", "乙", "丙"]
    assert [d for _, d in _layout(names, ws.location_parents)] == [0, 0, 0], (
        "修复前：三者层级被拍平"
    )

    # load_with_overrides 现在补的那一步
    broken = _break_cycles(ws.location_parents)
    assert broken == 1, "读路径必须检测到环并打断"

    layout = _layout(names, ws.location_parents)
    assert len(layout) == 3, "断环后地点一个都不能少"
    assert sorted(d for _, d in layout) == [0, 1, 2], (
        f"断环后应恢复三层嵌套，实得 {layout}"
    )
