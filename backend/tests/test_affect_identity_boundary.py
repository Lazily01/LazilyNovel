"""CB-01（无源身份的影响观察）回归。

QA148 反例（consumer-boundary-review.json）：参与者复核拒绝无源候选绑定并把
未实名者本地化（陈姓司机 → 司机（第1章未实名））之后，「陈姓司机」这个
未过身份解析的名字仍以态度 target（江砚·戒备，uncertain）和僵尸候选载体
（陈姓司机·认可江砚，supported）活在投影与写作锚点里。

修复 = 未落在已验证身份上的 affect 不进入活投影：
- 生产侧：review_participants 提交前剔除（诊断保留，paid 原始记录不动）；
- 读取侧：project_semantic_fact 对已过审事实再过滤一次（存量数据免重抽）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from src.extraction.participant_review import _strip_unresolved_affect  # noqa: E402
from src.extraction.semantic_review import (  # noqa: E402
    MEMORY_CONTRACT_VERSION,
    collect_claims,
    project_semantic_fact,
)
from src.models.chapter_fact import (  # noqa: E402
    ChapterFact,
    CharacterAttitudeFact,
    CharacterEmotionFact,
    CharacterFact,
    FactSemanticReview,
)


def _qa148_like_fact() -> ChapterFact:
    """按 QA148 第 1 章的真实形态构造：协议完整、危险 affect 被 supported。"""
    fact = ChapterFact(
        novel_id="148",
        chapter_id=1,
        memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True,
        present_characters=["江砚", "司机", "人影"],
        characters=[
            CharacterFact(
                name="江砚",
                emotions=[CharacterEmotionFact(label="警觉", evidence="他皱了下眉，没动。",
                                               narrative_frame="current")],
                attitudes=[CharacterAttitudeFact(target="陈姓司机", label="戒备",
                                                 evidence="江砚盯着他看了两秒。",
                                                 narrative_frame="current")],
            ),
            # 被拒绝的候选：留在 characters 里，但不在在场名单（僵尸载体）。
            CharacterFact(
                name="陈姓司机",
                emotions=[CharacterEmotionFact(label="无奈", evidence="司机叹了口气。",
                                               narrative_frame="current")],
                attitudes=[CharacterAttitudeFact(target="江砚", label="认可",
                                                 evidence="司机点了点头。",
                                                 narrative_frame="current")],
            ),
        ],
        # 本地化后的未实名者：身份有源（在场），态度对象指向已验证的江砚。
        local_participants=[
            CharacterFact(
                name="司机（第1章未实名）",
                attitudes=[CharacterAttitudeFact(target="江砚", label="认可",
                                                 evidence="司机点了点头。",
                                                 narrative_frame="current")],
            ),
        ],
    )
    claims = collect_claims(fact)
    fact.semantic_reviews = [
        FactSemanticReview(claim_id=cid, **{k: v for k, v in claim.items() if k != "id"},
                           verdict="supported")
        for cid, claim in ((c["id"], c) for c in claims)
    ]
    return fact


# ── 读取侧：project_semantic_fact ──


def test_projection_drops_unresolved_attitude_target():
    projected = project_semantic_fact(_qa148_like_fact())
    jiangyan = next(c for c in projected.characters if c.name == "江砚")
    assert jiangyan.attitudes == [], "指向未解析身份「陈姓司机」的态度不得出现在活投影"
    assert [e.label for e in jiangyan.emotions] == ["警觉"]


def test_projection_strips_zombie_candidate_affect():
    projected = project_semantic_fact(_qa148_like_fact())
    zombie = next(c for c in projected.characters if c.name == "陈姓司机")
    assert zombie.emotions == [] and zombie.attitudes == [], "不在在场名单的残留候选不得携带影响"


def test_projection_keeps_verified_local_attitude():
    projected = project_semantic_fact(_qa148_like_fact())
    driver = next(c for c in projected.local_participants if c.name == "司机（第1章未实名）")
    assert [a.target for a in driver.attitudes] == ["江砚"], "本地化身份 + 已验证对象应保留"


# ── 生产侧：participant_review 提交前剔除 ──


def test_strip_unresolved_affect_mutates_proposal_in_place():
    fact = _qa148_like_fact()
    _strip_unresolved_affect(fact, fact.chapter_id)
    jiangyan = next(c for c in fact.characters if c.name == "江砚")
    zombie = next(c for c in fact.characters if c.name == "陈姓司机")
    driver = next(c for c in fact.local_participants if c.name == "司机（第1章未实名）")
    assert jiangyan.attitudes == []
    assert zombie.emotions == [] and zombie.attitudes == []
    assert [a.target for a in driver.attitudes] == ["江砚"]


def test_strip_unresolved_affect_resolves_scoped_local_names():
    """在场名单是本地化前的名字（司机），条目是本地化后的（司机（第N章未实名））——两边要能对上。"""
    fact = ChapterFact(
        novel_id="qa",
        chapter_id=3,
        present_characters=["周航", "司机"],
        local_participants=[CharacterFact(name="司机（第3章未实名）")],
        characters=[CharacterFact(name="周航")],
    )
    _strip_unresolved_affect(fact, 3)
    assert fact.local_participants[0].emotions is None
    assert fact.local_participants[0].attitudes is None or fact.local_participants[0].attitudes == []
