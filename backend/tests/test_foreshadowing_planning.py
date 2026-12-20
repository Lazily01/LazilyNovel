"""规划种子能供写作参考，但不能冒充正文已经埋下的伏笔。"""

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.db import entity_override_store  # noqa: E402
from src.models.chapter_fact import ChapterFact  # noqa: E402
from src.services import foreshadowing_service  # noqa: E402


@pytest.mark.asyncio
async def test_written_foreshadowing_excludes_planning_seed(monkeypatch):
    facts = [
        ChapterFact(
            novel_id="130", chapter_id=0,
            foreshadowing=[
                {"name": "隐藏身份", "content": "计划第1章埋下", "status": "pending"},
                {"name": "尚未写到的密信", "content": "计划第4章埋下", "status": "pending"},
            ],
        ),
        ChapterFact(
            novel_id="130", chapter_id=1,
            foreshadowing=[
                {"name": "隐藏身份", "content": "主角遮住面容", "status": "pending"},
            ],
        ),
    ]

    async def load_facts(*_args, chapter_end=None):
        return [f for f in facts if chapter_end is None or f.chapter_id <= chapter_end]

    async def no_overrides(*_args):
        return []

    monkeypatch.setattr(foreshadowing_service, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    foreshadowing_service.invalidate_fs_cache("130")

    planned = await foreshadowing_service.get_foreshadowing_list("130")
    written = await foreshadowing_service.get_foreshadowing_list("130", include_planned=False)

    assert {item["name"] for item in planned} == {"隐藏身份", "尚未写到的密信"}
    assert [(item["name"], item["first_chapter"], item["chapter_count"]) for item in written] == [
        ("隐藏身份", 1, 1),
    ]


@pytest.mark.asyncio
async def test_first_written_mention_cannot_auto_pay_off_a_planned_foreshadow(monkeypatch):
    """规划章 0 不算正文埋设；首次正文提及即 paid_off 属高风险模型误判。"""
    name = "广播报时内容重复出现"
    facts = [
        ChapterFact(
            novel_id="131", chapter_id=0,
            foreshadowing=[{"name": name, "content": "计划第2章埋，第3章收", "status": "pending"}],
        ),
        ChapterFact(
            novel_id="131", chapter_id=2,
            foreshadowing=[{"name": name, "content": "广播首次报出异常时间，失踪时间仍未确认", "status": "paid_off"}],
        ),
    ]

    async def load_facts(*_args, chapter_end=None):
        return [f for f in facts if chapter_end is None or f.chapter_id <= chapter_end]

    async def no_overrides(*_args):
        return []

    monkeypatch.setattr(foreshadowing_service, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    foreshadowing_service.invalidate_fs_cache("131")

    for include_planned in (True, False):
        rows = await foreshadowing_service.get_foreshadowing_list(
            "131", include_planned=include_planned,
        )
        # Keep an existing planning seed when requested, but do not fabricate a
        # prose seed solely from a paid_off record with no valid prior target.
        expected = [(name, "pending")] if include_planned else []
        assert [(r["name"], r["status"]) for r in rows] == expected

    # 只有先前提及仍不足以证明回收：旧事实缺少目标、版本和引句时必须待核。
    facts.append(ChapterFact(
        novel_id="131", chapter_id=3,
        foreshadowing=[{"name": name, "content": "第3章确认了报时与失踪的因果", "status": "paid_off"}],
    ))
    foreshadowing_service.invalidate_fs_cache("131")
    rows = await foreshadowing_service.get_foreshadowing_list("131", include_planned=False)
    assert rows == []
    facts.pop()

    # 有更早的正文埋设才允许后续章节的自动 paid_off；作者手动判定不受门槛限制。
    facts.insert(1, ChapterFact(
        novel_id="131", chapter_id=1,
        foreshadowing=[{"name": name, "content": "提前出现过异常报时", "status": "pending"}],
    ))
    foreshadowing_service.invalidate_fs_cache("131")
    rows = await foreshadowing_service.get_foreshadowing_list("131", include_planned=False)
    assert rows[0]["status"] == "pending"

    async def manual_payoff(*_args):
        return [{
            "override_type": "foreshadowing_status",
            "override_key": name,
            "override_json": {"status": "paid_off"},
        }]

    monkeypatch.setattr(entity_override_store, "load_overrides", manual_payoff)
    foreshadowing_service.invalidate_fs_cache("131")
    rows = await foreshadowing_service.get_foreshadowing_list("131", include_planned=False)
    assert rows[0]["status"] == "paid_off"
    facts.pop(1)


@pytest.mark.asyncio
async def test_long_descriptions_do_not_merge_identity_without_explicit_reference(monkeypatch):
    description = "旧车站时钟停在三点十七分，暗示哥哥失踪与时间异常有关"
    facts = [
        ChapterFact(
            novel_id="131", chapter_id=1,
            foreshadowing=[{"name": "停摆的钟", "content": description}],
        ),
        ChapterFact(
            novel_id="131", chapter_id=2,
            foreshadowing=[{"name": "车站时间线索", "content": description}],
        ),
    ]

    async def load_facts(*_args, chapter_end=None):
        return [f for f in facts if chapter_end is None or f.chapter_id <= chapter_end]

    async def no_overrides(*_args):
        return []

    monkeypatch.setattr(foreshadowing_service, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    foreshadowing_service.invalidate_fs_cache("131")

    written = await foreshadowing_service.get_foreshadowing_list("131", include_planned=False)
    assert len(written) == 2
    assert {item["canonical_id"] for item in written} == {"131:1:停摆的钟", "131:2:车站时间线索"}

    prior = await foreshadowing_service.get_foreshadowing_list(
        "131", include_planned=False, chapter_end=1,
    )
    assert [(item["name"], item["last_chapter"]) for item in prior] == [("停摆的钟", 1)]


@pytest.mark.asyncio
async def test_world_state_at_old_chapter_does_not_use_future_payoff(monkeypatch):
    from app.services import ab_memory, foreshadow_sync, memory_facts

    facts = [
        ChapterFact(
            novel_id="132", chapter_id=1,
            foreshadowing=[{"name": "密信", "content": "拾到密信", "status": "pending"}],
        ),
        ChapterFact(
            novel_id="132", chapter_id=2,
            foreshadowing=[{"name": "密信", "content": "打开密信", "status": "paid_off"}],
        ),
    ]

    texts = {1: "拾到密信", 2: "打开密信，信中解释了身世。"}
    for fact in facts:
        fact.source_digest = foreshadowing_service.source_digest(texts[fact.chapter_id])
    fs = facts[1].foreshadowing[0]
    fs.payoff_of = "132:1:密信"
    fs.payoff_evidence = texts[2]
    fs.resolution = "解答身世"
    fs.payoff_reviewed = True
    fs.payoff_source_digest = facts[0].source_digest
    async def source_texts(*_args):
        return texts
    monkeypatch.setattr(foreshadowing_service, "_load_source_texts", source_texts)

    async def load_facts(*_args, chapter_end=None, **_kwargs):
        return [f for f in facts if chapter_end is None or f.chapter_id <= chapter_end]

    async def no_overrides(*_args):
        return []

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(foreshadowing_service, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    monkeypatch.setattr(memory_facts, "_load_fact_corrections", no_overrides)
    monkeypatch.setattr(
        foreshadow_sync, "reconcile_with_blueprint",
        lambda _id, items, **_kwargs: items,
    )
    monkeypatch.setattr(ab_memory, "memory_cut_enabled", lambda _id: False)
    monkeypatch.setattr(ab_memory, "log_event", lambda *_args, **_kwargs: None)
    foreshadowing_service.invalidate_fs_cache("132")

    chapter_one = await memory_facts.get_story_world_state(
        132, chapter_end=1, include_planned_foreshadowing=False,
    )
    chapter_two = await memory_facts.get_story_world_state(
        132, chapter_end=2, include_planned_foreshadowing=False,
    )
    assert chapter_one["foreshadowing"][0]["latest_status"] == "pending"
    assert chapter_two["foreshadowing"][0]["latest_status"] == "paid_off"
