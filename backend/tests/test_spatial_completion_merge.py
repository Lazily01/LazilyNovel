"""空间补全不得覆盖骨架写入的方位 —— 回归测试（纯函数，不连库、不调 LLM）。

覆盖的真实缺陷：`WorldStructure.completed_spatial_relations` 有**两个写入者**——
- 层级重建的骨架路径（`world_structure/rebuild.py`）**append** 方位锚定；
- 空间补全 agent（`spatial_completion_agent/agent.py`）曾用 `=` **整体赋值**，
  而赋值来源（`filtered`）只含本次 LLM 推断的结果。

自动流程顺序是「层级重建（append 骨架方位）→ 空间补全（整体覆盖）」，
于是**骨架辛苦算出的方位每次都被整体丢掉**。注释写着 "Persist results"，
行为却是丢弃 —— 属于本项目高发的「静默失效」类：不报错、日志还显示成功。

修复：agent 侧改为合并（去重键与骨架路径一致 `(source, target, value)`），
并把 500 条上限改为对**合并后的全集**截断。

另测 `spatial_completion_done` 标记：默认必须为 False，且旧数据（本次改动前
落库、没有该字段的 JSON）反序列化后也必须回落 False —— 否则老书永远不会
自动补一次，也就白加了守卫。
"""
from __future__ import annotations

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.models.world_structure import WorldStructure  # noqa: E402
from src.services.spatial_completion_agent._context import (  # noqa: E402
    MAX_COMPLETED_RELATIONS,
)
from src.services.spatial_completion_agent.agent import SpatialCompletionAgent  # noqa: E402


def _rel(src: str, tgt: str, value: str, conf: str = "medium") -> dict:
    return {
        "source": src,
        "target": tgt,
        "value": value,
        "confidence": conf,
        "relation_type": "direction",
    }


def test_merge_keeps_skeleton_entries() -> None:
    """骨架写入的方位必须在补全后存活 —— 这是本次修复的核心。"""
    agent = SpatialCompletionAgent("t")
    skeleton = [_rel("花果山", "傲来国", "west")]
    llm = [_rel("五指山", "花果山", "south")]

    merged, added = agent._merge_completed_relations(skeleton, llm)

    assert added == 1
    assert len(merged) == 2
    # 修前这里是 1（骨架那条被整体覆盖丢掉）
    assert ("花果山", "傲来国") in {(r["source"], r["target"]) for r in merged}


def test_merge_dedups_by_source_target_value() -> None:
    """去重键要和骨架路径一致：同一 (source,target,value) 不重复；同对不同值算两条。"""
    agent = SpatialCompletionAgent("t")
    existing = [_rel("A", "B", "west")]
    new = [_rel("A", "B", "west"), _rel("A", "B", "east")]

    merged, added = agent._merge_completed_relations(existing, new)

    assert added == 1
    assert len(merged) == 2


def test_merge_caps_after_combining_and_keeps_high_confidence() -> None:
    """上限作用在合并后的全集上，且高置信度的存量条目不该被新结果挤掉。"""
    agent = SpatialCompletionAgent("t")
    existing = [_rel(f"E{i}", "X", "west", conf="high") for i in range(3)]
    new = [_rel(f"N{i}", "Y", "east", conf="low") for i in range(MAX_COMPLETED_RELATIONS)]

    merged, _ = agent._merge_completed_relations(existing, new)

    assert len(merged) == MAX_COMPLETED_RELATIONS
    assert all(r["source"].startswith("E") for r in merged[:3])


def test_spatial_completion_done_defaults_false_and_is_backward_compatible() -> None:
    ws = WorldStructure.create_default("t")
    assert ws.spatial_completion_done is False

    data = ws.model_dump()
    data.pop("spatial_completion_done")  # 模拟改动前落库的旧数据
    assert WorldStructure(**data).spatial_completion_done is False
