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
from shared.models.chapter import Chapter
from app.models.chapter_revision import ChapterRevision
from shared.models.story import Story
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
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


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
    chapter_id = _chapter_rows(story_id)[0].id

    result = await write_chapter(_ctx_with_cfg(story_id), chapter_number=1)

    assert "已写完第1章" in result
    ch = _chapter_rows(story_id)[0]
    assert ch.title == "初识"  # 章名保持大纲不变
    assert ch.novel_content.startswith("<p>第一段正文")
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

    async def fake_load(novel_id):
        return "设定文本"

    async def fake_check(text, world_state):
        return [{"sentence": "票根", "issue": "未使用的票不能叫票根", "severity": "high"}]

    monkeypatch.setattr(cs, "load_world_state", fake_load)
    monkeypatch.setattr(cs, "check_chapter_consistency", fake_check)

    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="正文内容")
    # 意图闸（2026-09-22）：自检已内置流水线，只有作者明确要求时才放行单独调用
    ctx = _ctx(story_id)
    ctx.deps.user_message = "帮我检查一下这一章"
    result = await check_chapter(ctx, chapter_number=1)

    assert "票根" in result
    assert "严重" in result
    from app.models.analysis_result import AnalysisResult
    with SessionLocal() as db:
        rows = db.query(AnalysisResult).filter_by(story_id=story_id).all()
    assert len(rows) == 1
    assert rows[0].analysis_type == "consistency"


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
    assert "自检通过" in result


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
    result = await append_to_chapter(_ctx(story_id), chapter_number=1, content="结尾一段。\n\n再一段。")
    assert "已追加到第1章" in result
    ch = _chapter_rows(story_id)[0]
    assert ch.novel_content == "<p>开头段</p><p>结尾一段。</p><p>再一段。</p>"


@pytest.mark.asyncio
async def test_append_to_chapter_not_found():
    """追加到不存在的章节：抛异常，不落库。"""
    story_id = _mk_story()
    with pytest.raises(RuntimeError, match="没有第 9 章"):
        await append_to_chapter(_ctx(story_id), chapter_number=9, content="内容")


# ─── search_chapter_content（tail 语义） ──────────────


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


# ─── rewrite_chapter ───────────────────────────────


@pytest.mark.asyncio
async def test_rewrite_chapter_overwrites_and_snapshots():
    """重写已有章节：覆盖正文（HTML），旧内容存入版本历史。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="第一章", content="旧内容段落一\n\n旧内容段落二")
    chapter_id = _chapter_rows(story_id)[0].id

    result = await rewrite_chapter(
        _ctx(story_id), chapter_number=1, content="新内容段落一\n\n新内容段落二",
    )
    assert "已重写第1章" in result
    ch = _chapter_rows(story_id)[0]
    assert ch.novel_content == "<p>新内容段落一</p><p>新内容段落二</p>"

    with SessionLocal() as db:
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
    assert len(revs) == 1
    assert revs[0].novel_content == "<p>旧内容段落一</p><p>旧内容段落二</p>"


@pytest.mark.asyncio
async def test_rewrite_chapter_keeps_title_by_default():
    """不传 title：保留原标题。"""
    story_id = _mk_story()
    await create_chapter(_ctx(story_id), title="夜访墓园", content="旧内容")
    await rewrite_chapter(_ctx(story_id), chapter_number=1, content="新内容")
    assert _chapter_rows(story_id)[0].title == "夜访墓园"


@pytest.mark.asyncio
async def test_rewrite_chapter_not_found():
    """重写不存在的章节：抛异常，不落库。"""
    story_id = _mk_story()
    with pytest.raises(RuntimeError, match="没有第 5 章"):
        await rewrite_chapter(_ctx(story_id), chapter_number=5, content="内容")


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
async def test_outline_cache_invalidated_after_write():
    """写入章节后大纲缓存失效（有内容的结果缓存后，写入触发清空）。"""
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
    # 第二次命中缓存
    cached = ct._cache_get(f"{story_id}:outline")
    assert cached is not None
    # 写入章节 → 缓存清空
    await create_chapter(_ctx(story_id), title="第一章", content="内容")
    assert ct._cache_get(f"{story_id}:outline") is None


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
