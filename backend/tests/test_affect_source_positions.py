"""Repeated quotes cannot collapse separate observations or reorder endpoints."""
from src.extraction.chapter_fact_extractor.source_evidence import restore_source_quotes
from src.extraction.post_validate import apply_deterministic_fixes
from src.models.chapter_fact import ChapterFact


def test_repeated_quote_uses_selected_line_and_keeps_both_observations():
    body = "周航笑了。\n周航皱起眉头。\n周航笑了。"
    observations = [{"label": "喜悦", "evidence": "周航笑了。", "evidence_line": 3, "narrative_frame": "current"},
                    {"label": "不安", "evidence": "周航皱起眉头。", "evidence_line": 2, "narrative_frame": "current"},
                    {"label": "喜悦", "evidence": "周航笑了。", "evidence_line": 1, "narrative_frame": "current"}]
    raw = {"characters": [{"name": "周航", "emotions": observations}]}
    restore_source_quotes(raw, body)
    fact = ChapterFact(novel_id="qa", chapter_id=1, **raw)
    result = apply_deterministic_fixes(fact, body).characters[0]
    assert [value.label for value in result.emotions] == ["喜悦", "不安", "喜悦"]
    assert [value.source_start for value in result.emotions] == [0, 6, 14]


def test_ambiguous_legacy_quote_is_pending_and_preserves_declared_order():
    body = "周航笑了。\n周航皱起眉头。\n周航笑了。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[{"name": "周航", "emotions": [
        {"label": "不安", "evidence": "周航皱起眉头。", "narrative_frame": "current"},
        {"label": "喜悦", "evidence": "周航笑了。", "narrative_frame": "current", "source_start": 999}]}])
    result = apply_deterministic_fixes(fact, body).characters[0]
    assert result.affect_review_needed
    assert [value.label for value in result.emotions] == ["不安", "喜悦"]
    assert result.emotions[-1].source_start is None


def test_ambiguous_repeated_same_label_is_not_deduplicated_across_a_change():
    body = "周航笑了。\n周航皱起眉头。\n周航笑了。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[{"name": "周航", "emotions": [
        {"label": "喜悦", "evidence": "周航笑了。", "narrative_frame": "current"},
        {"label": "不安", "evidence": "周航皱起眉头。", "narrative_frame": "current"},
        {"label": "喜悦", "evidence": "周航笑了。", "narrative_frame": "current"}]}])
    result = apply_deterministic_fixes(fact, body).characters[0]
    assert [value.label for value in result.emotions] == ["喜悦", "不安", "喜悦"]
    assert result.affect_review_needed
