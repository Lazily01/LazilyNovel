"""事件循环治理的承重回归：重同步读被搬进线程后，出参口径必须一字不变。

这些用例盯的不是「有没有用 to_thread」，而是搬动之后的**行为**：
- 搬走的那段读必须仍然读到同一批数据（少读一章 = 交付清单漏一章、
  开写状态卡少一章上下文）；
- 搬进线程的函数自开 Session，不能再依赖请求级 db（请求断开后 db 已关）；
- 参数在跨线程传递后不能变形（卷的章号边界、章节 id）。
"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.deps import get_text_config
from app.models.analysis_result import AnalysisResult
from app.services.text_model import TextModelConfig
from shared.models.chapter import Chapter, ChatMessage
from shared.models.story import Story, Volume
from shared.models.user import User, UserRole, UserStatus


@pytest.fixture()
def seeded():
    """一个作品：第1卷 2 章（有正文）、第2卷 1 章（空正文占位）。"""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    db.query(AnalysisResult).filter(AnalysisResult.story_id == 1).delete()
    db.query(Chapter).filter(Chapter.story_id == 1).delete()
    db.query(Volume).filter(Volume.story_id == 1).delete()
    db.query(Story).filter(Story.user_id == 1).delete()
    db.query(User).filter(User.id == 1).delete()
    db.commit()

    db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active))
    db.add(Story(id=1, title="测试作品", user_id=1))
    db.commit()

    v1 = Volume(story_id=1, volume_number=1, title="第1卷")
    v2 = Volume(story_id=1, volume_number=2, title="第2卷")
    db.add_all([v1, v2])
    db.commit()

    ch1 = Chapter(story_id=1, volume_id=v1.id, chapter_number=1, title="第1章",
                  novel_content="<p>林晓推开木门，屋里没有人。</p>")
    ch2 = Chapter(story_id=1, volume_id=v1.id, chapter_number=2, title="第2章",
                  novel_content="<p>陈默在雨后的小巷里等了很久。</p>")
    ch3 = Chapter(story_id=1, volume_id=v2.id, chapter_number=3, title="第3章",
                  novel_content="")
    db.add_all([ch1, ch2, ch3])
    db.commit()
    ids = {"ch1": ch1.id, "ch2": ch2.id, "ch3": ch3.id, "v1": v1.id, "v2": v2.id}
    db.close()

    with TestClient(app) as c:
        yield c, ids


def test_writing_context_still_returns_recent_chapters(seeded):
    """开写状态卡：搬进线程后最近章节与已生成摘要都要照旧带回来。"""
    c, ids = seeded
    db = SessionLocal()
    db.add(AnalysisResult(story_id=1, chapter_id=ids["ch1"],
                          analysis_type="chapter_summary", summary="第1章摘要：林晓回家。"))
    db.commit()
    db.close()

    async def fake_world_state(story_id, *, chapter_end, include_planned_foreshadowing):
        assert story_id == 1
        assert chapter_end == 2
        assert include_planned_foreshadowing is False
        return {"characters": []}

    async def unknown_presence(story_id, chapter_number):
        assert (story_id, chapter_number) == (1, 2)
        return None

    async def no_corrections(*args, **kwargs):
        return []

    with patch("app.services.memory_facts.get_story_world_state", fake_world_state), \
         patch("app.services.memory_facts.get_explicit_chapter_presence", unknown_presence), \
         patch("app.services.memory_facts.get_chapter_memory_fact", unknown_presence), \
         patch("app.services.memory_facts._load_fact_corrections", no_corrections):
        resp = c.get(f"/api/chapters/{ids['ch2']}/writing-context")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    numbers = [r["chapter_number"] for r in data["recent_chapters"]]
    assert numbers == [1], f"当前章之前的章节列表错了：{numbers}"
    assert data["recent_chapters"][0]["summary"] == "第1章摘要：林晓回家。", \
        "已生成摘要没挂回章节，状态卡会显示成未生成"


def test_contract_check_covers_written_chapters_and_skips_empty(seeded):
    """交付清单核对：有正文的章要逐章出结论，空章不占位。"""
    c, _ids = seeded

    resp = c.post("/api/stories/1/contract-check", json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    checked = [row["chapter_number"] for row in data["chapters"]]
    assert checked == [1, 2], f"空章第3章不该进核对结果：{checked}"
    assert data["checked"] == 2
    assert all("ok" in row and "failed" in row for row in data["chapters"])


def test_contract_check_honours_chapter_filter(seeded):
    """只核指定章时不能把全书都算进去（前端按章标记）。"""
    c, _ids = seeded

    resp = c.post("/api/stories/1/contract-check", json={"chapter_numbers": [2]})
    assert resp.status_code == 200, resp.text
    assert [row["chapter_number"] for row in resp.json()["chapters"]] == [2]


def test_outline_check_prompt_includes_written_chapters(seeded):
    """大纲检查：搬进线程的「读已写章节正文」必须真的喂进提示词。"""
    c, _ids = seeded
    db = SessionLocal()
    story = db.get(Story, 1)
    story.plots = [{"id": "n1", "text": "第1章 回家", "order": 0, "parentId": None}]
    db.commit()
    db.close()

    captured: dict = {}

    async def fake_complete_chat(messages, cfg, **kwargs):
        captured["messages"] = messages
        return '{"summary": "检查完成", "issues": []}'

    # 文本模型端点依赖真实 API Key；这条用例只验「读进提示词」，直接给一份假配置
    app.dependency_overrides[get_text_config] = lambda: TextModelConfig(
        base_url="http://stub.local/v1", model="stub", api_key="stub"
    )
    try:
        with patch("app.routers.outlines.complete_chat", fake_complete_chat):
            resp = c.post("/api/stories/1/outline/check", json={})
    finally:
        app.dependency_overrides.pop(get_text_config, None)

    assert resp.status_code == 200, resp.text
    prompt = "\n".join(m["content"] for m in captured["messages"])
    assert "推开门" in prompt or "木门" in prompt, \
        "已写章节正文没进提示词——大纲检查会盲审"


def test_build_graph_volume_uses_volume_bounds(seeded):
    """按卷同步：只投影章号后，首尾边界必须仍然正确。"""
    c, ids = seeded
    calls: list[dict] = []

    async def fake_start(story_id, **kwargs):
        calls.append({"story_id": story_id, **kwargs})
        return "task-1", None

    with patch("app.routers.graph.memory_facts.start_fact_extraction", fake_start):
        resp = c.post(f"/api/stories/1/volumes/{ids['v1']}/build-graph")

    assert resp.status_code == 200, resp.text
    assert calls and calls[0]["chapter_start"] == 1 and calls[0]["chapter_end"] == 2, \
        f"第1卷边界不对（应为 1→2，空章也算边界）：{calls}"


def test_build_graph_chapter_skips_placeholder(seeded):
    """单章同步：空正文占位章直接跳过（不烧钱），有正文的章正常起任务。"""
    c, ids = seeded
    calls: list[dict] = []

    async def fake_start(story_id, **kwargs):
        calls.append({"story_id": story_id, **kwargs})
        return "task-1", None

    with patch("app.routers.graph.memory_facts.start_fact_extraction", fake_start):
        empty = c.post(f"/api/stories/1/chapters/{ids['ch3']}/build-graph")
        assert empty.status_code == 200, empty.text
        assert empty.json()["task_id"] is None
        assert calls == [], "空章不该起抽取任务"

        wrote = c.post(f"/api/stories/1/chapters/{ids['ch1']}/build-graph")
        assert wrote.status_code == 200, wrote.text

    assert calls and calls[0]["chapter_start"] == 1 and calls[0]["chapter_end"] == 1
    assert calls[0]["force"] is True, "写完单章重抽必须 force"


def test_build_graph_chapter_rejects_foreign_chapter(seeded):
    """跨作品章节 id 不能借路径参数越权（章节不存在要报错而不是静默）。"""
    c, _ids = seeded
    resp = c.post("/api/stories/1/chapters/999999/build-graph")
    assert resp.status_code == 400, resp.text


def test_character_presence_reports_last_appearance(seeded):
    """角色消失预警：全书正文照旧参与匹配。"""
    c, _ids = seeded

    async def fake_characters(story_id):
        return [{"name": "林晓"}, {"name": "陈默"}, {"name": "从未出场"}]

    with patch("app.services.memory_facts.get_all_characters", fake_characters):
        resp = c.get("/api/stories/1/character-presence")

    assert resp.status_code == 200, resp.text
    data = resp.json()
    by_name = {row["name"]: row["last_chapter"] for row in data["characters"]}
    assert by_name == {"林晓": 1, "陈默": 2, "从未出场": None}, \
        f"最后出场章号匹配错了：{by_name}"
    assert data["current_chapter"] == 3, "当前章应取章号最大的那一章"


def test_character_snapshot_finds_latest_context(seeded):
    """角色现状快照沿用已核实的服务投影，不再猜测名字首次提及的上下文。"""
    c, _ids = seeded

    async def fake_snapshot(story_id, name):
        assert (story_id, name) == (1, "陈默")
        return {"name": name, "last_chapter": 2, "last_appearance": "陈默在雨后的小巷里等了很久。",
                "relationships": [], "key_events": [], "pending_foreshadowing": []}

    with patch("app.services.memory_facts.get_character_snapshot", fake_snapshot):
        resp = c.get("/api/stories/1/character-snapshot", params={"name": "陈默"})

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["last_chapter"] == 2, f"倒序匹配错了：{data}"
    assert "陈默" in data["last_appearance"]
    assert "<p>" not in data["last_appearance"], "摘录必须是纯文本，不能带 HTML 标签"


# ─── 第二批（审计脚本复查时补抓的 4 个 async 路由）────────────────


@pytest.fixture()
def stub_text_config():
    """文本模型端点依赖真实 API Key：用例里统一给一份假配置。"""
    app.dependency_overrides[get_text_config] = lambda: TextModelConfig(
        base_url="http://stub.local/v1", model="stub", api_key="stub"
    )
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_text_config, None)


def test_anchors_preview_feeds_previous_ending(seeded):
    """写前预览：上一章结尾（纯文本末 1500 字）搬进线程后仍要喂给锚点组装。"""
    c, _ids = seeded
    captured: dict = {}

    async def fake_build_writing_anchors(story_id, summary, prev_ending, protagonist_name, chapter):
        captured["prev_ending"] = prev_ending
        return "", ""

    async def fake_bible_anchor(story_id, chapter):
        return "林晓", ""

    async def fake_craft_anchor(story_id, chapter):
        return ""

    with patch("app.services.conversation_tools.anchors._build_writing_anchors", fake_build_writing_anchors), \
         patch("app.services.conversation_tools.writing._build_bible_anchor", fake_bible_anchor), \
         patch("app.services.conversation_tools.writing._build_craft_anchor", fake_craft_anchor):
        resp = c.get("/api/stories/1/anchors-preview", params={"chapter": 2})

    assert resp.status_code == 200, resp.text
    assert "木门" in captured["prev_ending"], \
        f"上一章结尾没传进锚点组装（写作前预览会变成黑盒）：{captured}"
    assert "<p>" not in captured["prev_ending"], "结尾摘录必须是纯文本"


def test_anchors_preview_first_chapter_has_no_previous(seeded):
    """第 1 章没有上一章：结尾为空，不能因为查不到章节就报错。"""
    c, _ids = seeded
    captured: dict = {}

    async def fake_build_writing_anchors(story_id, summary, prev_ending, protagonist_name, chapter):
        captured["prev_ending"] = prev_ending
        return "", ""

    async def fake_bible_anchor(story_id, chapter):
        return "", ""

    async def fake_craft_anchor(story_id, chapter):
        return ""

    with patch("app.services.conversation_tools.anchors._build_writing_anchors", fake_build_writing_anchors), \
         patch("app.services.conversation_tools.writing._build_bible_anchor", fake_bible_anchor), \
         patch("app.services.conversation_tools.writing._build_craft_anchor", fake_craft_anchor):
        resp = c.get("/api/stories/1/anchors-preview", params={"chapter": 1})

    assert resp.status_code == 200, resp.text
    assert captured["prev_ending"] == ""


def test_quality_assessment_reads_plain_body(seeded, stub_text_config):
    """五维打分：正文的读 + 去标签搬进线程后，喂给标尺的仍是无标签正文。"""
    c, _ids = seeded
    captured: dict = {}

    async def fake_rubric(chapter_title, chapter_body, story_premise, target_words, cfg):
        captured.update(title=chapter_title, body=chapter_body)
        return {"rhythm": 80}

    with patch("app.services.chapter_quality.build_quality_rubric", fake_rubric):
        resp = c.post("/api/stories/1/chapters/1/quality")

    assert resp.status_code == 200, resp.text
    assert captured["title"] == "第1章"
    assert "木门" in captured["body"], f"正文没读到：{captured}"
    assert "<p>" not in captured["body"], "标尺要的是纯文本正文"


def test_quality_assessment_empty_and_missing_chapter(seeded, stub_text_config):
    """空正文占位章要有明确提示；章节不存在要 404，不能把两者混成一种结果。"""
    c, _ids = seeded

    empty = c.post("/api/stories/1/chapters/3/quality")
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"ok": False, "reason": "章节还没有正文"}

    missing = c.post("/api/stories/1/chapters/999/quality")
    assert missing.status_code == 404, missing.text


def test_summarize_recent_reuses_cache_and_persists(seeded, stub_text_config):
    """摘要：第二次点「生成摘要」必须复用缓存，不再烧 token（搬线程后缓存判定照旧）。"""
    c, ids = seeded
    calls: list[str] = []

    async def fake_complete_chat(messages, cfg, **kwargs):
        calls.append(messages[-1]["content"])
        return "第1章摘要：林晓回家发现屋里没人。"

    with patch("app.services.text_model.complete_chat", fake_complete_chat):
        first = c.post(f"/api/chapters/{ids['ch2']}/writing-context/summarize",
                       json={"chapter_ids": [ids["ch1"]]})
        assert first.status_code == 200, first.text
        row = first.json()["summaries"][0]
        assert row["chapter_number"] == 1
        assert row["summary"] == "第1章摘要：林晓回家发现屋里没人。"
        assert row["word_count"] > 0, "字数口径不能因为搬线程变成 0"
        assert "木门" in calls[0], "章节正文没进摘要提示词"

        second = c.post(f"/api/chapters/{ids['ch2']}/writing-context/summarize",
                        json={"chapter_ids": [ids["ch1"]]})
        assert second.status_code == 200, second.text

    assert second.json()["summaries"][0]["summary"] == row["summary"]
    assert len(calls) == 1, f"缓存没生效，重复烧了 {len(calls)} 次 LLM"

    db = SessionLocal()
    try:
        persisted = (
            db.query(AnalysisResult)
            .filter(AnalysisResult.chapter_id == ids["ch1"],
                    AnalysisResult.analysis_type == "chapter_summary")
            .all()
        )
    finally:
        db.close()
    assert len(persisted) == 1, "摘要没落库，下次打开又得重烧"


def test_summarize_recent_rejects_unknown_chapters(seeded, stub_text_config):
    """章节 id 全不属于本作品时要报错，而不是返回空列表让前端以为「没有最近章节」。"""
    c, ids = seeded
    resp = c.post(f"/api/chapters/{ids['ch2']}/writing-context/summarize",
                  json={"chapter_ids": [999999]})
    assert resp.status_code == 400, resp.text


def test_generate_novel_from_chat_history_persists(seeded, stub_text_config):
    """从对话生成正文：历史读与落库都搬进线程后，仍要拿到全部历史并写入章节。"""
    c, ids = seeded
    db = SessionLocal()
    try:
        db.query(ChatMessage).filter(ChatMessage.chapter_id == ids["ch2"]).delete()
        db.add_all([
            ChatMessage(user_id=1, chapter_id=ids["ch2"], role="user", content="让陈默在巷子里等一个人"),
            ChatMessage(user_id=1, chapter_id=ids["ch2"], role="assistant", content="好的，他等的是林晓"),
        ])
        db.commit()
    finally:
        db.close()

    seen: dict = {}

    async def fake_generate_novel(history, cfg):
        seen["history"] = history
        return "陈默在雨后的小巷里等了很久。"

    async def noop_schedule(*args, **kwargs):
        return None

    with patch("app.routers.ai.generate_novel", fake_generate_novel), \
         patch("app.services.volume_roll.schedule_next_volume_beats", noop_schedule):
        resp = c.post(f"/api/chapters/{ids['ch2']}/generate-novel")

    assert resp.status_code == 200, resp.text
    assert [m["content"] for m in seen["history"]] == [
        "让陈默在巷子里等一个人", "好的，他等的是林晓"
    ], f"对话历史读少了或读乱了：{seen}"

    db = SessionLocal()
    try:
        chapter = db.get(Chapter, ids["ch2"])
        assert chapter.novel_content == "陈默在雨后的小巷里等了很久。", "生成的正文没落库"
        assert chapter.content_source == "chat"
        roles = [
            m.role for m in db.query(ChatMessage)
            .filter(ChatMessage.chapter_id == ids["ch2"])
            .order_by(ChatMessage.created_at)
            .all()
        ]
    finally:
        db.close()
    assert roles == ["user", "assistant", "assistant"], f"没留生成记录：{roles}"


def test_generate_novel_rejects_imported_chapter(seeded, stub_text_config):
    """导入的章节不能走「从对话生成正文」，越权和数据覆盖都挡在入口。"""
    c, ids = seeded
    db = SessionLocal()
    try:
        chapter = db.get(Chapter, ids["ch1"])
        chapter.content_source = "import"
        db.commit()
    finally:
        db.close()

    with patch("app.routers.ai.generate_novel", _never_called):
        resp = c.post(f"/api/chapters/{ids['ch1']}/generate-novel")
    assert resp.status_code == 409, resp.text


async def _never_called(*args, **kwargs):  # pragma: no cover - 只在断言路径上防调用
    raise AssertionError("导入章节不该走到生成正文这一步")
