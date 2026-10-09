"""建书前的硬规则验收：只拦文本明确相反的规划，不猜人物意图。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.exceptions import BadRequest
from app.services.planning_guard import extract_author_hard_rules, validate_plan_consistency


DISTINCT_RULE = "两票绝非同一张。"
OLD_TICKET_RULE = "旧票B始终在抽屉，若要在废站月台出现，必须先从抽屉取出旧票B。"


def test_extracts_complete_original_hard_rule_sentences_without_desires():
    prompt = (
        "两票绝非同一张。\n"
        "旧票B始终在家中床头柜抽屉，必须先回家取回。\n"
        "她内心渴望让挂钟重新走动，但挂钟永远停在3点17分。"
    )
    assert extract_author_hard_rules(prompt) == [
        "两票绝非同一张。",
        "旧票B始终在家中床头柜抽屉，必须先回家取回。",
        "她内心渴望让挂钟重新走动，但挂钟永远停在3点17分。",
    ]


def _plan(*, premise: str = "", payoff: str = "", summary: str = "") -> tuple[dict, list[dict]]:
    bible = {
        "world_rules": [DISTINCT_RULE],
        "foreshadowing_plan": [{"seed": "两票来历", "payoff": payoff}],
    }
    outline = [{"volume": "第一卷", "chapters": [{"name": "车站", "summary": summary}]}]
    return {"premise": premise, "bible": bible}, outline


def test_direct_same_ticket_reveal_is_blocked_with_source_paths():
    plan, outline = _plan(payoff="最终揭晓：两票原是一张，只是穿越了时间。")
    findings = validate_plan_consistency(
        bible=plan["bible"], outline=outline, premise=plan["premise"],
    )
    assert any(
        f["code"] == "distinct_entities_merged" and f["severity"] == "error"
        and f["path"] == "bible.foreshadowing_plan[0].payoff"
        and "两票原是一张" in f["evidence"] and "绝非同一张" in f["rule"]
        for f in findings
    )


def test_one_of_two_tickets_lost_is_not_claim_of_same_identity():
    plan, outline = _plan(summary="两票中遗失一张，只剩旧票作为线索。")
    findings = validate_plan_consistency(bible=plan["bible"], outline=outline)
    assert not [f for f in findings if f["severity"] == "error"]


def test_old_ticket_cannot_appear_at_station_without_home_retrieval():
    plan, outline = _plan(premise="旧票B离奇出现在废站月台，她必须取回。")
    findings = validate_plan_consistency(
        bible=plan["bible"], outline=outline, premise=plan["premise"],
        author_prompt=OLD_TICKET_RULE,
    )
    assert any(
        f["code"] == "entity_without_prerequisite" and f["severity"] == "error"
        and f["path"] == "premise" and "离奇出现在废站月台" in f["evidence"]
        for f in findings
    )


def test_retrieving_an_unrelated_item_does_not_excuse_missing_old_ticket():
    plan, outline = _plan(
        premise="她回家从抽屉取出地图；旧票B离奇出现在废站月台，她必须取回。",
    )
    findings = validate_plan_consistency(
        bible=plan["bible"], outline=outline, premise=plan["premise"],
        author_prompt=OLD_TICKET_RULE,
    )
    assert any(f["code"] == "entity_without_prerequisite" for f in findings)


def test_later_retrieval_cannot_excuse_earlier_station_appearance():
    outline = [{"volume": "第一卷", "chapters": [
        {"name": "第一章", "summary": "旧票B离奇出现在废站月台。"},
        {"name": "第二章", "summary": "她回家从抽屉取出旧票B。"},
    ]}]
    findings = validate_plan_consistency(
        bible={"world_rules": [OLD_TICKET_RULE]}, outline=outline,
    )
    assert any(
        f["code"] == "entity_without_prerequisite" and f["severity"] == "error"
        and f["path"] == "outline[0].chapters[0].summary"
        for f in findings
    )


def test_same_sentence_home_retrieval_must_precede_station_claim():
    before = "她回家从抽屉取出旧票B，随后旧票B出现在废站月台。"
    after = "旧票B出现在废站月台，她才回家从抽屉取出旧票B。"
    bible = {"world_rules": [OLD_TICKET_RULE]}
    assert not [f for f in validate_plan_consistency(bible=bible, outline=[], premise=before)
                if f["severity"] == "error"]
    assert any(f["severity"] == "error" for f in validate_plan_consistency(
        bible=bible, outline=[], premise=after,
    ))


def test_original_prompt_alone_can_define_the_distinct_ticket_rule():
    findings = validate_plan_consistency(
        bible={"foreshadowing_plan": [{"payoff": "两票原是一张"}]},
        outline=[], author_prompt="两票绝非同一张。",
    )
    assert any(f["code"] == "distinct_entities_merged" for f in findings)


def test_generated_world_rule_cannot_reverse_author_ticket_identity():
    findings = validate_plan_consistency(
        bible={"world_rules": ["两票原是一张，可以重叠穿越时间。"]},
        outline=[], author_prompt="两票绝非同一张。",
    )
    assert any(
        f["code"] == "distinct_entities_merged" and f["path"] == "bible.world_rules[0]"
        for f in findings
    )


def test_server_draft_prompt_wins_only_for_matching_wizard_outline():
    from app.routers.ai import ApplyOutlineIn, _author_prompt_for_apply

    outline = [{"volume": "第一卷", "chapters": [{"name": "初识", "summary": "起始"}]}]
    payload = ApplyOutlineIn(
        title="票的故事", outline=outline, author_prompt="客户端传来的另一条规则",
    )
    draft = SimpleNamespace(kind="gen_wizard", payload=json.dumps({
        "prompt": "两票绝非同一张", "outline": {"title": "票的故事", "outline": outline},
    }))
    assert _author_prompt_for_apply(payload, draft) == "两票绝非同一张"
    payload.outline = [{"volume": "第二卷", "chapters": []}]
    assert _author_prompt_for_apply(payload, draft) == "客户端传来的另一条规则"


@pytest.mark.parametrize("summary", [
    "她把两张票并排拼合线索，确认它们仍是不同的两张票。",
    "她一度误以为两票原是一张，后来核对纸纹证实它们绝非同一张。",
    "她回家从抽屉取出旧票B，带到废站月台核对。",
])
def test_ambiguous_or_bridged_plans_are_not_hard_blocked(summary: str):
    plan, outline = _plan(summary=summary)
    findings = validate_plan_consistency(
        bible=plan["bible"], outline=outline, premise=plan["premise"],
        author_prompt=OLD_TICKET_RULE,
    )
    assert not [f for f in findings if f["severity"] == "error"]


def test_wish_for_clock_to_move_is_not_a_factual_violation():
    plan, outline = _plan(summary="她发现挂钟始终停在3点17分。")
    plan["bible"]["world_rules"].append("挂钟永远停在3点17分，指针不再走动。")
    plan["bible"]["protagonist"] = {"desire": "让停钟重新走动，找回哥哥。"}
    findings = validate_plan_consistency(
        bible=plan["bible"], outline=outline, premise=plan["premise"],
    )
    assert not [f for f in findings if f["severity"] == "error"]


@pytest.mark.asyncio
async def test_create_story_rejects_conflict_before_first_db_write():
    from app.services.story_bootstrap import create_story_from_outline

    class NoWriteDB:
        def add(self, *_args):
            pytest.fail("冲突规划不得触碰作品数据库")

        def flush(self):
            pytest.fail("冲突规划不得分配作品 ID")

    bible = {"world_rules": [DISTINCT_RULE], "foreshadowing_plan": [
        {"seed": "两张票", "payoff": "两票原是一张"},
    ]}
    outline = [{"volume": "第一卷", "chapters": [{"name": "初识", "summary": "两票原是一张"}]}]
    with pytest.raises(BadRequest, match="规划与硬规则冲突") as exc:
        await create_story_from_outline(
            NoWriteDB(), SimpleNamespace(id=1), title="测试书", outline_vols=outline,
            bible=bible,
        )
    assert exc.value.detail["findings"][0]["code"] == "distinct_entities_merged"


@pytest.mark.parametrize("subject,claim", [
    ("两枚玉佩", "两枚玉佩其实是同一枚"),
    ("两把古剑", "两把古剑原是同一把"),
    ("苏明与苏亮", "苏亮和苏明其实是同一个人"),
])
def test_distinct_rules_bind_their_own_entities(subject, claim):
    result = validate_plan_consistency(bible={}, outline=[], author_prompt=subject+"绝非同一实体。", premise=claim)
    assert any(f["code"] == "distinct_entities_merged" for f in result)


def test_unrelated_merge_does_not_violate_another_entity_rule():
    result = validate_plan_consistency(bible={}, outline=[], author_prompt="两张车票绝非同一张。", premise="两把古剑其实是同一把神器。")
    assert not result


@pytest.mark.parametrize("entity,origin,target", [
    ("灵珠", "宝库", "祭坛"), ("密钥", "保险箱", "控制室"), ("旧票B", "抽屉", "车站"),
])
def test_location_rules_are_derived_from_author_input(entity, origin, target):
    rule = f"{entity}始终在{origin}，若要在{target}出现，必须先从{origin}取出{entity}。"
    good = f"从{origin}取出{entity}，{entity}出现在{target}。"
    bad = f"从{origin}取出地图，{entity}出现在{target}。"
    assert not validate_plan_consistency(bible={}, outline=[], author_prompt=rule, premise=good)
    assert any(f["code"] == "entity_without_prerequisite" for f in validate_plan_consistency(bible={}, outline=[], author_prompt=rule, premise=bad))


@pytest.mark.parametrize("rule,claim", [
    ("挂钟永远停在三点十七分。", "挂钟重新开始走动，指针转了一圈。"),
    ("宝石永远保持红色。", "宝石变成蓝色。"),
    ("封印永不开启。", "封印终于开启。"),
])
def test_immutable_states_are_actually_checked(rule, claim):
    assert any(f["code"] == "immutable_state_changed" for f in validate_plan_consistency(bible={}, outline=[], author_prompt=rule, premise=claim))
    assert not [f for f in validate_plan_consistency(bible={}, outline=[], author_prompt=rule, premise="她希望"+claim) if f["severity"] == "error"]


def test_all_rules_checked_not_just_first():
    result = validate_plan_consistency(bible={}, outline=[], author_prompt="两把古剑绝非同一把。两枚玉佩绝非同一枚。", premise="两枚玉佩是同一枚。")
    assert any(f["code"] == "distinct_entities_merged" for f in result)


def test_unparsed_location_constraint_is_reported_not_silently_passed():
    result = validate_plan_consistency(bible={}, outline=[], author_prompt="灵珠始终在宝库，除非举行仪式。")
    assert result[0]["code"] == "hard_rule_unparsed"
    assert result[0]["severity"] == "warning"
