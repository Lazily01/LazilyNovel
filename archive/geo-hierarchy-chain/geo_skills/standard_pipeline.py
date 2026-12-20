"""标准层级重建管线 —— **唯一**的装配点（single source of truth）。

为什么需要这个模块：同一条管线原本在**两个地方**各自手工 `add_skill`，而且已经漂移了 ——

| 路径 | 入口 | 注册的技能 |
|---|---|---|
| 手动「智能重绘」 | `api/routes/world_structure/routes.py` | tier, votes, prior, edmonds, **suffix**, **consolidate** |
| 分析完成自动跑 | `services/analysis_service/post_analysis.py` | tier, votes, prior, edmonds ← **缺后两个** |

后果（自动路径的树明显劣于手动路径，而两条路径本应产出同样的树）：
- 缺 `ConsolidatorSkill`：根节点偏多、反向层级未修正、孤儿子地点未被收养、无洲际保护；
- 缺 `SuffixNormalizer`：地名后缀变体（乌斯藏国界/乌斯藏国、石头城/都中）没合并。

⚠️ 这正是历史事故（`ConsolidatorSkill` 缺席导致 `tiers` 恒空两个月）的复发形态：
`app/core/startup_selfcheck.py` 只校验「这些 Skill 在全仓**某处**被 `add_skill` 过」，
不校验**每条管线**是否完整 —— 它能报出「6 个运行 Skill 已接线」，却漏掉这个洞。
「检查通过 ≠ 运行正确」的又一例。

修法：装配收进本模块，两条路径都调 `build_standard_orchestrator()`，
**结构上不可能再漂移**；配套 `tests/test_geo_pipeline_parity.py` 卡住回归。
"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)

from src.services.geo_skills.orchestrator import GeoOrchestrator

#: 标准管线的 tag 顺序。测试与自检都以它为准，改管线必须同时改这里。
STANDARD_SKILL_TAGS: tuple[str, ...] = (
    "tier",
    "votes",
    "prior",
    "edmonds",
    "suffix",
    "consolidate",
)


def build_standard_orchestrator(novel_id: str, novel_title: str = "") -> GeoOrchestrator:
    """装配标准层级重建管线（6 个 Skill，零 LLM、确定性、<1s）。

    ⚠️ 顺序有讲究，别随手调换：
    - `suffix`（SuffixNormalizer）必须**排在 Edmonds 之后**。v0.71.1 的教训：
      它的变体合并（乌斯藏国界→乌斯藏国、石头城→都中）需要有最终决定权；
      跑在 Edmonds 之前会被地名包含关系/投票权重重新覆盖掉。
    - `consolidate`（ConsolidatorSkill）在最后：归并根节点、修正反向层级、
      收养孤儿子地点、做洲际保护。

    技能模块用函数内延迟 import：与项目其余部分一致（避免环依赖、减少引擎冷启动开销）。
    """
    from src.services.geo_skills.tier_classifier import TierClassifier
    from src.services.geo_skills.vote_builder import VoteBuilder
    from src.services.geo_skills.knowledge_prior import KnowledgePrior
    from src.services.geo_skills.edmonds_resolver import EdmondsResolver
    from src.services.geo_skills.suffix_normalizer import SuffixNormalizer
    from src.services.geo_skills.consolidator_skill import ConsolidatorSkill

    orch = GeoOrchestrator(novel_id)
    orch.add_skill("tier", TierClassifier(novel_id))
    orch.add_skill("votes", VoteBuilder(novel_id))
    orch.add_skill("prior", KnowledgePrior(novel_title=novel_title))
    orch.add_skill("edmonds", EdmondsResolver())
    orch.add_skill("suffix", SuffixNormalizer())
    orch.add_skill("consolidate", ConsolidatorSkill())
    return orch
