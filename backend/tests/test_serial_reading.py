"""连读回归以正文证据为准；计划不等于事实，软提醒不得直接改稿。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.core.database import Base
from app.services import chapter_v2_pipeline as v
from app.services.blueprint_service import save_story_blueprint
from app.services.blueprint_service._roll import roll_blueprint
from app.services.blueprint_service._schema import extract_chapter_card, normalize_chapter_card_input
from app.services.chapter_v2_state import get_v2_chapter_state
from app.services.continuity import check_continuity, future_locations, snapshot
from app.services.prose_hygiene_lint import recurring_phrases, scan_prose_slop
from app.services.story_progress import movement, planning_notes, similar_conflict, tracks_for
from shared.models.chapter import Chapter
from shared.models.story import Story


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Story(id=1, user_id=1, title="旧书", length_type="medium"))
        session.flush()
        yield session
    engine.dispose()


@pytest.mark.asyncio
async def test_writer_and_review_see_different_evidence(db):
    secret = "北塔密室"
    nodes = [
        {"number": 1, "name": "旧钟", "must_avoid": [f"不揭露{secret}"]},
        {"number": 2, "name": secret, "summary": "进入北塔密室"},
    ]
    bp = {"length_type": "medium", "acts": [{"chapters": nodes}]}
    save_story_blueprint(db, 1, bp)
    bible = {
        "protagonist": {"name": "钟平", "fear": "失去妹妹", "desire": "修好钟", "arc": "查明北塔密室"},
        "foreshadowing_plan": [
            {"setup_chapter": 1, "seed": "旧表", "payoff": "密信（复印件）藏在北塔密室", "payoff_chapter": 2}
        ],
    }
    with patch.object(v, "get_story_bible", return_value=bible):
        ctx = v.load_v2_chapter_context(db, 1, 1)
    ctx["memory_foreshadow_plan"] = "本章要埋的伏笔：「旧表」（后续约第2章回收：密信（复印件）藏在北塔密室"
    prompt = v.build_v2_draft_prompt(ctx, short_outline=[{"tag": "避让提示", "text": secret}])
    assert secret not in prompt and "旧表" in prompt and "失去妹妹" in prompt
    assert "修好钟" in prompt and len(v._SLIM_WRITER_SYSTEM) <= 1000
    assert secret not in v._strip_foreshadow_payoffs(ctx["memory_foreshadow_plan"])
    assert secret in v._current_seeds(bible, 2)
    with patch.object(v, "_complete_with_bounded_thinking", new=AsyncMock(return_value='{"findings":[]}')) as judge:
        await v.review_chapter_evidence(ctx, "他在门口仔细看着那块表。" * 6, SimpleNamespace())
        assert secret in judge.call_args.args[0][1]["content"]


def test_motivation_voice_and_author_override():
    bible = {"protagonist": {"name": "甲乙", "inner_conflict": "旧值", "drive": "护住亲人", "mannerism": "转动手腕"}}
    text = v._character_anchors({}, bible, [{"name": "甲乙", "innerConflict": "口是心非", "painPoint": "不再失约"}])
    assert "旧值" not in text and "口是心非" in text and "不再失约" in text
    assert "护住亲人" in text and "低频参考" in text


def test_conflict_needs_four_nonempty_dimensions():
    card = {"cause": "师父失踪", "choice": "隐瞒身份", "goal": "保护证人", "cost": "放弃继承权"}
    assert similar_conflict(card, card)
    assert not similar_conflict(card, {**card, "goal": ""})
    assert not similar_conflict({}, {})
    assert extract_chapter_card(normalize_chapter_card_input(card))["choice"] == "隐瞒身份"
    notes = planning_notes({}, [dict(card, number=1), dict(card, number=2)], 3, [])
    assert "四项" in notes[0]


def test_track_drift_and_rollback():
    bp = {"value_tracks": [{"name": "关系", "signals": ["和解"], "setbacks": ["决裂"]}]}
    track = tracks_for(bp)[0]
    assert movement(track, "两人没能和解。")["quote"] == ""
    assert movement(track, "他们和解。次日又决裂。")["direction"] == "倒退"
    notes = planning_notes(bp, [{"number": i, "summary": "游山"} for i in range(1, 5)], 4, ["访友"] * 3)
    assert any("近三章" in n for n in notes)
    assert any("大纲" in n for n in notes)


@pytest.mark.parametrize(
    "text", ["他听说了北塔密室。", "他准备走进北塔密室。", "“我走进北塔密室。”", "他没能走进北塔密室。"]
)
def test_place_mention_is_not_a_payoff(text):
    loc = future_locations([{"number": 7, "summary": "他走进北塔密室。"}], "")
    assert loc == {"北塔密室": 7}
    assert not check_continuity(text, [], [], loc)
    assert check_continuity("他走进北塔密室。", [], [], loc)[0]["category"] == "blueprint"


def test_state_transfers_and_same_name():
    prior = "保安老周站在门边。阿宁没穿外套。林青把账本交给阿宁。冷却还需两天。"
    assert "冷却" in snapshot(prior)
    body = "刑警老周抬眼。阿宁从外套内袋取出手表。林青怀里揣着账本。"
    issues = check_continuity(body, [prior], ["阿宁", "林青"], {})
    assert {x["title"] for x in issues} == {"核对称呼「老周」", "核对外套去向", "核对账本归属"}
    assert all(x["quote"] in body for x in issues)
    ok = "阿宁穿上外套。阿宁从外套内袋取出手表。林青取回账本。林青怀里揣着账本。"
    assert not check_continuity(ok, [prior], ["阿宁", "林青"], {})


def test_density_and_normalized_actions():
    texts = ["林青转了转左手腕。林青低头。" * 2, "林青又转下手腕。林青低头看路。"]
    assert {"转手腕", "林青低头"} <= {x["term"] for x in recurring_phrases(texts, ["林青"])}
    assert not recurring_phrases(["他抬手。", "他抬手。"])
    assert not recurring_phrases(["他抬手。" * 3, "他点头。"])
    found = scan_prose_slop(texts[1], texts[:1], ["林青"])["findings"]
    assert found and all(i["quote"] in texts[1] for i in found)


def test_saved_text_only_and_rebuild_on_edit(db):
    bp = {"length_type": "medium", "value_tracks": [{"name": "关系", "signals": ["和解"]}], "acts": []}
    save_story_blueprint(db, 1, bp)
    rows = [Chapter(story_id=1, chapter_number=n, novel_content="<p>他低头。</p>") for n in range(1, 5)]
    db.add_all(rows)
    db.flush()
    assert get_v2_chapter_state(db, 1, 2)["reading_report"] is None
    rows[3].novel_content = "<p>两人和解。</p>"
    report = get_v2_chapter_state(db, 1, 3)["reading_report"]
    assert report["start"] == 1 and "未找到变化" in str(report) and "和解" not in str(report)
    rows[1].novel_content = "<p>两人和解。</p>"
    assert "和解" in str(get_v2_chapter_state(db, 1, 3)["reading_report"])
    rolled = roll_blueprint(db, 1, bp)
    assert rolled["progress"]["recent_chapters"][1]["tracks"]["关系"]["quote"] == "两人和解"
    rows[1].novel_content = ""
    assert get_v2_chapter_state(db, 1, 3)["reading_report"] is None


def test_quantity_checks_distinguish_totals_and_ordinals():
    s = "三件当中有两件是好的。第四件在架子上。他掏出五张五十元的钞票。“货款已结。报酬，五百元。”"
    assert {f["title"] for f in check_continuity(s, [], [], {})} == {"序号超出前述数量", "核对现金张数与总额"}
    assert not check_continuity(s.replace("第四", "第三").replace("五百元", "二百五十元"), [], [], {})


@pytest.mark.asyncio
async def test_no_evidence_is_not_a_pass(db):
    ctx = v.load_v2_chapter_context(db, 1, 1)
    with (
        patch.object(
            v,
            "_complete_with_bounded_thinking",
            new=AsyncMock(return_value='{"findings":[{"description":"时间冲突","quote":"找不到的句子"}]}'),
        ),
        pytest.raises(v.UpstreamError, match="定位"),
    ):
        await v.review_chapter_evidence(ctx, "他向门口走去。" * 10, SimpleNamespace())


def test_state_evidence_keeps_container_and_quantity():
    from app.services.continuity import state_evidence

    facts = state_evidence("阿乔把三枚铜钱收进布袋。她脱下风衣。法术冷却还需三天。", ["阿乔"])
    coin = facts["items"][0]
    assert (coin["object"], coin["quantity"], coin["holder"], coin["container"]) == ("铜钱", "三枚", "阿乔", "布袋")
    assert facts["clothing"] == ["她脱下风衣"]
    assert "三天" in facts["conditions"][0]


def test_money_ledger_and_balance_arithmetic():
    from app.services.continuity import money_ledger

    sample = (
        "林夜与方婷约定佣金一万七千元。"
        "次日他收到定金三千元。"
        "他数出六张一百元的钞票付了6000元。"
        "手里还剩六千零三元，扣掉三百元复诊款，还剩五千七百元。"
    )
    ledger = money_ledger(sample)
    assert any(ln.startswith("[约定/预估]") and "一万七千元" in ln for ln in ledger)
    assert any(ln.startswith("[已收]") and "三千元" in ln for ln in ledger)
    assert "金额与凭证" in snapshot(sample)

    issues = check_continuity(sample, [], ["林夜", "方婷"], {})
    titles = {f["title"] for f in issues}
    assert "核对现金张数与总额" in titles

    bad_bal = "他卡里原有六千零三元，扣掉三百元复诊款，还剩四千七百元。"
    assert "核对余额加减" in {f["title"] for f in check_continuity(bad_bal, [], [], {})}
    good_bal = "他卡里原有六千零三元，扣掉三百元复诊款，还剩五千七百零三元。"
    assert not check_continuity(good_bal, [], [], {})
