"""终章目标必须有逐字正文证据，词面和模型自称通过都不够。"""
import json

import pytest

from app.services import final_chapter_review as review


SUMMARY = "高潮与反转：秦岚在废站发现哥哥遗物，揭示真相，停钟依旧静止。"
BODY = (
    "秦岚在废站值班室里发现已故哥哥留下的记事本，封面写着哥哥的名字。"
    "记事本记录了那晚的经过：哥哥为阻止站长篡改调度记录，主动躲进检修通道，"
    "后来被站长锁在里面，最终死于缺氧。停钟依旧静止，指针卡在三点十七分。"
)


def _answer(statuses, evidence):
    return json.dumps({"checks": [
        {"index": i, "status": status, "evidence": quote}
        for i, (status, quote) in enumerate(zip(statuses, evidence), 1)
    ]}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_final_goals_confirm_only_with_all_verbatim_proofs(monkeypatch):
    calls = 0

    async def complete(messages, _cfg, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            assert "证据复核员" in messages[0]["content"]
            return json.dumps({"checks": [
                {"index": i, "status": "confirmed"} for i in range(1, 4)
            ]})
        prompt = messages[0]["content"]
        assert "1. 秦岚在废站发现哥哥遗物" in prompt
        assert "2. 揭示真相" in prompt
        assert "3. 停钟依旧静止" in prompt
        return _answer(
            ["confirmed"] * 3,
            [
                "秦岚在废站值班室里发现已故哥哥留下的记事本",
                "哥哥为阻止站长篡改调度记录，主动躲进检修通道，后来被站长锁在里面",
                "停钟依旧静止，指针卡在三点十七分",
            ],
        )

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, BODY, object(), premise="哥哥失踪原因尚未揭开")
    assert result.confirmed
    assert calls == 2
    assert "终章目标有原文证据" in result.receipt()
    assert "全书闭环仍待人工核实" in result.receipt()


@pytest.mark.asyncio
async def test_final_goals_do_not_promote_keyword_or_invented_evidence(monkeypatch):
    calls = 0

    async def complete(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            return json.dumps({"checks": [{"index": 1, "status": "confirmed"}]})
        return _answer(
            ["confirmed", "confirmed", "unverified"],
            ["秦岚在废站值班室里发现已故哥哥留下的记事本", "哥哥已死于站长之手", ""],
        )

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, BODY, object())
    assert not result.confirmed
    assert [goal.confirmed for goal in result.goals] == [True, False, False]
    assert "揭示真相" in result.receipt()


@pytest.mark.asyncio
async def test_long_context_dump_is_not_a_verbatim_proof(monkeypatch):
    async def complete(*_args, **_kwargs):
        return _answer(
            ["confirmed", "unverified", "unverified"],
            [BODY, "", ""],
        )

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, BODY, object())
    assert not result.goals[0].confirmed


@pytest.mark.asyncio
async def test_independent_review_rejects_matching_quote_that_does_not_prove_goal(monkeypatch):
    calls = 0

    async def complete(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _answer(
                ["confirmed", "unverified", "unverified"],
                ["秦岚在废站值班室里发现已故哥哥留下的记事本", "", ""],
            )
        return json.dumps({"checks": [{"index": 1, "status": "unverified"}]})

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, BODY, object())
    assert calls == 2
    assert not any(goal.confirmed for goal in result.goals)


@pytest.mark.asyncio
async def test_final_review_missing_goal_or_invalid_json_fails_closed(monkeypatch):
    for raw in (_answer(["confirmed"], [BODY[:25]]), "not json"):
        async def complete(*_args, **_kwargs):
            return raw

        monkeypatch.setattr(review, "complete_chat", complete)
        result = await review.review_final_chapter(SUMMARY, BODY, object())
        assert not result.confirmed
        assert len(result.goals) == 3
        assert all(not goal.confirmed for goal in result.goals)


@pytest.mark.asyncio
async def test_distributed_letter_and_witness_prove_disappearance_not_relic(monkeypatch):
    body = (
        "秦岚在废站长椅底下拖出旧背包。她从背包里摸出折成四折的信。"
        "她认得这笔字——哥哥的字。"
        "信上写着：‘我欠了钱，怕拖累你们，三点十七分从后门离开。对不起。哥。’"
        "老陈说：‘那晚没有车，我看见他从后门走了。’"
        "挂钟的指针一动不动。"
    )
    evidence = [
        ["秦岚在废站长椅底下拖出旧背包。她从背包里摸出折成四折的信。", "她认得这笔字——哥哥的字。"],
        ["信上写着：‘我欠了钱，怕拖累你们，三点十七分从后门离开。对不起。哥。’", "老陈说：‘那晚没有车，我看见他从后门走了。’"],
        ["挂钟的指针一动不动。"],
    ]
    calls = 0

    async def complete(messages, _cfg, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            assert "1～3 条" in messages[0]["content"]
            return _answer(["confirmed"] * 3, evidence)
        prompt = messages[0]["content"]
        for quote in evidence[0] + evidence[1]:
            assert quote in prompt
        return json.dumps({"checks": [
            {"index": i, "status": "unverified" if i == 1 else "confirmed"}
            for i in range(1, 4)
        ]})

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, body, object())
    assert calls == 2
    assert [goal.confirmed for goal in result.goals] == [False, True, True]
    assert "欠了钱" in result.goals[1].evidence


@pytest.mark.asyncio
async def test_similar_new_ticket_is_not_a_relic_or_disappearance_answer(monkeypatch):
    body = (
        "秦岚在废站拾起一张新车票，红绳结和哥哥留下的旧票十分相似。"
        "她猜哥哥也许搭上了末班车，可那晚到底发生了什么仍无人知道。"
        "挂钟的指针一动不动。"
    )
    calls = 0

    async def complete(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _answer(
                ["confirmed", "confirmed", "confirmed"],
                [
                    ["秦岚在废站拾起一张新车票", "红绳结和哥哥留下的旧票十分相似"],
                    ["她猜哥哥也许搭上了末班车", "那晚到底发生了什么仍无人知道"],
                    ["挂钟的指针一动不动"],
                ],
            )
        return json.dumps({"checks": [
            {"index": 1, "status": "unverified"},
            {"index": 2, "status": "unverified"},
            {"index": 3, "status": "confirmed"},
        ]})

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, body, object())
    assert calls == 2
    assert [goal.confirmed for goal in result.goals] == [False, False, True]


@pytest.mark.asyncio
async def test_invented_quote_is_removed_before_independent_review(monkeypatch):
    calls = 0

    async def complete(messages, _cfg, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _answer(
                ["confirmed", "unverified", "unverified"],
                [["秦岚在废站值班室里发现已故哥哥留下的记事本", "哥哥亲口说他自愿离开"], [], []],
            )
        assert "哥哥亲口说他自愿离开" not in messages[0]["content"]
        return json.dumps({"checks": [{"index": 1, "status": "unverified"}]})

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, BODY, object())
    assert calls == 2
    assert not any(goal.confirmed for goal in result.goals)


@pytest.mark.asyncio
async def test_sparse_candidates_use_dense_reviewer_numbers(monkeypatch):
    calls = 0

    async def complete(messages, _cfg, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _answer(
                ["unverified", "confirmed", "confirmed"],
                [[], ["哥哥为阻止站长篡改调度记录，主动躲进检修通道"],
                 ["停钟依旧静止，指针卡在三点十七分"]],
            )
        prompt = messages[0]["content"]
        assert "1. 目标：揭示真相" in prompt
        assert "2. 目标：停钟依旧静止" in prompt
        return json.dumps({"checks": [
            {"index": 1, "status": "confirmed"},
            {"index": 2, "status": "confirmed"},
        ]})

    monkeypatch.setattr(review, "complete_chat", complete)
    result = await review.review_final_chapter(SUMMARY, BODY, object())
    assert [goal.confirmed for goal in result.goals] == [False, True, True]
