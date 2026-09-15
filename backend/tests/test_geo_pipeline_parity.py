"""层级重建管线「平行性」回归测试 —— 两条路径必须装配同一条管线。

覆盖的真实缺陷：同一条 6-Skill 管线原本在两个地方各自手工 `add_skill`，并且已经漂移：

| 路径 | 入口 | 装配的技能 |
|---|---|---|
| 手动「智能重绘」 | `api/routes/world_structure/routes.py` | tier, votes, prior, edmonds, suffix, consolidate |
| 分析完成自动跑 | `services/analysis_service/post_analysis.py` | tier, votes, prior, edmonds ← **缺 suffix / consolidate** |

后果：自动重建出来的树明显劣于手动重建 ——
缺 `ConsolidatorSkill` 则根节点偏多、反向层级未修正、孤儿子地点未被收养、无洲际保护；
缺 `SuffixNormalizer` 则地名后缀变体（乌斯藏国界/乌斯藏国、石头城/都中）不合并。

⚠️ 这也是历史事故（ConsolidatorSkill 缺席 → `tiers` 恒空两个月）的复发形态：
`app/core/startup_selfcheck.py` 只查「这些 Skill 在全仓**某处**被 add_skill 过」，
不查**每条管线**是否完整 —— 它能报「6 个运行 Skill 已接线」却漏掉这个洞。
本测试补的就是这一层：装配点唯一 + 两条路径都走它。
"""
from __future__ import annotations

import re
from pathlib import Path

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.services.geo_skills.standard_pipeline import (  # noqa: E402
    STANDARD_SKILL_TAGS,
    build_standard_orchestrator,
)

ENGINE_SRC = Path(__file__).resolve().parents[1] / "analysis_engine" / "src"

#: 手工装配的形态永远是 `<obj>.add_skill(...)`。用带点的正则，
#: 这样能避开 `def add_skill(self, ...)` 定义行与注释/文档串里的示例。
_HAND_ASSEMBLY_RE = re.compile(r"\b\w+\.add_skill\(")


def test_factory_registers_the_full_standard_pipeline_in_order() -> None:
    """工厂必须装配全部 6 个 Skill，且顺序固定（顺序有语义，见工厂 docstring）。"""
    orch = build_standard_orchestrator("t", "测试书")
    assert tuple(tag for tag, _ in orch._skills) == STANDARD_SKILL_TAGS


def test_no_module_hand_assembles_the_pipeline() -> None:
    """装配点必须唯一 —— 任何地方再就地 add_skill 都可能重新漂移。"""
    offenders = [
        str(path.relative_to(ENGINE_SRC))
        for path in ENGINE_SRC.rglob("*.py")
        if "__pycache__" not in path.parts
        and path.name != "standard_pipeline.py"
        and _HAND_ASSEMBLY_RE.search(path.read_text(encoding="utf-8"))
    ]
    assert not offenders, (
        f"这些文件还在手工装配管线，应改为调用 build_standard_orchestrator：{offenders}"
    )


def test_both_rebuild_paths_call_the_factory() -> None:
    """手动（SSE 端点）与自动（分析完成）两条路径都必须走工厂。"""
    for rel in (
        "api/routes/world_structure/routes.py",
        "services/analysis_service/post_analysis.py",
    ):
        source = (ENGINE_SRC / rel).read_text(encoding="utf-8")
        assert "build_standard_orchestrator(" in source, f"{rel} 未使用标准管线工厂"
