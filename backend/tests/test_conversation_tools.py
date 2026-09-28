"""AI 对话写作工具（conversation_tools）单元测试。

覆盖：get_story_outline / create_chapter / append_to_chapter 落库行为、
search_chapter_content 的 tail 语义（含「不传章节号取最后一章结尾」）。

不依赖真实 LLM 端点，CI 可直接跑。
"""
from __future__ import annotations

import pytest
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from app.core.database import Base, SessionLocal, engine
from app.exceptions import Conflict
from shared.models.chapter import Chapter
from app.models.chapter_revision import ChapterRevision
from shared.models.story import Story, Volume
from app.services.conversation_tools import (
    _ConvDeps,
    append_to_chapter,
    check_chapter,
    create_chapter,
    get_story_outline,
    rewrite_chapter,
    search_character,
    search_chapter_content,
    search_world_state,
    write_chapter,
)


@pytest.fixture(autouse=True)
def _fresh_db():
    from app.services.conversation_tools.cache import _BEATS_CACHE, _TOOL_CACHE

    _BEATS_CACHE.clear()
    _TOOL_CACHE.clear()
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)
    _BEATS_CACHE.clear()
    _TOOL_CACHE.clear()


@pytest.fixture(autouse=True)
def _empty_analysis_facts(monkeypatch):
    """Unit tests use only the SQLite writing DB; keep analyzer reads local."""
    from app.services import memory_facts

    async def empty_set(*args, **kwargs):
        return set()

    async def empty_list(*args, **kwargs):
        return []

    async def empty_world(*args, **kwargs):
        return {}

    async def empty_value(*args, **kwargs):
        return None

    monkeypatch.setattr(memory_facts, "get_chapter_participants", empty_set)
    monkeypatch.setattr(memory_facts, "get_story_world_state", empty_world)
    monkeypatch.setattr(memory_facts, "get_all_characters", empty_list)
    monkeypatch.setattr(memory_facts, "get_character_profile", empty_value)
    monkeypatch.setattr(memory_facts, "get_character_event_history", empty_list)
    monkeypatch.setattr(memory_facts, "get_active_extraction", empty_value)


def _mk_story(title: str = "测试小说") -> int:
    with SessionLocal() as db:
        story = Story(title=title, user_id=1)
        db.add(story)
        db.commit()
        db.refresh(story)
        return story.id


def _ctx(story_id: int) -> RunContext[_ConvDeps]:
    return RunContext(
        deps=_ConvDeps(story_id=story_id, user_id=1, auto_sync=False),
        model=TestModel(),
        usage=RunUsage(),
    )


def test_explicit_read_only_audit_does_not_expose_write_tools():
    from app.services.conversation_tools import tools_for_message

    names = {tool.__name__ for tool in tools_for_message("只读不改，核查第1章与第4章")}
    assert "search_chapter_content" in names
    assert "check_chapter" in names
    assert "write_chapter" not in names
    assert "rewrite_chapter" not in names
    continued = {tool.__name__ for tool in tools_for_message("继续核查第4章")}
    assert "write_chapter" not in continued
    writing = {tool.__name__ for tool in tools_for_message("写第5章")}
    assert "write_chapter" in writing


def test_qa_request_to_read_then_revise_exposes_existing_chapter_write_tools():
    from app.services.conversation_tools import tools_for_message

    # QA 作品 131 的真实失败请求：此前“核对”被识别为纯检查，修订工具根本未注册。
    request = (
        "这是 Codex QA 测试作品。请先完整读取第3章正文、章纲和前两章必要事实，"
        "再仅修订第3章，不新建章节。修正停钟的物理矛盾；补足章纲，"
        "并有可核对的直接证据。修订后只据落库结果汇报。"
    )
    names = {tool.__name__ for tool in tools_for_message(request)}
    assert {"get_story_outline", "search_chapter_content", "revise_chapter", "rewrite_chapter"} <= names
    assert "create_chapter" not in names
    assert "write_chapter" not in names


def test_edit_suggestions_without_write_permission_stay_read_only():
    from app.services.conversation_tools import tools_for_message

    names = {tool.__name__ for tool in tools_for_message("只读检查第3章，给出修改建议，不要修改正文")}
    assert "search_chapter_content" in names
    assert "rewrite_chapter" not in names
    assert "revise_chapter" not in names


def test_author_can_explicitly_request_recheck_with_核查():
    from types import SimpleNamespace

    from app.services.conversation_tools.writing._guard import _intent_refusal

    deps = SimpleNamespace(user_message="请再次核查第4章，不要修改正文")
    assert _intent_refusal(deps, "一致性自检") is None


@pytest.mark.asyncio
async def test_prior_item_evidence_keeps_distinct_same_named_objects(monkeypatch):
    """同叫车票的旧物与新物都应带入跨章检查，不能只信单条抽取摘要。"""
    from types import SimpleNamespace

    from app.core.analysis_engine import ensure_analysis_engine_importable
    from app.services.conversation_tools.writing._context import _prior_item_evidence

    ensure_analysis_engine_importable()
    from src.services import entity_aggregator

    async def facts(*_args, **_kwargs):
        return [SimpleNamespace(item_events=[SimpleNamespace(item_name="车票")])]

    monkeypatch.setattr(entity_aggregator, "_load_chapter_facts", facts)
    story_id = _mk_story()
    with SessionLocal() as db:
        db.add(Chapter(
            story_id=story_id, chapter_number=1, title="拾票",
            novel_content=(
                "<p>今晚，秦岚从排水沟捡到一张干爽崭新的车票，塞进口袋。</p>"
                "<p>她想起三年前那张被雨浸透的旧车票，至今放在床头柜抽屉里。</p>"
            ),
        ))
        db.commit()

    result = await _prior_item_evidence(story_id, 4, "她掏出车票，说这张票三年前就捡到了。")
    assert "今晚" in result
    assert "床头柜抽屉" in result
    assert "第1章" in result


@pytest.mark.asyncio
async def test_prewrite_item_anchor_separates_related_objects_before_generation(monkeypatch):
    """写前就要区分同名物件，不能等写坏后才让语义检查补原文。"""
    from types import SimpleNamespace

    from app.core.analysis_engine import ensure_analysis_engine_importable
    from app.services.conversation_tools.writing._context import _load_chapter_context

    ensure_analysis_engine_importable()
    from src.services import entity_aggregator

    requested = []

    async def facts(_novel_id, *, chapter_end, last_n):
        requested.append((chapter_end, last_n))
        return [SimpleNamespace(chapter_id=1, item_events=[
            SimpleNamespace(item_name="车票", action="发现", description="今晚新捡到的干燥车票，随身携带"),
            SimpleNamespace(item_name="旧车票", action="保存", description="三年前被雨浸透，留在床头柜抽屉"),
        ])]

    monkeypatch.setattr(entity_aggregator, "_load_chapter_facts", facts)
    story_id = _mk_story()
    with SessionLocal() as db:
        db.add(Chapter(
            story_id=story_id, chapter_number=3, title="上一章",
            novel_content="<p>秦岚把车票放进内袋，摸着暗红色的线。</p>",
        ))
        db.commit()

    info = await _load_chapter_context(_ctx(story_id), 4)
    anchors = info["anchors"]
    assert "车票" in anchors and "今晚新捡到" in anchors
    assert "旧车票" in anchors and "床头柜抽屉" in anchors
    assert requested == [(3, 6)]


@pytest.mark.asyncio
async def test_prewrite_uses_latest_blueprint_chapter_story_over_older_outline_summary(monkeypatch):
    """作者改蓝图的单章故事后，写手主任务不能仍取 plots 里的旧概要。"""
    from app.services.blueprint_service import save_story_blueprint
    from app.services.conversation_tools.writing._context import _load_chapter_context
    from app.services.outline_service import serialize_outline
    from app.services import memory_facts

    async def no_conditions(*_args, **_kwargs):
        return []

    monkeypatch.setattr(memory_facts, "get_character_conditions", no_conditions)

    story_id = _mk_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        story.plots = serialize_outline([
            {"id": "v", "text": "第一卷", "order": 0, "parentId": None},
            {"id": "c", "text": "第一章：旧版概要", "order": 0, "parentId": "v"},
        ])
        save_story_blueprint(db, story_id, {
            "length_type": "long",
            "acts": [{"name": "第一篇", "volumes": [{
                "name": "第一卷", "range": [1, 1],
                "chapters": [{"number": 1, "name": "第一章", "story": "作者新改的蓝图故事"}],
            }]}],
        })
        db.commit()

    info = await _load_chapter_context(_ctx(story_id), 1)
    assert info["summary"] == "作者新改的蓝图故事"


@pytest.mark.asyncio
async def test_writing_anchors_only_read_chapters_before_the_one_being_written(monkeypatch):
    from app.services import memory_facts
    from app.services.conversation_tools.anchors import _build_writing_anchors

    requested = []

    async def world(_story_id, *, last_n, chapter_end):
        requested.append(("world", chapter_end))
        return {"characters": [{"name": "秦岚"}]}

    async def history(_story_id, *, names, per_person, chapter_end):
        requested.append(("history", chapter_end))
        return []

    async def profile(_story_id, _name, *, chapter_end=None):
        requested.append(("profile", chapter_end))
        return None

    monkeypatch.setattr(memory_facts, "get_story_world_state", world)
    monkeypatch.setattr(memory_facts, "get_character_event_history", history)
    monkeypatch.setattr(memory_facts, "get_character_profile", profile)
    await _build_writing_anchors(999, "本章概要", "上一章结尾", "秦岚", 4)
    assert requested == [("world", 3), ("history", 3), ("profile", 3)]


@pytest.mark.asyncio
async def test_semantic_retrieval_awaits_async_embedding_service(monkeypatch):
    from app.core.analysis_engine import ensure_analysis_engine_importable
    from app.services.conversation_tools.retrieval import (
        _semantic_chapters,
        _semantic_entities,
    )

    ensure_analysis_engine_importable()
    from src.services import embedding_service

    calls = []

    async def fake_entities(novel_id, query, n_results, entity_type):
        calls.append(("entities", novel_id, query, n_results, entity_type))
        return [{"name": "林墨", "type": "person", "document": "主角"}]

    async def fake_chapters(novel_id, query, n_results):
        calls.append(("chapters", novel_id, query, n_results))
        return [{"chapter_num": 3, "document": "觉醒玄脉"}]

    monkeypatch.setattr(embedding_service, "search_entities", fake_entities)
    monkeypatch.setattr(embedding_service, "search_chapters", fake_chapters)
    ctx = _ctx(7)

    assert "林墨" in await _semantic_entities(ctx, "主角", "person")
    assert "第3章" in await _semantic_chapters(ctx, "觉醒", 2)
    assert calls == [
        ("entities", "7", "主角", 3, "person"),
        ("chapters", "7", "觉醒", 2),
    ]


def _chapter_rows(story_id: int) -> list[Chapter]:
    with SessionLocal() as db:
        return (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id)
            .order_by(Chapter.chapter_number)
            .all()
        )


def _mark_first_chapter_manual(story_id: int) -> None:
    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).first()
        chapter.content_source = "manual"
        db.commit()


def test_chapter_commit_tracks_pending_sync_only_when_enabled():
    from app.services.conversation_tools.writing._commit import commit_chapter_html
    from shared.models.chapter import FACTS_SYNC_PENDING_HASH

    story_id = _mk_story()
    commit_chapter_html(
        story_id=story_id, user_id=1, chapter_number=1,
        html="<p>待抽取正文。</p>", expected_content_version=0, auto_sync=True,
    )
    commit_chapter_html(
        story_id=story_id, user_id=1, chapter_number=2,
        html="<p>测试模式正文。</p>", expected_content_version=0, auto_sync=False,
    )

    chapters = _chapter_rows(story_id)
    assert chapters[0].facts_content_hash == FACTS_SYNC_PENDING_HASH
    assert chapters[0].facts_task_id is None
    assert chapters[1].facts_content_hash is None
    assert chapters[1].facts_task_id is None


def test_first_chapter_and_default_volume_commit_atomically():
    from sqlalchemy import event

    from app.services.conversation_tools.writing._commit import commit_chapter_html

    story_id = _mk_story()
    commits = []

    def track_commit(session):
        commits.append(session)

    event.listen(SessionLocal.class_, "after_commit", track_commit)
    try:
        commit_chapter_html(
            story_id=story_id, user_id=1, chapter_number=1,
            html="<p>第一章正文</p>", expected_content_version=0,
            auto_sync=False,
        )
    finally:
        event.remove(SessionLocal.class_, "after_commit", track_commit)

    assert len(commits) == 1, "默认卷和正文不可分成两次提交"
    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        volume = db.query(Volume).filter_by(story_id=story_id).one()
        assert chapter.volume_id == volume.id


def test_chapter_commit_rejects_stale_existing_version_before_side_effects():
    from app.models.usage import UsageKind, UsageLog
    from app.services.conversation_tools.writing._commit import commit_chapter_html

    story_id = _mk_story()
    with SessionLocal() as db:
        chapter = Chapter(
            story_id=story_id, chapter_number=1, title="第一章",
            novel_content="<p>生成前旧稿</p>",
        )
        db.add(chapter)
        db.commit()
        db.refresh(chapter)
        old_version = chapter.content_version
        chapter.novel_content = "<p>作者刚保存的新稿</p>"
        db.add(UsageLog(
            kind=UsageKind.text, provider="test", story_id=story_id,
            pending_chapter_number=1, tokens=100,
        ))
        db.commit()

    with pytest.raises(Conflict) as error:
        commit_chapter_html(
            story_id=story_id, user_id=1, chapter_number=1,
            html="<p>迟到的 AI 结果</p>", expected_content_version=old_version,
        )
    assert error.value.status_code == 409

    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        assert chapter.novel_content == "<p>作者刚保存的新稿</p>"
        assert chapter.content_version == old_version + 1
        assert db.query(ChapterRevision).filter_by(chapter_id=chapter.id).count() == 0
        usage = db.query(UsageLog).filter_by(story_id=story_id).one()
        assert usage.chapter_id is None
        assert usage.pending_chapter_number == 1


@pytest.mark.asyncio
async def test_write_chapter_rejects_new_chapter_created_during_generation(monkeypatch):
    _mock_writer(monkeypatch)
    story_id = _mk_story()

    async def fake_stream(cfg, **kwargs):
        with SessionLocal() as db:
            db.add(Chapter(
                story_id=story_id, chapter_number=1, title="作者新建",
                novel_content="<p>作者新章正文</p>",
            ))
            db.commit()
        return "第一段正文。" * 60 + "\n\n" + "第二段正文。" * 60

    monkeypatch.setattr("app.services.chapter_writer.stream_chapter_body", fake_stream)

    with pytest.raises(Conflict):
        await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    with SessionLocal() as db:
        chapters = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).all()
        assert len(chapters) == 1
        assert chapters[0].novel_content == "<p>作者新章正文</p>"
        assert db.query(ChapterRevision).filter_by(chapter_id=chapters[0].id).count() == 0


@pytest.mark.asyncio
async def test_write_chapter_rejects_author_edit_during_generation(monkeypatch):
    _mock_writer(monkeypatch)
    story_id = _mk_story()
    with SessionLocal() as db:
        db.add(Chapter(
            story_id=story_id, chapter_number=1, title="第一章",
            novel_content="<p>生成前旧稿</p>",
        ))
        db.commit()

    async def fake_stream(cfg, **kwargs):
        with SessionLocal() as db:
            chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
            chapter.novel_content = "<p>作者新稿</p>"
            db.commit()
        return "第一段正文。" * 60 + "\n\n" + "第二段正文。" * 60

    monkeypatch.setattr("app.services.chapter_writer.stream_chapter_body", fake_stream)

    with pytest.raises(Conflict):
        await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        assert chapter.novel_content == "<p>作者新稿</p>"
        assert db.query(ChapterRevision).filter_by(chapter_id=chapter.id).count() == 0


@pytest.mark.asyncio
async def test_revise_chapter_rejects_author_edit_during_model_call(monkeypatch):
    from app.services.conversation_tools.writing.tool_revise import revise_chapter

    story_id = _mk_story()
    with SessionLocal() as db:
        db.add(Chapter(
            story_id=story_id, chapter_number=1, title="第一章",
            novel_content="<p>旧稿。</p>" * 100,
        ))
        db.commit()

    async def fake_revise(cfg, old, feedback, **kwargs):
        with SessionLocal() as db:
            chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
            chapter.novel_content = "<p>作者修订的新稿</p>"
            db.commit()
        return "模型修订。" * 100

    monkeypatch.setattr("app.services.chapter_writer.revise_with_feedback", fake_revise)

    with pytest.raises(Conflict):
        await revise_chapter(_ctx_with_cfg(story_id), 1, "改一下节奏")

    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        assert chapter.novel_content == "<p>作者修订的新稿</p>"
        assert db.query(ChapterRevision).filter_by(chapter_id=chapter.id).count() == 0


# ─── write_chapter（写作引擎工具，mock LLM） ────────────


def _mock_writer(monkeypatch, body: str | None = None):
    """把章节写作引擎替换为固定输出（模拟流式：分两段回调），不依赖真实 LLM。"""
    if body is None:
        body = "第一段正文。" * 60 + "\n\n" + "第二段正文。" * 60
    async def fake_stream(cfg, **kwargs):
        on_chunk = kwargs.get("on_chunk")
        if on_chunk:
            mid = len(body) // 2
            on_chunk(body[:mid])
            on_chunk(body[mid:])
        return body
    monkeypatch.setattr(
        "app.services.chapter_writer.stream_chapter_body",
        fake_stream,
    )
    async def fake_beats(cfg, **kwargs):
        return "- 时间：十年后"
    monkeypatch.setattr(
        "app.services.chapter_writer.generate_chapter_beats",
        fake_beats,
    )
    async def fake_revise(cfg, body, failures, *, chapter_title):
        # 修订返回原稿：测试中不触发修订逻辑（避免真实 LLM 调用）
        return body
    monkeypatch.setattr(
        "app.services.chapter_writer.revise_chapter_body",
        fake_revise,
    )


def _ctx_with_cfg(story_id: int) -> RunContext[_ConvDeps]:
    from app.services.text_model import TextModelConfig

    return RunContext(
        deps=_ConvDeps(
            story_id=story_id,
            user_id=1,
            cfg=TextModelConfig(
                base_url="http://localhost:9/v1",
                model="test",
                api_key="sk-test",
            ),
            auto_sync=False,
        ),
        model=TestModel(),
        usage=RunUsage(),
    )


@pytest.mark.asyncio
async def test_write_chapter_fills_existing_chapter(monkeypatch):
    """write_chapter 填充已有章节：章名不变，正文转 HTML，旧内容快照。"""
    _mock_writer(monkeypatch)
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="初识", content="旧内容")
    _mark_first_chapter_manual(story_id)
    chapter_id = _chapter_rows(story_id)[0].id

    result = await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    assert "已写完第1章" in result
    ch = _chapter_rows(story_id)[0]
    assert ch.title == "初识"  # 章名保持大纲不变
    assert ch.novel_content.startswith("<p>第一段正文")
    assert ch.content_source == "chat"  # AI 填充后不得被当作人工样章
    with SessionLocal() as db:
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
    assert len(revs) == 1
    assert revs[0].novel_content == "<p>旧内容</p>"


@pytest.mark.asyncio
async def test_write_chapter_sentence_per_line(monkeypatch):
    """自然分段保存：段间空行切 <p>，段内多句合并，无 <br>。"""
    body = ("第一句。" * 40) + "\n" + ("第二句。" * 40) + "\n\n" + ("第三句。" * 40)
    _mock_writer(monkeypatch, body=body)
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="初识", content="旧内容")

    await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    ch = _chapter_rows(story_id)[0]
    assert "<br>" not in (ch.novel_content or "")
    assert ch.novel_content == (
        f"<p>{'第一句。' * 40}{'第二句。' * 40}</p><p>{'第三句。' * 40}</p>"
    )


@pytest.mark.asyncio
async def test_write_chapter_cold_start_seed(monkeypatch):
    """新书无图谱：首章锚点降级为开篇概要+后续章节方向（冷启动种子）。"""
    from app.services.outline_service import serialize_outline

    story_id = _mk_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        story.description = "废柴少年林墨被退婚，立下三年之约，逆袭成为大陆强者。"
        story.plots = serialize_outline([
            {"id": "v1", "text": "第一卷", "order": 0, "parentId": None},
            {"id": "c1", "text": "退婚：柳如月登台羞辱", "order": 0, "parentId": "v1"},
            {"id": "c2", "text": "觉醒：墨玉引动玄脉", "order": 1, "parentId": "v1"},
        ])
        db.commit()
    await create_chapter(_ctx(story_id), title="退婚", content="旧内容")

    captured: dict = {}
    async def fake_stream(cfg, **kwargs):
        captured.update(kwargs)
        return "第一句。" * 60 + "\n\n" + "第二句。" * 60
    monkeypatch.setattr(
        "app.services.chapter_writer.stream_chapter_body", fake_stream
    )

    result = await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    assert "已写完第1章" in result
    anchors = captured.get("anchors") or ""
    assert "全书开篇概要" in anchors
    assert "后续章节方向" in anchors
    assert "第2章" in anchors


@pytest.mark.asyncio
async def test_bible_anchor_injected(monkeypatch):
    """故事圣经存在：圣经锚点只注入「本章要埋/回收的伏笔计划」。

    主角人设/核心冲突/世界观规则已下沉（图谱概念 + 角色DNA档案，单一事实源），
    测试环境无图谱数据，故此处只断言圣经锚点的伏笔职责 + 出场纪律。
    """
    import json as _json

    from app.models.analysis_result import AnalysisResult

    story_id = _mk_story()
    with SessionLocal() as db:
        db.add(AnalysisResult(
            story_id=story_id,
            chapter_id=None,
            analysis_type="story_bible",
            summary="核心冲突",
            findings_count=0,
            payload=_json.dumps({
                "protagonist": {"name": "林墨", "personality": "隐忍", "motivation": "复仇"},
                "core_conflict": "林墨与柳如月的三年之约",
                "world_rules": ["玄脉分九品"],
                "supporting_cast": [
                    {"name": "柳如烟", "role": "宿敌", "function": "后期大反派"},
                ],
                "foreshadowing_plan": [
                    {"seed": "墨玉", "setup_chapter": 1, "payoff": "觉醒", "payoff_chapter": 5},
                ],
            }, ensure_ascii=False),
        ))
        db.commit()
    await create_chapter(_ctx(story_id), title="退婚", content="旧内容")

    captured: dict = {}
    async def fake_stream(cfg, **kwargs):
        captured.update(kwargs)
        return "第一句。" * 60 + "\n\n" + "第二句。" * 60
    monkeypatch.setattr(
        "app.services.chapter_writer.stream_chapter_body", fake_stream
    )

    await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    anchors = captured.get("anchors") or ""
    assert "本章要埋的伏笔" in anchors
    assert "墨玉" in anchors
    # 角色出场纪律：未登场的反派/配角不得注入本章锚点
    assert "柳如烟" not in anchors


@pytest.mark.asyncio
async def test_write_chapter_passes_beats_to_writer(monkeypatch):
    """两段式：节拍卡先生成，作为硬约束传给正文写作。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="退婚", content="旧内容")

    captured: dict = {}
    async def fake_stream(cfg, **kwargs):
        captured.update(kwargs)
        return "第一句。" * 60 + "\n\n" + "第二句。" * 60
    monkeypatch.setattr("app.services.chapter_writer.stream_chapter_body", fake_stream)
    async def fake_beats(cfg, **kwargs):
        return "- 时间：十年后\n- 人物·沈星遥，已知信息：与主角初次见面"
    monkeypatch.setattr("app.services.chapter_writer.generate_chapter_beats", fake_beats)

    await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    beats = captured.get("beats") or ""
    assert "沈星遥" in beats
    assert "初次见面" in beats


@pytest.mark.asyncio
async def test_write_chapter_beats_failure_falls_back(monkeypatch):
    """节拍卡生成失败：降级直写，不阻断写作。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="退婚", content="旧内容")

    captured: dict = {}
    async def fake_stream(cfg, **kwargs):
        captured.update(kwargs)
        return "第一句。" * 60 + "\n\n" + "第二句。" * 60
    monkeypatch.setattr("app.services.chapter_writer.stream_chapter_body", fake_stream)
    async def fail_beats(cfg, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr("app.services.chapter_writer.generate_chapter_beats", fail_beats)

    result = await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    assert "已写完第1章" in result
    assert captured.get("beats") == ""


@pytest.mark.asyncio
async def test_check_chapter_reports_findings(monkeypatch):
    """写完自检：发现矛盾如实报告，结果存 AnalysisResult。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "analysis_engine"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import src.services.consistency_service as cs

    async def fake_load(novel_id, *, chapter_end, focus_text):
        assert chapter_end == 0
        assert focus_text == "<p>正文内容</p>"
        return "设定文本"

    async def fake_check(text, world_state):
        assert "挂钟永远停在三点十七分" in world_state
        return [{"sentence": "票根", "issue": "未使用的票不能叫票根", "evidence": "前文只说买了票", "severity": "high", "status": "confirmed"}]

    monkeypatch.setattr(cs, "load_world_state", fake_load)
    monkeypatch.setattr(cs, "check_chapter_consistency", fake_check)
    monkeypatch.setattr(
        "app.services.conversation_tools.writing.tool_check._world_rule_evidence",
        lambda _story_id: "\n挂钟永远停在三点十七分",
    )

    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="正文内容")
    # 意图闸（2026-09-22）：自检已内置流水线，只有作者明确要求时才放行单独调用
    ctx = _ctx(story_id)
    ctx.deps.user_message = "帮我检查一下这一章"
    result = await check_chapter(ctx, chapter_number=1)

    assert "票根" in result
    assert "严重" in result
    assert "依据：前文只说买了票" in result
    from app.models.analysis_result import AnalysisResult
    with SessionLocal() as db:
        rows = db.query(AnalysisResult).filter_by(story_id=story_id).all()
    assert len(rows) == 1
    assert rows[0].analysis_type == "consistency"


@pytest.mark.asyncio
async def test_rewrite_then_check_runs_once_without_extra_user_check_keyword(monkeypatch):
    """QA131：同轮手工整章重写不含内置 Tier B，必须允许一次独立检查。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "analysis_engine"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import src.services.consistency_service as cs

    checked = []

    async def fake_check(body, _world):
        checked.append(body)
        return []

    monkeypatch.setattr(cs, "load_world_state", _async_return("设定"))
    monkeypatch.setattr(cs, "check_chapter_consistency", fake_check)
    monkeypatch.setattr(
        "app.services.conversation_tools.writing.tool_check._prior_item_evidence",
        lambda *_args: _async_return("")(),
    )

    story_id = _mk_story()
    for n in (1, 2, 3):
        await create_chapter(_ctx(story_id), title=f"第{n}章", content=f"第{n}章原稿" * 100)
    ctx = _ctx(story_id)
    ctx.deps.user_message = "请先完整读取第3章正文和前两章必要事实，再仅修订第3章；修订后据落库结果汇报。"
    read = await search_chapter_content(ctx, chapter_number=3)
    assert "正文版本：" in read
    version = _chapter_rows(story_id)[2].content_version
    await rewrite_chapter(ctx, chapter_number=3, content="修订稿" * 100, base_version=version)

    report = await check_chapter(ctx, chapter_number=3)
    assert len(checked) == 1
    assert "本次自检" in report
    assert "已内置在写章流程" not in report
    assert "预算已用完" in await check_chapter(ctx, chapter_number=3)


@pytest.mark.asyncio
async def test_check_intent_refusal_applies_only_to_current_builtin_checked_content(monkeypatch):
    """已内置检查的同稿可拒重复；正文改变后该检查回执不能沿用。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "analysis_engine"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import src.services.consistency_service as cs

    checked = []

    async def fake_check(body, _world):
        checked.append(body)
        return []

    monkeypatch.setattr(cs, "load_world_state", _async_return("设定"))
    monkeypatch.setattr(cs, "check_chapter_consistency", fake_check)
    monkeypatch.setattr(
        "app.services.conversation_tools.writing.tool_check._prior_item_evidence",
        lambda *_args: _async_return("")(),
    )
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧稿")
    ctx = _ctx(story_id)
    ctx.deps.user_message = "继续写第2章。"
    ctx.deps.turn_builtin_checked_content[(story_id, 1)] = "<p>旧稿</p>"

    assert "已内置在写章流程" in await check_chapter(ctx, chapter_number=1)
    assert ctx.deps.turn_checks_used == 0
    assert not checked

    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        chapter.novel_content = "<p>改后正文</p>"
        db.commit()
    assert "本次自检" in await check_chapter(ctx, chapter_number=1)
    assert checked == ["<p>改后正文</p>"]
    assert ctx.deps.turn_checks_used == 1


@pytest.mark.asyncio
async def test_check_chapter_passes(monkeypatch):
    """无矛盾且机械指标达标：报告自检通过。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "analysis_engine"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import src.services.consistency_service as cs

    monkeypatch.setattr(cs, "load_world_state", _async_return("设定"))
    monkeypatch.setattr(cs, "check_chapter_consistency", _async_return([]))

    story_id = _mk_story()
    # 通过机械检查的正文：每句含感知词与身体感官，避开模具句与模板
    line = "林墨听见巷口传来脚步声，心里一紧，手心发凉。"
    content = "\n".join(line for _ in range(60))
    await create_chapter(_ctx(story_id), title="第一章", content=content)
    ctx = _ctx(story_id)
    ctx.deps.user_message = "自检一下"
    result = await check_chapter(ctx, chapter_number=1)
    assert "本次自检未检出疑似矛盾" in result
    assert "不能保证没有遗漏" in result


@pytest.mark.asyncio
async def test_check_chapter_reports_unverified_model_claim_without_counting_conflict(monkeypatch):
    import json
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "analysis_engine"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import src.services.consistency_service as cs

    monkeypatch.setattr(cs, "load_world_state", _async_return("设定"))
    monkeypatch.setattr(cs, "check_chapter_consistency", _async_return([{
        "sentence": "另一面磨损", "issue": "硬币外观可能不一致",
        "status": "uncertain", "verification_note": "两句原文是否互斥未能确认",
        "severity": "medium", "evidence": "边缘磨亮",
    }]))
    story_id = _mk_story()
    content = "林墨听见巷口传来脚步声，心里一紧，手心发凉。" * 60
    await create_chapter(_ctx(story_id), title="第一章", content=content)
    ctx = _ctx(story_id)
    ctx.deps.user_message = "自检一下"
    result = await check_chapter(ctx, chapter_number=1)

    assert "模型线索不确定，未计入确认矛盾" in result
    assert "确认 1 处高置信矛盾" not in result
    from app.models.analysis_result import AnalysisResult
    with SessionLocal() as db:
        row = db.query(AnalysisResult).filter_by(story_id=story_id).one()
    payload = json.loads(row.payload)
    assert payload["logic"][0]["status"] == "uncertain"
    assert "另有 1 处待核线索" in row.summary


def _async_return(value):
    async def _f(*args, **kwargs):
        return value
    return _f


@pytest.mark.asyncio
async def test_write_chapter_missing_chapter(monkeypatch):
    """目标章节不存在：自动创建（写第N章语义 = 没有就建出来），不报错。"""
    _mock_writer(monkeypatch)
    story_id = _mk_story()

    result = await write_chapter(_ctx_with_cfg(story_id), chapter_number=3)

    assert "已写完第3章" in result
    rows = _chapter_rows(story_id)
    assert len(rows) == 1
    assert rows[0].chapter_number == 3


# ─── 合并后的检索工具 ───────────────────────────────


@pytest.mark.asyncio
async def test_search_character_empty_name_lists_all(monkeypatch):
    """name 为空：列出全部角色名单（写前确认角色名单的场景）。"""
    async def fake_all(story_id):
        return [
            {"name": "林墨", "summary": "炼气三层"},
            {"name": "柳如月", "summary": "筑基七层"},
        ]
    monkeypatch.setattr("app.services.memory_facts.get_all_characters", fake_all)

    story_id = _mk_story()
    result = await search_character(_ctx(story_id))
    assert "林墨" in result
    assert "柳如月" in result


@pytest.mark.asyncio
async def test_search_world_state_renders(monkeypatch):
    """世界状态三件套：未收伏笔 + 活跃冲突 + 时间线；已收束伏笔不列。"""
    async def fake_world(story_id):
        return {
            "characters": [],
            "foreshadowing": [
                {"name": "墨玉之谜", "summary": "第1章埋下", "attributes": {"status": "pending"}},
                {"name": "已收的线", "summary": "", "attributes": {"status": "resolved"}},
            ],
            "conflicts": [{"fact": "林墨与柳如月：敌对"}],
            "recent_events": [{"fact": "第1章：退婚羞辱"}],
        }
    monkeypatch.setattr("app.services.memory_facts.get_story_world_state", fake_world)

    story_id = _mk_story()
    result = await search_world_state(_ctx(story_id))
    assert "未收束伏笔" in result
    assert "墨玉之谜" in result
    assert "已收的线" not in result
    assert "活跃冲突" in result
    assert "时间线" in result


@pytest.mark.asyncio
async def test_write_chapter_streams_progress(monkeypatch):
    """写引擎流式生成时，增量通过 deps.progress 回调实时流出（前端实时预览通道）。

    2026-09-22：写章开始前会先推一条「正在组装本章上下文…」进度（感知速度），
    所以现在是 1 条前置提示 + 2 段正文增量。
    """
    _mock_writer(monkeypatch)
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="初识", content="旧内容")

    chunks: list[str] = []
    ctx = _ctx_with_cfg(story_id)
    ctx.deps.progress = chunks.append
    result = await write_chapter(ctx, chapter_number=1)

    assert "已写完第1章" in result
    assert len(chunks) == 3
    assert "正在组装第1章上下文" in chunks[0]          # 前置进度提示
    assert "".join(chunks[1:]) == "第一段正文。" * 60 + "\n\n" + "第二段正文。" * 60


@pytest.mark.asyncio
async def test_write_chapter_no_cfg():
    """缺少模型配置：抛异常，不落库。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="初识", content="旧内容")
    with pytest.raises(RuntimeError, match="写作引擎不可用"):
        await write_chapter(_ctx(story_id), chapter_number=1)
    assert _chapter_rows(story_id)[0].novel_content == "<p>旧内容</p>"


# ─── create_chapter ─────────────────────────────────


@pytest.mark.asyncio
async def test_create_chapter_writes_html_content():
    """新建章节：章节号自动接续、正文转为 HTML、content_source='chat'。"""
    story_id = _mk_story()
    result = await create_chapter(
        _ctx(story_id),
        title="夜访墓园",
        content="第一段。\n\n第二段。",
    )
    assert "第1章" in result and "夜访墓园" in result
    chapters = _chapter_rows(story_id)
    assert len(chapters) == 1
    ch = chapters[0]
    assert ch.chapter_number == 1
    assert ch.title == "夜访墓园"
    # 全系统 novel_content 约定为 HTML：段落必须是 <p> 包裹，否则编辑器塌缩
    assert ch.novel_content == "<p>第一段。</p><p>第二段。</p>"
    assert ch.content_source == "chat"
    assert ch.volume_id is not None  # 自动挂到默认卷


@pytest.mark.asyncio
async def test_create_chapter_number_continues():
    """第二次创建接续章节号（2）。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="内容一")
    await create_chapter(_ctx(story_id), title="第二章", content="内容二")
    assert [c.chapter_number for c in _chapter_rows(story_id)] == [1, 2]


@pytest.mark.asyncio
async def test_create_chapter_empty_content_rejected():
    """空正文抛异常且不落库。"""
    story_id = _mk_story()
    with pytest.raises(RuntimeError, match="正文为空"):
        await create_chapter(_ctx(story_id), title="空章", content="  ")
    assert _chapter_rows(story_id) == []


# ─── append_to_chapter ──────────────────────────────


@pytest.mark.asyncio
async def test_append_to_chapter_appends_html():
    """追加到已有章节：新内容转 HTML 拼接在末尾。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="开头段")
    _mark_first_chapter_manual(story_id)
    result = await append_to_chapter(_ctx(story_id), chapter_number=1, content="结尾一段。\n\n再一段。")
    assert "已追加到第1章" in result
    ch = _chapter_rows(story_id)[0]
    assert ch.novel_content == "<p>开头段</p><p>结尾一段。</p><p>再一段。</p>"
    assert ch.content_source == "chat"  # AI 追加后整章不再是纯人工样章


@pytest.mark.asyncio
async def test_append_to_chapter_not_found():
    """追加到不存在的章节：抛异常，不落库。"""
    story_id = _mk_story()
    with pytest.raises(RuntimeError, match="没有第 9 章"):
        await append_to_chapter(_ctx(story_id), chapter_number=9, content="内容")


# ─── search_chapter_content（tail 语义） ──────────────


@pytest.mark.asyncio
async def test_explicit_cross_chapter_revision_reads_three_chapters_in_one_turn():
    import asyncio

    story_id = _mk_story()
    for number in (1, 2, 3):
        await create_chapter(_ctx(story_id), title=f"第{number}章", content=f"第{number}章道具原文")
    ctx = _ctx(story_id)
    ctx.deps.user_message = "请先读取前两章原文，对照后修订第3章。"

    results = await asyncio.gather(*(
        search_chapter_content(ctx, chapter_number=number) for number in (3, 1, 2)
    ))

    for number, result in zip((3, 1, 2), results):
        assert f"第{number}章道具原文" in result
        assert "读前文预算已用完" not in result
    assert ctx.deps.turn_reads_used == 3


@pytest.mark.asyncio
async def test_search_tail_returns_last_chapter_end():
    """不传章节号/keyword + tail=true：返回最新一章（章节号最大）的结尾。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="A" * 50)
    await create_chapter(_ctx(story_id), title="第二章", content="结尾标记：主角转身离开")
    result = await search_chapter_content(_ctx(story_id), tail=True)
    assert "第2章" in result
    assert "结尾标记：主角转身离开" in result


@pytest.mark.asyncio
async def test_search_tail_by_number():
    """指定章节号 + tail=true：返回该章结尾。"""
    story_id = _mk_story()
    long_content = "开头。" + "中" * 7000 + "结尾句"
    await create_chapter(_ctx(story_id), title="第一章", content=long_content)
    result = await search_chapter_content(_ctx(story_id), chapter_number=1, tail=True)
    assert "结尾部分" in result
    assert "结尾句" in result


@pytest.mark.asyncio
async def test_search_tail_empty_story():
    """无章节时 tail 查询返回友好文案。"""
    story_id = _mk_story()
    result = await search_chapter_content(_ctx(story_id), tail=True)
    assert "还没有章节" in result


# ─── get_story_outline ──────────────────────────────


@pytest.mark.asyncio
async def test_get_story_outline_empty():
    """无大纲：返回友好文案。"""
    story_id = _mk_story()
    result = await get_story_outline(_ctx(story_id))
    assert "还没有大纲" in result


@pytest.mark.asyncio
async def test_get_story_outline_renders_tree():
    """有大纲（Story.plots JSON）：按层级渲染为缩进文本。"""
    from app.services.outline_service import serialize_outline

    story_id = _mk_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        story.plots = serialize_outline([
            {"id": "n1", "text": "第一卷：相遇", "order": 0, "parentId": None},
            {"id": "n2", "text": "第1章：初识", "order": 0, "parentId": "n1"},
        ])
        db.commit()

    result = await get_story_outline(_ctx(story_id))
    assert "第一卷：相遇" in result
    assert "第1章" in result
    assert "初识" in result
    assert "未建章节" in result


@pytest.mark.asyncio
async def test_get_story_outline_uses_saved_chapter_word_count():
    """大纲工具不能把 HTML 转文本时插入的换行算成正文数字。"""
    from shared.models.chapter import Chapter

    story_id = _mk_story()
    with SessionLocal() as db:
        db.add(Chapter(story_id=story_id, chapter_number=1, title="初识", novel_content="<p>甲</p><p>乙</p>"))
        db.commit()

    result = await get_story_outline(_ctx(story_id))
    assert "已写2字" in result
    assert "已写3字" not in result


# ─── rewrite_chapter ───────────────────────────────


def test_rewrite_tool_schema_requires_base_version():
    from pydantic_ai import Agent

    agent = Agent(TestModel(), tools=[rewrite_chapter], deps_type=_ConvDeps)
    schema = agent._function_toolset.tools["rewrite_chapter"].function_schema.json_schema
    assert "base_version" in schema["required"]
    assert schema["properties"]["base_version"]["type"] == "integer"


@pytest.mark.asyncio
async def test_rewrite_chapter_overwrites_and_snapshots():
    """重写已有章节：覆盖正文（HTML），旧内容存入版本历史。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧内容段落一\n\n旧内容段落二")
    _mark_first_chapter_manual(story_id)
    chapter_id = _chapter_rows(story_id)[0].id
    ctx = _ctx(story_id)
    read = await search_chapter_content(ctx, chapter_number=1)
    assert "正文版本：" in read
    base_version = _chapter_rows(story_id)[0].content_version

    result = await rewrite_chapter(
        ctx, chapter_number=1, content="新内容段落一\n\n新内容段落二",
        base_version=base_version,
    )
    assert "已重写第1章" in result
    ch = _chapter_rows(story_id)[0]
    assert ch.novel_content == "<p>新内容段落一</p><p>新内容段落二</p>"
    assert ch.content_source == "chat"

    with SessionLocal() as db:
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
    assert len(revs) == 1
    assert revs[0].novel_content == "<p>旧内容段落一</p><p>旧内容段落二</p>"


@pytest.mark.asyncio
@pytest.mark.parametrize("lo,hi,candidate,accepted", [
    (1300, 1700, 1897, 1500),
    (1500, 1600, 1657, 1550),
])
async def test_rewrite_rejects_out_of_range_before_snapshot_and_allows_same_version_retry(
    lo, hi, candidate, accepted,
):
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧内容")
    ctx = _ctx(story_id)
    ctx.deps.user_message = f"仅修订第1章，目标{lo}—{hi}字，其他章节不动。"
    await search_chapter_content(ctx, chapter_number=1)
    original = _chapter_rows(story_id)[0]

    rejected = await rewrite_chapter(
        ctx, chapter_number=1, content="新" * candidate,
        base_version=original.content_version,
    )
    assert rejected.startswith("⚠ 重写失败")
    assert f"候选正文 {candidate} 字，要求 {lo}～{hi} 字" in rejected
    assert "未写入" in rejected and "相同 base_version 重试" in rejected
    unchanged = _chapter_rows(story_id)[0]
    assert unchanged.novel_content == original.novel_content
    assert unchanged.content_version == original.content_version
    assert ctx.deps.turn_rewrites_used == 0
    assert (story_id, 1) in ctx.deps.chapter_read_receipts
    with SessionLocal() as db:
        assert db.query(ChapterRevision).filter_by(chapter_id=original.id).count() == 0

    result = await rewrite_chapter(
        ctx, chapter_number=1, content="新" * accepted,
        base_version=original.content_version,
    )
    assert f"（{accepted} 字" in result
    assert _chapter_rows(story_id)[0].word_count == accepted
    assert ctx.deps.turn_rewrites_used == 1
    assert (story_id, 1) not in ctx.deps.chapter_read_receipts
    with SessionLocal() as db:
        assert db.query(ChapterRevision).filter_by(chapter_id=original.id).count() == 1


@pytest.mark.asyncio
async def test_rewrite_warns_but_does_not_block_story_target_without_explicit_range(monkeypatch):
    from app.services.conversation_tools.writing import tool_rewrite

    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧内容")
    ctx = _ctx(story_id)
    ctx.deps.user_message = "请修订第1章"
    await search_chapter_content(ctx, chapter_number=1)

    async def target(_story_id):
        return 1500

    monkeypatch.setattr(tool_rewrite, "_bible_word_count", target)
    result = await rewrite_chapter(
        ctx, chapter_number=1, content="新" * 1701,
        base_version=_chapter_rows(story_id)[0].content_version,
    )
    assert "字数偏离作品目标 1300～1700 字" in result
    assert "未阻断修订" in result
    assert _chapter_rows(story_id)[0].word_count == 1701
    assert ctx.deps.turn_rewrites_used == 1


@pytest.mark.asyncio
async def test_rewrite_reviews_final_chapter_only_after_commit_and_resyncs_facts(monkeypatch):
    from app.services.conversation_tools.writing import tool_rewrite
    from app.services.final_chapter_review import FinalChapterReview, FinalGoal
    from app.services.outline_service import serialize_outline

    story_id = _mk_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        story.description = "哥哥失踪的原因尚未揭开"
        story.plots = serialize_outline([
            {"id": "v1", "text": "第一卷", "order": 0, "parentId": None},
            {"id": "c1", "text": "真相：揭示哥哥失踪原因", "order": 0, "parentId": "v1"},
        ])
        db.commit()
    await create_chapter(_ctx(story_id), title="真相", content="旧内容")
    ctx = _ctx(story_id)
    ctx.deps.user_message = "修订第1章"
    await search_chapter_content(ctx, chapter_number=1)
    version = _chapter_rows(story_id)[0].content_version
    events = []

    def after_write(_ctx, _number, *, kind):
        events.append(("sync", kind, _chapter_rows(story_id)[0].word_count))

    async def review(summary, body, _cfg, *, premise):
        events.append(("review", summary, _chapter_rows(story_id)[0].word_count))
        assert body == "哥哥主动躲进检修通道。" * 60
        assert premise == "哥哥失踪的原因尚未揭开"
        return FinalChapterReview((FinalGoal("揭示哥哥失踪原因", False),))

    monkeypatch.setattr(tool_rewrite, "_after_write_sync", after_write)
    monkeypatch.setattr(tool_rewrite, "review_final_chapter", review)
    result = await rewrite_chapter(
        ctx, chapter_number=1, content="哥哥主动躲进检修通道。" * 60,
        base_version=version,
    )
    assert [event[0] for event in events] == ["sync", "review"]
    assert "终章目标未证实/待修订" in result
    assert "全书闭环待核" in result
    next_ctx = _ctx(story_id)
    next_ctx.deps.turn_rewrites_used = 1
    await search_chapter_content(next_ctx, chapter_number=1)
    second = await rewrite_chapter(
        next_ctx, chapter_number=1, content="哥哥主动躲进检修通道。" * 60,
        base_version=_chapter_rows(story_id)[0].content_version,
    )
    assert "整章重写预算已用完" in second
    assert [event[0] for event in events] == ["sync", "review"]


@pytest.mark.asyncio
async def test_rewrite_chapter_keeps_title_by_default():
    """不传 title：保留原标题。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="夜访墓园", content="旧内容")
    ctx = _ctx(story_id)
    await search_chapter_content(ctx, chapter_number=1)
    await rewrite_chapter(
        ctx, chapter_number=1, content="新内容",
        base_version=_chapter_rows(story_id)[0].content_version,
    )
    assert _chapter_rows(story_id)[0].title == "夜访墓园"


@pytest.mark.asyncio
async def test_rewrite_chapter_not_found():
    """重写不存在的章节：抛异常，不落库。"""
    story_id = _mk_story()
    with pytest.raises(RuntimeError, match="没有第 5 章"):
        await rewrite_chapter(_ctx(story_id), chapter_number=5, content="内容", base_version=1)


@pytest.mark.asyncio
async def test_rewrite_requires_same_turn_full_read_and_matching_receipt():
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧内容")
    version = _chapter_rows(story_id)[0].content_version
    ctx = _ctx(story_id)

    with pytest.raises(RuntimeError, match="先用 search_chapter_content"):
        await rewrite_chapter(ctx, chapter_number=1, content="无回执覆盖", base_version=version)
    ctx = _ctx(story_id)
    await search_chapter_content(ctx, chapter_number=1)
    with pytest.raises(RuntimeError, match="版本回执不匹配"):
        await rewrite_chapter(ctx, chapter_number=1, content="伪造版本覆盖", base_version=version + 1)
    with pytest.raises(RuntimeError, match="先用 search_chapter_content"):
        await rewrite_chapter(_ctx(story_id), chapter_number=1, content="跨轮覆盖", base_version=version)
    assert _chapter_rows(story_id)[0].novel_content == "<p>旧内容</p>"


@pytest.mark.asyncio
async def test_rewrite_rejects_edit_after_read_without_snapshot():
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧内容")
    ctx = _ctx(story_id)
    await search_chapter_content(ctx, chapter_number=1)
    old_version = _chapter_rows(story_id)[0].content_version
    with SessionLocal() as db:
        chapter = db.query(Chapter).filter_by(story_id=story_id, chapter_number=1).one()
        chapter.novel_content = "<p>作者刚改的内容</p>"
        db.commit()

    with pytest.raises(Conflict, match="已被修改"):
        await rewrite_chapter(ctx, chapter_number=1, content="迟到的覆盖", base_version=old_version)
    chapter = _chapter_rows(story_id)[0]
    assert chapter.novel_content == "<p>作者刚改的内容</p>"
    with SessionLocal() as db:
        assert db.query(ChapterRevision).filter_by(chapter_id=chapter.id).count() == 0


@pytest.mark.asyncio
async def test_rewrite_rejects_recreated_chapter_with_same_version():
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧章")
    await create_chapter(_ctx(story_id), title="第二章", content="占位以防 SQLite 复用主键")
    ctx = _ctx(story_id)
    await search_chapter_content(ctx, chapter_number=1)
    old_id = _chapter_rows(story_id)[0].id
    old_version = _chapter_rows(story_id)[0].content_version
    with SessionLocal() as db:
        db.delete(db.get(Chapter, old_id))
        db.commit()
        db.add(Chapter(
            story_id=story_id, chapter_number=1, title="作者重建的一章",
            novel_content="<p>新章正文</p>",
        ))
        db.commit()
    current = _chapter_rows(story_id)[0]
    assert current.id != old_id
    assert current.content_version == old_version

    with pytest.raises(Conflict, match="已被修改或重建"):
        await rewrite_chapter(ctx, chapter_number=1, content="迟到的覆盖", base_version=old_version)
    assert _chapter_rows(story_id)[0].novel_content == "<p>新章正文</p>"


@pytest.mark.asyncio
async def test_rewrite_does_not_accept_truncated_or_tail_read():
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="长" * 6100)
    ctx = _ctx(story_id)
    result = await search_chapter_content(ctx, chapter_number=1)
    assert "不可用于整章重写" in result
    version = _chapter_rows(story_id)[0].content_version
    with pytest.raises(RuntimeError, match="先用 search_chapter_content"):
        await rewrite_chapter(ctx, chapter_number=1, content="短稿", base_version=version)

    short_story_id = _mk_story()
    await create_chapter(_ctx(short_story_id), title="第一章", content="短稿")
    tail_ctx = _ctx(short_story_id)
    await search_chapter_content(tail_ctx, chapter_number=1, tail=True)
    with pytest.raises(RuntimeError, match="先用 search_chapter_content"):
        await rewrite_chapter(
            tail_ctx, chapter_number=1, content="覆盖",
            base_version=_chapter_rows(short_story_id)[0].content_version,
        )


@pytest.mark.asyncio
async def test_rewrite_receipt_is_not_issued_by_keyword_or_for_other_chapter():
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="信封")
    await create_chapter(_ctx(story_id), title="第二章", content="车票")
    ctx = _ctx(story_id)
    await search_chapter_content(ctx, keyword="车票")
    assert ctx.deps.chapter_read_receipts == {}
    ctx = _ctx(story_id)
    await search_chapter_content(ctx, chapter_number=1)
    assert (story_id, 1) in ctx.deps.chapter_read_receipts
    assert (story_id, 2) not in ctx.deps.chapter_read_receipts
    with pytest.raises(RuntimeError, match="先用 search_chapter_content"):
        await rewrite_chapter(
            ctx, chapter_number=2, content="另一章覆盖",
            base_version=_chapter_rows(story_id)[1].content_version,
        )


# ─── 快照 / 撤销支撑 ────────────────────────────────


@pytest.mark.asyncio
async def test_append_snapshots_previous_content():
    """追加前自动快照旧内容（供前端撤销恢复）。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="已有内容")
    chapter_id = _chapter_rows(story_id)[0].id

    await append_to_chapter(_ctx(story_id), chapter_number=1, content="追加内容")

    with SessionLocal() as db:
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
    assert len(revs) == 1
    assert revs[0].novel_content == "<p>已有内容</p>"


@pytest.mark.asyncio
async def test_append_to_empty_chapter_also_snapshots():
    """追加到空章节也建快照（空内容），撤销才能恢复到空。"""
    story_id = _mk_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        db.add(Chapter(
            user_id=1, story_id=story.id, volume_id=None,
            chapter_number=1, title="空章", novel_content=None,
        ))
        db.commit()
        chapter_id = db.query(Chapter).filter_by(story_id=story.id).first().id

    await append_to_chapter(_ctx(story_id), chapter_number=1, content="首次写入")

    with SessionLocal() as db:
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
    assert len(revs) == 1
    assert revs[0].novel_content is None  # 空内容快照，restore 后章节回到空


# ─── 缓存行为 ───────────────────────────────────────


@pytest.mark.asyncio
async def test_outline_status_is_read_fresh_after_write():
    """大纲状态不依赖跨请求缓存，写入后立即显示最新正文状态。"""
    from app.services import conversation_tools as ct
    from app.services.outline_service import serialize_outline

    story_id = _mk_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        story.plots = serialize_outline([
            {"id": "n1", "text": "第一卷：相遇", "order": 0, "parentId": None},
            {"id": "n2", "text": "第1章：初识", "order": 0, "parentId": "n1"},
        ])
        db.commit()

    ct._invalidate_story_cache(story_id)
    first = await get_story_outline(_ctx(story_id))
    assert "第一卷：相遇" in first
    await create_chapter(_ctx(story_id), title="第一章", content="内容")
    latest = await get_story_outline(_ctx(story_id))
    assert "已写2字" in latest


@pytest.mark.asyncio
async def test_outline_author_edit_is_visible_without_process_cache_invalidation():
    """另一进程/编辑器改了规划，下一次读取不能继续返回五分钟旧大纲。"""
    from app.services.outline_service import serialize_outline

    story_id = _mk_story()
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        story.plots = serialize_outline([
            {"id": "v", "text": "第一卷", "order": 0, "parentId": None},
            {"id": "c", "text": "第1章：旧方向", "order": 0, "parentId": "v"},
        ])
        db.commit()

    assert "旧方向" in await get_story_outline(_ctx(story_id))
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        story.plots = serialize_outline([
            {"id": "v", "text": "第一卷", "order": 0, "parentId": None},
            {"id": "c", "text": "第1章：作者新方向", "order": 0, "parentId": "v"},
        ])
        db.commit()

    latest = await get_story_outline(_ctx(story_id))
    assert "作者新方向" in latest
    assert "旧方向" not in latest


class TestWriteSlotReleasedOnFailure:
    """写失败（未落库）必须放回「本章本轮已写过」的占位，否则本轮重试被自己拒绝。

    2026-09-22 实测：第 7 章首次调用遇上游断流（incomplete chunked read，已流 2535 字
    但未落库），第二次调用被拒「第7章本轮已经写过了」→ 作者看到「第 7 章未能写入」。
    """

    class _Deps:
        def __init__(self):
            self.turn_written_chapters = []

    def test_release_puts_slot_back(self):
        from app.services.conversation_tools.writing._guard import (
            _release_chapter_slot,
            _same_chapter_write_refusal,
        )

        deps = self._Deps()
        assert _same_chapter_write_refusal(deps, 7) is None       # 第一次放行并占位
        assert _same_chapter_write_refusal(deps, 7) is not None   # 第二次被拒
        _release_chapter_slot(deps, 7)                            # 失败 → 放回
        assert _same_chapter_write_refusal(deps, 7) is None       # 重试放行

    def test_release_is_idempotent(self):
        from app.services.conversation_tools.writing._guard import _release_chapter_slot

        deps = self._Deps()
        _release_chapter_slot(deps, 7)   # 没占位也不炸
        _release_chapter_slot(deps, 7)
        assert deps.turn_written_chapters == []

    def test_blank_chapter_detection(self):
        """占位是否该放回，取决于「有没有真的写出正文」。"""
        from app.services.conversation_tools.writing._guard import _is_blank_chapter

        assert _is_blank_chapter("") is True
        assert _is_blank_chapter("<p>（空）</p>") is True
        assert _is_blank_chapter("<p>" + "正文" * 50 + "</p>") is False
