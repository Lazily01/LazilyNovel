"""world_structure 环检测回归测试（纯函数，不连库）。

覆盖一个真实缺陷：user override 的 `location_parent` 是「读时」应用的
（`_apply_overrides`），而 `save()` 里的 `_break_cycles` 只在「写」路径生效，
覆盖不到它，因此 override 可以造出环。

**真实后果（实测，不是推测）**：不是地点消失 —— `_sort_by_hierarchy` 末尾有兜底，
会把未访问到的节点以 `depth=0` 追加到列表末尾。所以后果是
**层级缩进与列表位置丢失**：一条 甲→乙→丙 的链一旦成环，三者全被压成 depth=0
并挪到列表最后，用户看到的是「层级视图里这几个地点掉出来、不再嵌套」。

（2026-09-20 更新：override 读取路径已随空表一起删除，本文件现在只覆盖 `_break_cycles` 本身。）
"""
from __future__ import annotations

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.db.world_structure_store import _break_cycles  # noqa: E402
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


