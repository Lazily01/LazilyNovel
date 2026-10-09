"""ID-PLAN（计划性命名误入 canonical equality）回归。

96-22 反例：「他的名字也不叫许一乐了，应该叫何一乐。」是计划性命名
（故事未来的名字），审核器却给了 current+supported，别名「何一乐」
于是随投影进入 alias builder 的 canonical equality。

修复 = 仅已确立身份（当前实际称呼）进入 canonical equality：
identity 链接即使被判 supported，只有独立审核确认 established_reference 才能确立身份链接，
不是按命名模态字眼猜测。实际已改名与尚未实施的计划必须区分。
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from src.extraction.semantic_review import (  # noqa: E402
    MEMORY_CONTRACT_VERSION,
    claim_id,
    claim_identity,
    identity_link_established,
    project_semantic_fact,
)
from src.models.chapter_fact import (  # noqa: E402
    ChapterFact,
    CharacterFact,
    FactSemanticReview,
)

PLAN_QUOTE = "他的名字也不叫许一乐了，应该叫何一乐。"
ADDRESS_QUOTE = "许三观叫着乐儿的名字往家走。"


def _identity_review(subject: str, target: str, *, support_evidence: str, frame: str = "current",
                     verdict: str = "supported", category: str = "established_reference") -> FactSemanticReview:
    identity = claim_identity("identity", "该称呼指向同一人物", subject=subject, target=target,
                              narrative_frame=frame)
    return FactSemanticReview(claim_id=claim_id(identity), **identity,
                              support_evidence=support_evidence, verdict=verdict, category=category)


def _fact_with_aliases(aliases_reviews: list[FactSemanticReview]) -> ChapterFact:
    return ChapterFact(
        novel_id="qa",
        chapter_id=11,
        memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True,
        source_digest=hashlib.sha256(b"source").hexdigest(),
        present_characters=["一乐"],
        characters=[CharacterFact(name="一乐", new_aliases=["何一乐", "乐儿"])],
        semantic_reviews=aliases_reviews,
    )


# ── 判据本身 ──


def test_planned_naming_quote_is_not_established():
    review = _identity_review("一乐", "何一乐", support_evidence=PLAN_QUOTE, category="proposed_name")
    assert review.verdict == "supported"
    assert identity_link_established(review) is False


def test_future_frame_is_not_established():
    review = _identity_review("一乐", "何一乐", support_evidence=ADDRESS_QUOTE, frame="planned")
    assert identity_link_established(review) is False


def test_actual_address_is_established():
    review = _identity_review("一乐", "乐儿", support_evidence=ADDRESS_QUOTE)
    assert identity_link_established(review) is True


def test_uncertain_is_never_established():
    review = _identity_review("一乐", "乐儿", support_evidence=ADDRESS_QUOTE, verdict="uncertain")
    assert identity_link_established(review) is False


def test_current_address_is_not_confused_with_planning():
    """「只要叫他一声」是条件句不是计划命名，不得误杀。"""
    review = _identity_review("一乐", "乐儿", support_evidence="只要叫他一声，他就会回头。")
    assert identity_link_established(review) is True


# ── 投影门：别名不得借计划名进入 canonical equality ──


def test_projection_blocks_planned_alias_and_keeps_established():
    fact = _fact_with_aliases([
        _identity_review("一乐", "何一乐", support_evidence=PLAN_QUOTE, category="proposed_name"),
        _identity_review("一乐", "乐儿", support_evidence=ADDRESS_QUOTE),
    ])
    projected = project_semantic_fact(fact)
    assert projected.characters[0].new_aliases == ["乐儿"]


def test_unreviewed_alias_does_not_promote():
    fact = _fact_with_aliases([])  # 抽取给了别名但没有 supported 身份审核
    projected = project_semantic_fact(fact)
    assert projected.characters[0].new_aliases == []
