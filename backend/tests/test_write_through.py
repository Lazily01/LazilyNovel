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
        ('请解释“写到第10章”这个指令', None),
        ("例子：```\n写到第10章\n```", None),
        ("请按蓝图写到第10章，不改已有章。", 10),
    ],
)
def test_parse_write_through_target(message, target):
    assert write_through.parse_write_through_target(message) == target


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

    monkeypatch.setattr(write_through, "_chapter_state", fake_state)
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

    monkeypatch.setattr(write_through, "_chapter_state", fake_state)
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

    monkeypatch.setattr(write_through, "_chapter_state", fake_state)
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

    monkeypatch.setattr(write_through, "_chapter_state", fake_state)
    monkeypatch.setattr(write_through, "write_chapter", fake_write)
    events = [event async for event in write_through.stream_write_through(_ConvDeps(story_id=1), 1)]

    assert "正文已保存到第1章" in events[-1]["text"]
    assert "第1章有未达标或待核项" in events[-1]["text"]
    assert "不能视为故事闭环" in events[-1]["text"]
