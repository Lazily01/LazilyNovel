"""A whole-chapter reread corrects endpoint/actor/frame, using exact source."""
from src.extraction.chapter_fact_extractor.review_details import apply_review_details
from src.models.chapter_fact import ChapterFact


def test_reread_corrects_action_actor_and_later_attitude_with_source():
    body = "周航请沈宁弹一曲。沈宁坐下来弹琴。周航起初盯着沈宁，后来笑着给他倒水。"
    fact = ChapterFact(novel_id="qa", chapter_id=1,
        characters=[{"name": "周航", "emotions": [], "attitudes": [{"target": "沈宁", "label": "戒备",
                       "evidence": body, "narrative_frame": "current"}]}, {"name": "沈宁"}],
        present_characters=["周航", "沈宁"],
        events=[{"summary": "周航为沈宁演奏", "actor": "周航", "participants": ["周航", "沈宁"],
                 "type": "社交", "evidence": body, "narrative_frame": "current"}])
    apply_review_details(fact, {
        "event_corrections": [{"index": 0, "summary": "沈宁应周航请求演奏", "actor": "沈宁",
            "participants": ["周航", "沈宁"], "location": None,
            "evidence": "沈宁坐下来弹琴。", "narrative_frame": "current"}],
        "affect_updates": [{"name": "周航", "emotions": [], "attitudes": [
            {"target": "沈宁", "label": "关心", "evidence": "周航起初盯着沈宁，后来笑着给他倒水。",
             "narrative_frame": "current", "basis": "behavior"}]}],
    }, body)
    assert fact.events[0].actor == "沈宁"
    assert fact.events[0].summary == "沈宁应周航请求演奏"
    assert fact.characters[0].attitudes[0].label == "关心"
    assert fact.characters[0].attitudes[0].evidence in body


def test_reread_keeps_current_and_reported_scenes_separate():
    body = "晨光落在家里的桌上。护士说父亲昨夜在医院醒过。"
    fact = ChapterFact(novel_id="qa", chapter_id=1)
    apply_review_details(fact, {"scene_contexts": [
        {"narrative_frame": "current", "time": "晨光", "time_evidence": "晨光落在家里的桌上。",
         "location": "家里", "location_evidence": "晨光落在家里的桌上。"},
        {"narrative_frame": "reported", "time": "昨夜", "time_evidence": "护士说父亲昨夜在医院醒过。",
         "location": "医院", "location_evidence": "护士说父亲昨夜在医院醒过。"},
    ]}, body)
    assert [scene.narrative_frame for scene in fact.scene_contexts] == ["current", "reported"]


def test_invalid_optional_affect_update_preserves_good_data_and_review_flag():
    body = "周航很平静。"
    fact = ChapterFact(novel_id="qa", chapter_id=1,
        characters=[{"name": "周航", "affect_review_needed": True,
                     "emotions": [{"label": "平静", "evidence": body, "narrative_frame": "current"}], "attitudes": []}])
    apply_review_details(fact, {"affect_updates": [{"name": "周航", "emotions": [{"label": None}], "attitudes": []}]}, body)
    assert fact.characters[0].emotions[0].label == "平静"
    assert fact.characters[0].affect_review_needed
