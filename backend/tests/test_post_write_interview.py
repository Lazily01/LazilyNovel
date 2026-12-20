"""写满 3~5 章后的「读后访谈 -> 定/改大纲」及空白建书延迟规划契约测试。"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.core.security import encrypt_secret
from app.main import app
from app.services import post_write_interview, story_interview
from app.services.blueprint_service import get_story_blueprint
from app.services.story_service import get_story_bible, set_bible_word_count
from shared.models.chapter import Chapter
from shared.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
from shared.models.story import Volume
from shared.models.user import User


@pytest.fixture(autouse=True)
def _fresh_db():
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture()
def client():
    db = SessionLocal()
    try:
        if not db.query(User).first():
            db.add(User(id=1, username="admin", nickname="admin", password_hash="x"))
            db.flush()
        if not db.query(LLMEndpoint).first():
            db.add(
                LLMEndpoint(
                    user_id=1,
                    name="test-llm",
                    kind=LLMEndpointKind.text.value,
                    base_url="http://127.0.0.1:9999/v1",
                    api_key_enc=encrypt_secret("test-key"),
                    model="test-model",
                    is_active=True,
                )
            )
        db.commit()
    finally:
        db.close()
    with TestClient(app) as c:
        yield c


def _seed_three_chapters(story_id: int) -> None:
    prose = (
        "三更鼓刚敲过朱雀大街，沈砚推开值夜司东厢门，发现门栓上挂着半截染水渍的旧部腰牌。"
        "茶寮老瞎子压低声音提醒他，药铺女大夫白露傍晚去了城南义庄，临走留下双鱼纹铜匙。"
    )
    with SessionLocal() as db:
        vol = db.query(Volume).filter(Volume.story_id == story_id).first()
        ch1 = db.query(Chapter).filter(Chapter.story_id == story_id, Chapter.chapter_number == 1).first()
        ch1.title = "铜漏停了"
        ch1.novel_content = f"<p>{prose}</p>"
        ch1.word_count = len(prose)
        for no, title in [(2, "死档活名"), (3, "双鱼铜匙")]:
            db.add(
                Chapter(
                    user_id=1,
                    story_id=story_id,
                    volume_id=vol.id,
                    chapter_number=no,
                    title=title,
                    novel_content=f"<p>{prose}</p>",
                    word_count=len(prose),
                )
            )
        set_bible_word_count(db, story_id, 2400)
        db.commit()


def test_defer_planning_skips_bootstrap_and_keeps_outline_empty(client, monkeypatch):
    called = []
    monkeypatch.setattr(
        "app.services.story_bootstrap.spawn_post_bootstrap",
        lambda *a, **k: called.append(a[0]) or "unexpected-task",
    )

    resp = client.post(
        "/api/stories",
        json={"title": "纯手写空白书", "defer_planning": True},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "planning_task_id" not in data
    assert called == []

    outline_resp = client.get(f"/api/stories/{data['id']}/outline")
    assert outline_resp.status_code == 200
    assert outline_resp.json()["nodes"] == []


def test_pre_book_interview_forwards_description_without_filler_question():
    messages = story_interview.build_messages(
        tags={
            "title": "值夜档案",
            "description": "失忆更夫沈砚在旧案卷宗里发现自己的销户记录。",
            "genre": "悬疑",
            "era": "古代",
            "audience": "all",
            "perspective": "third",
        },
        history=[],
        message="",
        stage="idea",
    )
    ctx = messages[1]["content"]
    assert "一句话简介：失忆更夫沈砚" in ctx
    assert "不要再问「你有没有想法」这种空话" in ctx


def test_post_interview_status_and_preference(client):
    resp = client.post("/api/stories", json={"title": "长安夜", "defer_planning": True})
    story_id = resp.json()["id"]
    _seed_three_chapters(story_id)

    st = client.get(f"/api/stories/{story_id}/outline/post-interview/status").json()
    assert st["written_count"] == 3
    assert st["has_outline"] is False
    assert st["mode"] == "generate"
    assert st["recommended_threshold"] == 3

    pref = client.post(
        f"/api/stories/{story_id}/outline/post-interview/preference",
        json={"threshold": 5, "dismissed_threshold": 3},
    )
    assert pref.status_code == 200
    assert pref.json()["threshold"] == 5

    st2 = client.get(f"/api/stories/{story_id}/outline/post-interview/status").json()
    assert st2["recommended_threshold"] == 5
    assert st2["dismissed_threshold"] == 3


def test_post_interview_prepare_turn_draft_and_commit_end_to_end(client, monkeypatch):
    resp = client.post("/api/stories", json={"title": "长安夜", "genre": "悬疑", "defer_planning": True})
    story_id = resp.json()["id"]
    _seed_three_chapters(story_id)

    async def fake_complete_chat(messages, cfg, **kwargs):
        sys_prompt = messages[0]["content"]
        if "五维故事支撑体检" in sys_prompt:
            return json.dumps({
                "world_tone": "写实古装探案，主角为值夜司小吏，无超自然能力",
                "protagonist_fact": "沈砚，值夜司小吏，握有师父旧部腰牌",
                "cast_facts": ["老瞎子（茶寮线人）", "白露（药铺女大夫，赴城南义庄）"],
                "hooks_and_clues": ["双鱼纹铜匙", "第3章末尾药铺门外三声竹梆"],
                "solid_pillars": ["人设与旧案羁绊清楚", "双鱼铜匙+三声竹梆紧扣"],
                "weakest_pillar": "作为底层小吏面对义庄暗哨，缺少可动用的破局杠杆",
                "pillars_ready": False,
                "chapter_summaries": [
                    {"chapter_number": 1, "title": "铜漏停了", "summary": "沈砚在东厢房栓发现师父旧部腰牌。"},
                    {"chapter_number": 2, "title": "死档活名", "summary": "老瞎子点破女大夫打听沈家老宅。"},
                    {"chapter_number": 3, "title": "双鱼铜匙", "summary": "沈砚拿到白露留下的铜匙，门外响起竹梆声。"},
                ],
                "drift_notes": [],
                "opening_note": "我刚读完前 3 章，腰牌、老瞎子和义庄三条线收在铜匙这一刻，节奏很紧。",
                "first_question": {
                    "field": "missing_support",
                    "focus_label": "第4章小吏破局杠杆",
                    "why_ask": "前三章线索紧凑，但沈砚眼下无权调兵，第4章如何避开死局冲进义庄最关键。",
                    "ask": "门外三声竹梆响起后，第4章开篇沈砚怎么借当前小吏身份去城南义庄？",
                    "options": [
                        {"text": "他翻药铺后窗甩开暗哨，冒充值夜司巡夜文书先潜进义庄堵白露", "hint": "推力：第4章立刻交锋 · 隐患：值夜司身份易露馅"},
                        {"text": "他故意吹熄风灯装作中计，放来人进屋再反锁套出幕后人", "hint": "推力：先摸清竹梆背后派系 · 隐患：白露险些被灭口"},
                        {"text": "他折回茶寮拉老瞎子牵制暗哨，自己沿河渠潜入义庄侧门", "hint": "推力：保住后续线人网 · 隐患：老瞎子卷入险境"},
                    ],
                },
            }, ensure_ascii=False)
        if "绝不为凑轮次而硬问" in sys_prompt:
            return json.dumps({
                "ack": "明白，直接翻窗甩开暗哨进义庄，第4章开篇张力直接拉满。",
                "ready_for_draft": True,
                "question": None,
            }, ensure_ascii=False)
        return json.dumps({
            "volume_title": "第一卷 铜漏夜行",
            "full_story_note": "沈砚持双鱼铜匙夜探义庄，在毫无外挂的前提下凭暗档记忆查明三年前销户真相。",
            "upcoming_chapters": [
                {
                    "chapter_number": 4,
                    "title": "第4章 义庄铁柜",
                    "summary": "沈砚甩开暗哨闯入义庄，与正撬铁柜的白露对峙，逼出半页旧名册。",
                    "status": "new",
                    "reason": "直接承接第3章竹梆与双鱼铜匙选择",
                },
                {
                    "chapter_number": 5,
                    "title": "第5章 押字错位",
                    "summary": "两人借名册比对当年值守押字，发现大理寺少卿私调死档证据。",
                    "status": "new",
                    "reason": "推进3~5章首轮翻盘",
                },
            ],
            "cast_updates": [
                {"name": "白露", "role": "关键盟友", "state": "实为查清旧案真相而潜入义庄，暂与沈砚互相防备合作"}
            ],
            "new_foreshadowing": [
                {"seed": "双鱼纹铜匙配对的另一把去向", "setup_chapter": 3, "payoff": "开启少卿私库密匣", "payoff_chapter": 8, "owner": "白露"}
            ],
        }, ensure_ascii=False)

    monkeypatch.setattr(post_write_interview, "complete_chat", fake_complete_chat)

    prep = client.post(f"/api/stories/{story_id}/outline/post-interview/prepare").json()
    assert prep["analysis"]["mode"] == "generate"
    assert prep["analysis"]["world_tone"] == "写实古装探案，主角为值夜司小吏，无超自然能力"
    assert prep["question"]["why_ask"]
    assert len(prep["question"]["options"]) == 3

    turn = client.post(
        f"/api/stories/{story_id}/outline/post-interview/turn",
        json={
            "analysis": prep["analysis"],
            "qa_history": [{"question": prep["question"]["ask"], "answer": "翻后窗"}],
            "answer": "翻后窗直奔义庄，先查白露动机",
        },
    ).json()
    assert turn["ready_for_draft"] is True

    draft = client.post(
        f"/api/stories/{story_id}/outline/post-interview/draft",
        json={"analysis": prep["analysis"], "qa_history": [{"answer": "翻后窗直奔义庄"}]},
    ).json()
    assert [c["chapter_number"] for c in draft["chapters"]] == [1, 2, 3, 4, 5]
    assert draft["chapters"][0]["status"] == "written"
    assert draft["chapters"][3]["status"] == "new"

    commit = client.post(
        f"/api/stories/{story_id}/outline/post-interview/commit",
        json={
            "volume_title": draft["volume_title"],
            "chapters": draft["chapters"],
            "full_story_note": draft["full_story_note"],
            "protagonist_fact": prep["analysis"]["protagonist_fact"],
            "world_tone": prep["analysis"]["world_tone"],
            "cast_updates": draft["cast_updates"],
            "new_foreshadowing": draft["new_foreshadowing"],
            "written_count": 3,
            "mode": "generate",
        },
    )
    assert commit.status_code == 200, commit.text
    nodes = commit.json()["nodes"]
    assert len([n for n in nodes if n.get("parentId")]) == 5

    with SessionLocal() as db:
        bible = get_story_bible(db, story_id)
        bp = get_story_blueprint(db, story_id)
        assert bible["word_count"] == 2400
        assert bible["post_interview"]["completed_chapters"] == 3
        assert any("写实古装探案" in r for r in bible["world_rules"])
        assert bp is not None
        assert len(bp["acts"]) == 1
        assert bp["characters_state"][0]["name"] == "白露"


def test_post_interview_direct_plan_and_current_draft_preserve_flow(client, monkeypatch):
    resp = client.post("/api/stories", json={"title": "直说大纲测试", "genre": "悬疑", "defer_planning": True})
    story_id = resp.json()["id"]
    _seed_three_chapters(story_id)

    captured = []

    async def fake_complete_chat(messages, cfg, **kwargs):
        captured.append(json.loads(messages[1]["content"]))
        return json.dumps({
            "volume_title": "第一卷",
            "full_story_note": "按作者口述思路顺理第4~5章。",
            "upcoming_chapters": [
                {
                    "chapter_number": 4,
                    "title": "第4章 夜入黑市",
                    "summary": "沈砚依着作者设定和白露先去城南黑市摸底。",
                    "status": "new",
                    "reason": "按作者直接交代的思路落章",
                },
            ],
            "cast_updates": [],
            "new_foreshadowing": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(post_write_interview, "complete_chat", fake_complete_chat)
    analysis = {
        "written_count": 3,
        "latest_chapter_number": 3,
        "mode": "generate",
        "world_tone": "写实古装探案",
        "protagonist_fact": "沈砚",
        "chapter_summaries": [{"chapter_number": 1, "title": "铜漏停了", "summary": "发现腰牌"}],
    }
    first_draft = client.post(
        f"/api/stories/{story_id}/outline/post-interview/draft",
        json={
            "analysis": analysis,
            "qa_history": [],
            "direct_plan": "第4章他俩先去黑市找线索，第5章查明少卿府密账。",
        },
    )
    assert first_draft.status_code == 200
    assert captured[-1]["author_direct_plan"] == "第4章他俩先去黑市找线索，第5章查明少卿府密账。"

    revised = client.post(
        f"/api/stories/{story_id}/outline/post-interview/draft",
        json={
            "analysis": analysis,
            "qa_history": [],
            "revision_note": "第4章节奏太慢，把冲突再提前",
            "current_draft": first_draft.json(),
        },
    )
    assert revised.status_code == 200
    assert captured[-1]["author_extra_note"] == "第4章节奏太慢，把冲突再提前"
    assert captured[-1]["current_draft"]["upcoming_chapters"][0]["title"] == "第4章 夜入黑市"


def test_post_interview_revise_mode_detects_outline_and_keeps_trailing_chapters(client, monkeypatch):
    resp = client.post("/api/stories", json={"title": "长安夜修订", "genre": "悬疑", "defer_planning": True})
    story_id = resp.json()["id"]
    _seed_three_chapters(story_id)

    save_resp = client.put(
        f"/api/stories/{story_id}/outline",
        json={
            "nodes": [
                {"id": "v1", "text": "第一卷", "order": 0, "parentId": None},
                {"id": "c1", "text": "第1章 旧案初现：值夜司发现旧腰牌", "order": 1, "parentId": "v1"},
                {"id": "c2", "text": "第2章 独闯衙门：沈砚独自潜入档房", "order": 2, "parentId": "v1"},
                {"id": "c3", "text": "第3章 雨夜寻人：寻得线索", "order": 3, "parentId": "v1"},
                {"id": "c4", "text": "第4章 旧纲第4章：原本去西市", "order": 4, "parentId": "v1"},
                {"id": "c5", "text": "第5章 旧纲第5章：原本见师兄", "order": 5, "parentId": "v1"},
                {"id": "c6", "text": "第6章 少卿府暗夜截杀：卷尾埋大网", "order": 6, "parentId": "v1"},
            ]
        },
    )
    assert save_resp.status_code == 200

    st = client.get(f"/api/stories/{story_id}/outline/post-interview/status").json()
    assert st["has_outline"] is True
    assert st["mode"] == "revise"

    async def fake_complete_chat(messages, cfg, **kwargs):
        sys_prompt = messages[0]["content"]
        if "五维故事支撑体检" in sys_prompt:
            return json.dumps({
                "world_tone": "写实古装探案，无超自然能力",
                "protagonist_fact": "沈砚，值夜司小吏",
                "cast_facts": ["老瞎子（茶寮线人）", "白露（女大夫）"],
                "hooks_and_clues": ["双鱼铜匙", "药铺外三声竹梆"],
                "chapter_summaries": [
                    {"chapter_number": 1, "title": "铜漏停了", "summary": "发现旧部腰牌"},
                    {"chapter_number": 2, "title": "死档活名", "summary": "茶寮向老瞎子打听线索"},
                    {"chapter_number": 3, "title": "双鱼铜匙", "summary": "药铺得铜匙"},
                ],
                "drift_notes": ["第2章原纲写独自潜入档房，实际正文改为去茶寮找老瞎子问出白露下落"],
                "opening_note": "对照原纲发现你第2章新加了老瞎子和白露线，我们来校准第4章起走势。",
                "first_question": {
                    "field": "immediate_hook",
                    "focus_label": "紧邻第3章结尾钩子",
                    "ask": "竹梆响起后，第4章是否沿用城南义庄线取代原本的西市线？",
                    "options": [
                        {"text": "沿用正义庄新线，第4章直接赶赴义庄会合白露", "hint": "收益：第4章立刻交锋 · 代价：重写原第4~5章"},
                        {"text": "半路折返西市找师兄，只让铜匙做随身暗扣", "hint": "收益：沿用原第5章高潮 · 代价：白露暂时退场"},
                    ],
                },
            }, ensure_ascii=False)
        return json.dumps({
            "volume_title": "第一卷",
            "full_story_note": "按正文新写法围绕老瞎子情报网与义庄推进。",
            "upcoming_chapters": [
                {
                    "chapter_number": 4,
                    "title": "第4章 义庄密谈",
                    "summary": "改由义庄线开局，沈砚与白露正面交手后互换线索。",
                    "status": "revised",
                    "reason": "原：去西市 → 改：顺前3章直入义庄",
                }
            ],
            "cast_updates": [],
            "new_foreshadowing": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(post_write_interview, "complete_chat", fake_complete_chat)
    prep = client.post(f"/api/stories/{story_id}/outline/post-interview/prepare").json()
    assert prep["analysis"]["mode"] == "revise"
    assert len(prep["analysis"]["drift_notes"]) == 1

    draft = client.post(
        f"/api/stories/{story_id}/outline/post-interview/draft",
        json={"analysis": prep["analysis"], "qa_history": [{"answer": "沿用义庄新线"}]},
    ).json()
    assert [c["chapter_number"] for c in draft["chapters"]] == [1, 2, 3, 4, 5, 6]
    assert draft["chapters"][3]["status"] == "revised"
    assert draft["chapters"][4]["status"] == "kept"
    assert draft["chapters"][5]["status"] == "kept"
