"""「写到第 N 章」必须逐章、可恢复，不能靠 agent 自行决定调用顺序。"""
from __future__ import annotations

import pytest

from app.core.database import Base, SessionLocal, engine
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools import write_through
from shared.models.chapter import Chapter
from shared.models.story import Story


@pytest.fixture(autouse=True)
def _fresh_db():
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _patch_states(monkeypatch, fake_state):
    monkeypatch.setattr(write_through, "_chapter_state", fake_state)
    monkeypatch.setattr(
        write_through,
        "_chapter_state_map",
        lambda story_id, max_chapter: {
            number: fake_state(story_id, number)
            for number in range(1, max_chapter + 1)
        },
    )


@pytest.mark.parametrize(
    ("message", "target"),
    [
        ("帮我写到第10章", 10),
        ("继续生成到第十章", 10),
        ("写到第1章", 1),
        ("能不能写到第10章？", None),
        ("请问写到第10章吗？", None),
        ("能否写到第10章？", None),
        ("把蓝图写到第10章", None),
        ("按照蓝图写到第10章", 10),
        ("不要写到第10章", None),
        ("请按蓝图写到第10章；已写章节跳过，不要覆盖。", 10),
        ("帮我生成第10章", None),
        ("只读分析写到第10章的效果", None),
        ("请分析一下：写到第10章的效果", None),
        ("讨论一下：写到第10章会怎样", None),
        ('请解释“写到第10章”这个指令', None),
        ("例子：```\n写到第10章\n```", None),
        ("请按蓝图写到第10章，不改已有章。", 10),
    ],
)
def test_parse_write_through_target(message, target):
    assert write_through.parse_write_through_target(message) == target


@pytest.mark.parametrize(
    ("message", "count"),
    [
        ("写10章", 10),
        ("一键写10章", 10),
        ("让它一下写10章", 10),
        ("连写十章正文", 10),
        ("帮我生成 3 章", 3),
        ("请连续写5章正文", 5),
        ("写十集", 10),
        ("写10章，写完检测，有问题就修改", 10),
        ("写10章，写完后检测每章的硬性项是否通过", 10),
        ("写10章，我看看效果", 10),
        ("写第10章", None),
        ("能不能写10章？", None),
        ("请分析一下：写10章会怎样？", None),
        ("讨论一下：写10章的效果", None),
        ("不要写10章", None),
    ],
)
def test_parse_write_through_count(message, count):
    assert write_through.parse_write_through_count(message) == count


@pytest.mark.asyncio
async def test_write_through_count_mode_writes_exactly_next_ten(monkeypatch):
    states = {number: "planned" for number in range(1, 11)}
    calls: list[int] = []

    def fake_state(_story_id, chapter_number):
        return states.get(chapter_number, "unplanned")

    async def fake_write(ctx, chapter_number):
        calls.append(chapter_number)
        states[chapter_number] = "written"
        ctx.deps.turn_committed_chapters.add(chapter_number)
        return f"第{chapter_number}章已写入"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [
        event async for event in write_through.stream_write_through(
            _ConvDeps(story_id=1), 0, count=10,
        )
    ]

    assert calls == list(range(1, 11))
    assert events[-1]["type"] == "delta"
    assert "本轮新写 10 章" in events[-1]["text"]
    assert "正文已保存到第10章" in events[-1]["text"]


@pytest.mark.asyncio
async def test_mixed_check_and_revise_request_is_reported_not_silently_dropped(monkeypatch):
    state = "planned"

    def fake_state(_story_id, chapter_number):
        return state if chapter_number == 1 else "unplanned"

    async def fake_write(_ctx, _chapter_number):
        nonlocal state
        state = "written"
        return "已写完第1章；交付清单硬性未达标 1 项"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    deps = _ConvDeps(story_id=1, user_message="写1章，写完检测，有问题就修改")
    events = [
        event async for event in write_through.stream_write_through(deps, 1, count=1)
    ]

    summary = events[-1]["text"]
    assert "逐章已执行交付契约与机械自检" in summary
    assert "后置改稿已并入单章写作流水线" in summary
    assert "第1章有未达标或待核项" in summary


@pytest.mark.asyncio
async def test_script_batch_uses_episode_unit_in_progress_and_summary(monkeypatch):
    states = {number: "planned" for number in range(1, 11)}
    calls: list[int] = []

    def fake_state(_story_id, chapter_number):
        return states.get(chapter_number, "unplanned")

    def fake_unit(_story_id):
        return "集"

    async def fake_write(_ctx, chapter_number):
        calls.append(chapter_number)
        states[chapter_number] = "written"
        return f"已写完第{chapter_number}集"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "_story_unit", fake_unit)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [
        event async for event in write_through.stream_write_through(
            _ConvDeps(story_id=1), 0, count=10,
        )
    ]

    starts = [event for event in events if event["type"] == "tool_start"]
    assert calls == list(range(1, 11))
    assert starts[0]["message"] == "正在撰写第 1/10 集（全书第 1 集）…"
    assert "本轮新写 10 集" in events[-1]["text"]
    assert "第10集" in events[-1]["text"]


def test_chapter_state_requires_a_real_plan_and_skips_written():
    with SessionLocal() as db:
        story = Story(
            user_id=1, title="顺写测试",
            plots=[
                {"id": "1", "parentId": None, "order": 0, "text": "第一章：有人走进旧站"},
                {"id": "2", "parentId": None, "order": 1, "text": "第二章"},
            ],
        )
        db.add(story)
        db.commit()
        story_id = story.id
        db.add(Chapter(
            user_id=1, story_id=story_id, chapter_number=2,
            title="第二章", novel_content="<p>已经写过的正文</p>",
        ))
        db.commit()

    assert write_through._chapter_state(story_id, 1) == "planned"
    assert write_through._chapter_state(story_id, 2) == "written"
    assert write_through._chapter_state(story_id, 3) == "unplanned"


def test_chapter_state_map_loads_the_batch_scan_once():
    with SessionLocal() as db:
        story = Story(
            user_id=1, title="批量快照测试",
            plots=[
                {"id": "1", "parentId": None, "order": 0, "text": "第一章：有人走进旧站"},
                {"id": "2", "parentId": None, "order": 1, "text": "第二章：旧站停电"},
            ],
        )
        db.add(story)
        db.commit()
        db.add(Chapter(
            user_id=1, story_id=story.id, chapter_number=2,
            title="第二章", novel_content="<p>已写正文</p>",
        ))
        db.commit()
        story_id = story.id

    assert write_through._chapter_state_map(story_id, 4) == {
        1: "planned",
        2: "written",
        3: "unplanned",
        4: "unplanned",
    }


def test_script_chapter_state_reads_episode_outline():
    from app.models.script_outline import ScriptOutline

    with SessionLocal() as db:
        story = Story(user_id=1, title="短剧批量测试", length_type="script")
        db.add(story)
        db.flush()
        db.add(ScriptOutline(
            user_id=1,
            story_id=story.id,
            outline='{"episodes": [{"ep": 1}, {"ep": 2}, {"ep": 3}]}',
        ))
        db.commit()
        story_id = story.id

    assert write_through._chapter_state(story_id, 1) == "planned"
    assert write_through._chapter_state(story_id, 3) == "planned"
    assert write_through._chapter_state(story_id, 4) == "unplanned"


@pytest.mark.asyncio
async def test_write_through_skips_saved_and_stops_before_missing_plan(monkeypatch):
    states = {1: "written", 2: "planned", 3: "planned", 4: "unplanned"}
    calls: list[int] = []

    def fake_state(_story_id, chapter_number):
        return states[chapter_number]

    async def fake_write(ctx, chapter_number):
        calls.append(chapter_number)
        states[chapter_number] = "written"
        return f"第{chapter_number}章已写入"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [event async for event in write_through.stream_write_through(_ConvDeps(story_id=1), 4)]

    assert calls == [2, 3]
    assert [e["name"] for e in events if e["type"] == "tool_start"] == ["write_chapter"] * 2
    assert "第4章没有可执行章纲" in events[-1]["text"]


@pytest.mark.asyncio
async def test_write_through_retries_once_then_continues(monkeypatch):
    """单章第一次失败应重试一次；重试成功就继续写后面的章。"""
    states = {1: "planned", 2: "planned"}
    calls: list[int] = []

    def fake_state(_story_id, chapter_number):
        return states[chapter_number]

    async def fake_write(ctx, chapter_number):
        calls.append(chapter_number)
        if chapter_number == 2 and calls.count(2) == 1:
            raise RuntimeError("模型断流")
        states[chapter_number] = "written"
        return f"第{chapter_number}章已写入"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    first = [event async for event in write_through.stream_write_through(_ConvDeps(story_id=1), 2)]
    second = [event async for event in write_through.stream_write_through(_ConvDeps(story_id=1), 2)]

    assert calls == [1, 2, 2]
    assert first[-1]["type"] == "delta"
    assert "本轮新写 2 章" in first[-1]["text"]
    assert "正文已保存到第2章" in first[-1]["text"]
    assert second[-1]["type"] == "delta"
    assert "跳过已有正文 2 章" in second[-1]["text"]


@pytest.mark.asyncio
async def test_write_through_does_not_retry_deterministic_quality_gate_failure(monkeypatch):
    from app.exceptions import BadRequest

    calls: list[int] = []

    def fake_state(_story_id, chapter_number):
        return "planned" if chapter_number == 1 else "unplanned"

    async def fake_write(_ctx, chapter_number):
        calls.append(chapter_number)
        raise BadRequest("字数未达硬门槛，已保留草稿")

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [
        event async for event in write_through.stream_write_through(
            _ConvDeps(story_id=1), 1,
        )
    ]

    assert calls == [1]
    assert "第1章写入失败" in events[-1]["text"]


@pytest.mark.asyncio
async def test_write_through_rechecks_saved_state_right_before_writing(monkeypatch):
    plan_scan_seen = False
    calls: list[int] = []
    written: set[int] = set()

    def fake_state(_story_id, chapter_number):
        nonlocal plan_scan_seen
        if chapter_number == 1 and not plan_scan_seen:
            plan_scan_seen = True
            return "planned"
        if chapter_number == 1:
            return "written"
        if chapter_number in written:
            return "written"
        return "planned" if chapter_number == 2 else "unplanned"

    async def fake_write(_ctx, chapter_number):
        calls.append(chapter_number)
        written.add(chapter_number)
        return f"第{chapter_number}章已写入"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [
        event async for event in write_through.stream_write_through(
            _ConvDeps(story_id=1), 2,
        )
    ]

    assert calls == [2]
    assert "跳过已有正文 1 章" in events[-1]["text"]


@pytest.mark.asyncio
async def test_write_through_only_counts_chapters_committed_by_this_turn(monkeypatch):
    state = "planned"

    def fake_state(_story_id, chapter_number):
        return state if chapter_number == 1 else "unplanned"

    async def fake_write(_ctx, _chapter_number):
        nonlocal state
        # 模拟别的进程刚好写了一章，但本轮工具没有提交。
        state = "written"
        return "章节已有正文"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    deps = _ConvDeps(story_id=1, turn_id=1)
    events = [
        event async for event in write_through.stream_write_through(deps, 1)
    ]

    assert "本轮新写 1 章" not in events[-1]["text"]
    assert "不是本轮工具提交" in events[-1]["text"]


@pytest.mark.asyncio
async def test_batch_waits_for_fact_checkpoint_before_next_chapter(monkeypatch):
    states = {number: "planned" for number in range(1, 6)}
    calls: list[int] = []
    synced: list[tuple[int, int]] = []

    def fake_state(_story_id, chapter_number):
        return states.get(chapter_number, "unplanned")

    async def fake_write(ctx, chapter_number):
        calls.append(chapter_number)
        states[chapter_number] = "written"
        ctx.deps.turn_committed_chapters.add(chapter_number)
        return f"第{chapter_number}章已写入"

    async def fake_sync(_story_id, start, end, **_kwargs):
        synced.append((start, end))
        return True, "ready"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    monkeypatch.setattr("app.services.memory_facts.sync_chapter_range_facts", fake_sync)
    deps = _ConvDeps(story_id=1, turn_id=1, auto_sync=True)
    events = [
        event async for event in write_through.stream_write_through(
            deps, 5, count=5,
        )
    ]

    assert calls == [1, 2, 3, 4, 5]
    assert synced == [(1, 5)]
    assert any("事实检查点" in str(event.get("text")) for event in events)
    assert "本轮新写 5 章" in events[-1]["text"]


@pytest.mark.asyncio
async def test_batch_stops_next_chapter_when_checkpoint_sync_fails(monkeypatch):
    states = {number: "planned" for number in range(1, 6)}
    calls: list[int] = []

    def fake_state(_story_id, chapter_number):
        return states.get(chapter_number, "unplanned")

    async def fake_write(ctx, chapter_number):
        calls.append(chapter_number)
        states[chapter_number] = "written"
        ctx.deps.turn_committed_chapters.add(chapter_number)
        return f"第{chapter_number}章已写入"

    async def fake_sync(_story_id, _start, _end, **_kwargs):
        return False, "抽取超时"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    monkeypatch.setattr("app.services.memory_facts.sync_chapter_range_facts", fake_sync)
    deps = _ConvDeps(story_id=1, turn_id=1, auto_sync=True)
    events = [
        event async for event in write_through.stream_write_through(
            deps, 5, count=5,
        )
    ]

    assert calls == [1, 2, 3, 4, 5]
    assert "事实同步未完成" in events[-1]["text"]
    assert "本轮新写 5 章" in events[-1]["text"]


@pytest.mark.asyncio
async def test_batch_appends_progress_ledger_after_every_five_chapters(monkeypatch):
    states = {number: "planned" for number in range(1, 6)}
    progress: list[str] = []

    def fake_state(_story_id, chapter_number):
        return states.get(chapter_number, "unplanned")

    async def fake_write(ctx, chapter_number):
        states[chapter_number] = "written"
        ctx.deps.turn_committed_chapters.add(chapter_number)
        return f"第{chapter_number}章已写入"

    async def fake_sync(_story_id, _start, _end, **_kwargs):
        return True, "ready"

    async def fake_progress(_ctx, summary):
        progress.append(summary)
        return "ok"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    monkeypatch.setattr("app.services.memory_facts.sync_chapter_range_facts", fake_sync)
    monkeypatch.setattr(
        "app.services.conversation_tools.writing.tool_progress.update_progress",
        fake_progress,
    )
    deps = _ConvDeps(story_id=1, turn_id=1, auto_sync=True)
    events = [
        event async for event in write_through.stream_write_through(
            deps, 5, count=5,
        )
    ]

    assert len(progress) == 1
    assert "批量写作检查点" in progress[0]
    assert "下一章从第6章开始" in progress[0]
    assert any("创作检查点" in str(event.get("text")) for event in events)


@pytest.mark.asyncio
async def test_write_through_persistent_failure_stops_resumable(monkeypatch):
    """重试后仍失败：停在失败章、不抛 error、后面章节不写、给出续跑指令。"""
    states = {1: "planned", 2: "planned", 3: "planned"}
    calls: list[int] = []

    def fake_state(_story_id, chapter_number):
        return states[chapter_number]

    async def fake_write(ctx, chapter_number):
        calls.append(chapter_number)
        if chapter_number == 2:
            raise RuntimeError("模型断流")
        states[chapter_number] = "written"
        return f"第{chapter_number}章已写入"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [event async for event in write_through.stream_write_through(_ConvDeps(story_id=1), 3)]

    assert calls == [1, 2, 2], "第2章重试一次后应停下，不能跳去写第3章"
    assert all(event["type"] != "error" for event in events)
    assert events[-1]["type"] == "delta"
    assert "本轮新写 1 章" in events[-1]["text"]
    assert "第2章写入失败" in events[-1]["text"]
    assert "从第2章继续" in events[-1]["text"]
    starts = [event for event in events if event["type"] == "tool_start"]
    assert starts[0]["message"] == "正在撰写第 1/3 章（全书第 1 章）…"
    assert starts[1]["message"] == "正在撰写第 2/3 章（全书第 2 章）…"


@pytest.mark.asyncio
async def test_write_through_reports_saved_but_unverified_final_goal(monkeypatch):
    state = "planned"

    def fake_state(_story_id, _chapter_number):
        return state

    async def fake_write(_ctx, _chapter_number):
        nonlocal state
        state = "written"
        return "已写完第1章；终章目标未证实/待修订；交付清单硬性未达标 1 项"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [event async for event in write_through.stream_write_through(_ConvDeps(story_id=1), 1)]

    assert "正文已保存到第1章" in events[-1]["text"]
    assert "第1章有未达标或待核项" in events[-1]["text"]
    assert "不能视为故事闭环" in events[-1]["text"]


def test_placeholder_draft_is_consistent_across_all_surfaces():
    """数字占位稿（如 12312）在体检/工作台/蓝图滚动/连写/记忆链五处口径一致且受保护。"""
    from app.routers.graph import _written_chapter_numbers
    from app.services.blueprint_service._desk import desk_snapshot
    from app.services.blueprint_service._roll import roll_blueprint
    from app.services.health_check import build_health_report

    with SessionLocal() as db:
        story = Story(
            user_id=1,
            title="占位稿一致性测试",
            length_type="short",
            plots=[
                {"id": "1", "parentId": None, "order": 0, "text": "第一章：开场"},
                {"id": "2", "parentId": None, "order": 1, "text": "第二章：待写"},
            ],
        )
        db.add(story)
        db.flush()
        db.add(Chapter(
            user_id=1, story_id=story.id, chapter_number=1,
            title="第一章", novel_content="<p>正式正文足够长，用于验证占位稿与正式稿的区分。</p>",
        ))
        db.add(Chapter(
            user_id=1, story_id=story.id, chapter_number=2,
            title="第二章", novel_content="<p>12312</p>",
        ))
        db.commit()
        story_id = story.id
        health = build_health_report(db, story_id)
        desk = desk_snapshot(db, story, {})
        rolled = roll_blueprint(db, story_id, {})

    assert health["summary"]["written"] == 1
    assert [d["number"] for d in health["drafts"]] == [2]
    assert desk["blueprint"]["progress"]["written_chapters"] == 1
    assert desk["blueprint"]["progress"]["next_entry"] == "第2章草稿待确认"
    assert [(s["number"], s["state"]) for s in desk["chapter_states"]] == [
        (1, "written"),
        (2, "draft"),
    ]
    assert rolled["progress"]["written_chapters"] == 1
    assert rolled["progress"]["latest_chapter"] == 1
    assert rolled["progress"]["next_chapter"] == 2
    assert rolled["progress"]["next_entry"] == "第2章草稿待确认"
    assert write_through._chapter_state_map(story_id, 3) == {
        1: "written",
        2: "draft",
        3: "unplanned",
    }
    assert _written_chapter_numbers(story_id) == [1]


@pytest.mark.asyncio
async def test_resume_fact_catchup_blocks_next_chapter_until_prior_facts_sync(monkeypatch):
    """后台批写恢复时（turn_id=None, resume_fact_catchup=True）先补齐前章事实，失败则暂停。"""
    with SessionLocal() as db:
        story = Story(
            user_id=1,
            title="续跑补抽测试",
            plots=[
                {"id": "1", "parentId": None, "order": 0, "text": "第一章：起因"},
                {"id": "2", "parentId": None, "order": 1, "text": "第二章：承接"},
            ],
        )
        db.add(story)
        db.flush()
        db.add(Chapter(
            user_id=1, story_id=story.id, chapter_number=1,
            title="第一章", novel_content="<p>正式已写第一章正文。</p>",
        ))
        db.commit()
        story_id = story.id

    synced: list[tuple[int, int]] = []
    written_calls: list[int] = []

    async def fake_sync(sid, start, end, **_kwargs):
        synced.append((start, end))
        return False, "模型超时"

    async def fake_write(_ctx, chapter_number):
        written_calls.append(chapter_number)
        return f"第{chapter_number}章已写入"

    monkeypatch.setattr("app.services.memory_facts.auto_fact_sync_enabled", lambda *a, **kw: True)
    monkeypatch.setattr("app.services.memory_facts.sync_chapter_range_facts", fake_sync)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)

    deps = _ConvDeps(
        story_id=story_id,
        turn_id=None,
        wait_for_fact_sync=False,
        resume_fact_catchup=True,
        auto_sync=True,
    )
    events = [event async for event in write_through.stream_write_through(deps, 2)]

    assert synced == [(1, 1)]
    assert written_calls == []
    assert "事实同步尚未完成" in events[-1]["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("count", "expected_fast"), [(1, False), (2, True)])
async def test_fast_auto_only_enabled_for_multi_chapter_plan(monkeypatch, count, expected_fast):
    states = {number: "planned" for number in range(1, count + 1)}

    def fake_state(_story_id, chapter_number):
        return states.get(chapter_number, "unplanned")

    seen_flags: list[bool] = []

    async def fake_write(ctx, chapter_number):
        seen_flags.append(bool(getattr(ctx.deps, "fast_auto_write", False)))
        states[chapter_number] = "written"
        ctx.deps.turn_committed_chapters.add(chapter_number)
        return f"第{chapter_number}章已写入"

    _patch_states(monkeypatch, fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    deps = _ConvDeps(story_id=1)
    _ = [ev async for ev in write_through.stream_write_through(deps, 0, count=count)]

    assert seen_flags == [expected_fast] * count
