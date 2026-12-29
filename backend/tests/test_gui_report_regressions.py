"""GUI 报告回归，隔离数据库和模型。"""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.exceptions import BadRequest, UpstreamError
from app.services import chapter_v2_pipeline as v2, script_quality, staged_outline, text_model


@pytest.mark.asyncio
async def test_adjustment_does_not_cross_chapter_boundaries(monkeypatch):
    original = {"title": "替身棺", "bible": {"protagonist": {"name": "张三"}},
                "outline": [{"chapters": [{"summary": "灵堂"} for _ in range(8)]}]}
    other = {"scope": "chapter", "chapter": 3, "field": "summary", "before": "灵堂", "after": "便利店"}
    patches = [other, {**other, "chapter": 8}, {"scope": "book", "field": "title", "before": "替身棺", "after": "谜案"}]
    monkeypatch.setattr(staged_outline, "_call_stage_json", AsyncMock(return_value={"patches": patches}))
    expected = deepcopy(original)
    expected["outline"][0]["chapters"][7]["summary"] = "便利店"
    assert await staged_outline.adjust_existing_plan(original, "第八章改为便利店", None) == expected
    assert original["outline"][0]["chapters"][7]["summary"] == "灵堂"
    with pytest.raises(UpstreamError):
        await staged_outline.adjust_existing_plan(original, "只改第 2 章", None)


@pytest.mark.parametrize("numbers,ok", [([1, 2, 3], True), ([3, 4, 5], False), ([1, 3], False), ([1, 1], False), ([], False)])
def test_actual_scene_order(numbers, ok):
    text = "\n".join(f"场 {n} · 夜\n△ 开门\n甲：谁？" for n in numbers)
    gate = next(g for g in script_quality.validate_episode_text(text)["gates"] if g["name"].startswith("场次"))
    assert gate["ok"] == ok


@pytest.mark.asyncio
async def test_selection_length_and_boundaries(monkeypatch):
    calls = []

    async def fake(messages, cfg, **kw):
        calls.append(kw)
        assert "选区" in messages[0]["content"]
        assert kw["disable_reasoning"] is True
        yield "跑题扩写" * 100

    monkeypatch.setattr(text_model, "stream_with_system", fake)
    src = "柜台上摆着一枚铜钱。" * 4
    size = len(src)
    # 超上限先做精简重试，仍超限则程序截断交付 ≤3x，不抛错误杀
    out = "".join([part async for part in text_model.stream_ai_assist(
        "longer", src, "前后文", SimpleNamespace(max_output_tokens=None))])
    assert 0 < len(out) <= round(size * 3.0)

    async def empty_stream(*_a, **_kw):
        if False:
            yield "x"

    monkeypatch.setattr(text_model, "stream_with_system", empty_stream)
    with pytest.raises(BadRequest):
        _ = [part async for part in text_model.stream_ai_assist(
            "longer", src, "前后文", SimpleNamespace(max_output_tokens=None))]


@pytest.mark.asyncio
async def test_branches_with_loose_model_format(monkeypatch):
    from tests.test_chapter_v2_pipeline import _mock_ctx

    raw = '{"branches":[{"summary":"两人对峙","twist":"有人进来"},{"bullets":["急忙逃走"]},{"bullets":[{"content":"放下钥匙"}]}]}'
    monkeypatch.setattr(v2, "_complete_with_bounded_thinking", AsyncMock(return_value=raw))
    result = await v2.generate_story_branches(_mock_ctx(), SimpleNamespace(model="test"))
    assert [b["bullets"][0]["text"] for b in result["branches"]] == ["两人对峙", "急忙逃走", "放下钥匙"]


@pytest.mark.asyncio
async def test_script_adjustment_survives_retry_and_keeps_author_params(monkeypatch):
    import json
    from app.routers import script_writing as api

    calls, saved, events = [], [], []

    async def fake(**kwargs):
        calls.append(kwargs["messages"][0]["content"])
        yield "not json" if len(calls) == 1 else json.dumps({"source": "旧屋", "characters": [{"name": "李翠花"}]})

    monkeypatch.setattr(api, "stream_with_system", fake)
    monkeypatch.setattr(api, "_write_script_progress", lambda *_: None)
    monkeypatch.setattr(api, "_save_script_outline", lambda _, data: saved.append(data))
    monkeypatch.setattr(api.script_quality, "normalize_outline", lambda d: d)
    monkeypatch.setattr(api.script_quality, "validate_outline", lambda _: {"passed": True, "gates": [{"ok": True}]})
    await api._run_outline_generation(
        None, story_id=1, prompt="钥匙", genre="都市", episodes=3, minutes=2,
        title_hint="旧屋", previous={"params": {"platform": "抖音", "viewpoint": "第一人称"},
                                    "characters": [{"name": "王桂芬"}]},
        adjust="婆婆改名李翠花", emit=lambda name, data: events.append((name, data)),
    )
    assert len(calls) == 2
    assert all("婆婆改名李翠花" in message and "王桂芬" in message for message in calls)
    assert saved[0]["params"]["platform"] == "抖音"
    assert saved[0]["params"]["prompt"] == "钥匙"
    assert events[-2][0] == "gates"


def test_unregistered_speaker_cannot_pass():
    # 真正陌生的具名角色（林陌）仍会被门标记；但群演称谓/身份代称/括号别名不报
    report = script_quality.validate_episode_text("场 1 · 仓库\n林陌：谁？\n△ 关门", speakers={"沈青"})
    assert any(not g["ok"] and "林陌" in g["detail"] for g in report["gates"])
    ok_report = script_quality.validate_episode_text(
        "场 1 · 婚宴大厅\n婆婆：签字！\n王桂芬：别后悔。\n沈清霜：我签。\n宾客甲：天哪！\n新郎：新娘呢？",
        speakers={"婆婆（王桂芬）", "我（沈清霜）"},
    )
    speaker_gate = next(g for g in ok_report["gates"] if g["name"] == "台词角色已登记")
    assert speaker_gate["ok"] is True


@pytest.mark.asyncio
async def test_outline_generation_disables_reasoning_and_preserves_adjust_on_retry(monkeypatch):
    import json
    from app.routers import script_writing as api

    kwargs_seen, prompts = [], []

    async def fake(**kw):
        kwargs_seen.append(kw)
        prompts.append(kw["messages"][0]["content"])
        if len(prompts) == 1:
            raise RuntimeError("upstream drop")
        yield json.dumps({"source": "雨夜", "characters": [{"id": "C1", "name": "沈清霜"}]})

    monkeypatch.setattr(api, "stream_with_system", fake)
    monkeypatch.setattr(api, "_write_script_progress", lambda *_: None)
    saved, events = [], []
    monkeypatch.setattr(api, "_save_script_outline", lambda _, data: saved.append(data))
    monkeypatch.setattr(api.script_quality, "normalize_outline", lambda d: d)
    monkeypatch.setattr(api.script_quality, "validate_outline", lambda _: {"passed": True, "gates": [{"ok": True}]})
    await api._run_outline_generation(
        object(), story_id=1, prompt="退婚", genre="都市", episodes=30, minutes=3,
        title_hint="雨夜", previous={"params": {"episodes": 30}, "characters": [{"name": "旧名"}]},
        adjust="把婆婆改成李婶", emit=lambda e, d: events.append((e, d)),
    )
    assert len(kwargs_seen) == 2
    for kw in kwargs_seen:
        assert kw["disable_reasoning"] is True
        assert kw["max_tokens"] == 32768
        assert kw["first_token_timeout"] == 45
    assert all("把婆婆改成李婶" in p and "旧名" in p for p in prompts)
    assert saved and events[-1][0] == "done"


def test_polish_episode_beats_renumbers_and_splits_overlong_lines():
    long_sentence = "我当年在雨里跪了三天三夜等一个说法结果你们全家没有一个人肯开门让我进去把话说清楚"
    text = f"```text\n场 3 · 大厅\n沈清霜：{long_sentence}\n场 7 · 走廊\n我：站住\n△她回头\n```"
    cleaned = script_quality.polish_episode_beats(text)
    report = script_quality.validate_episode_text(cleaned, 3, speakers={"沈清霜", "我"})
    gates = {g["name"]: g for g in report["gates"]}
    assert gates["场次从 1 开始且连续"]["ok"] is True
    assert gates["单句台词 ≤ 35 字"]["ok"] is True
    assert gates["剧本节拍格式可识别"]["ok"] is True
    assert long_sentence in cleaned.replace("\n沈清霜：", "")


def test_health_respects_planned_entrance_and_manual_alias():
    from app.core import database
    from app.services import blueprint_service, health_check
    from shared.models.analyzer import AnalyzerEntityOverride
    from shared.models.chapter import Chapter
    from tests.test_chapter_v2_state import _mk_user_and_story

    sid = _mk_user_and_story()
    with database.SessionLocal() as db:
        blueprint_service.save_story_blueprint(db, sid, {
            "characters_state": [{"name": "林秋"}, {"name": "王队", "intro_chapter": 5}],
        })
        db.add(Chapter(story_id=sid, chapter_number=1, title="楼道", novel_content="<p>小秋抬起头。</p>"))
        db.flush()
        roster = health_check.build_health_report(db, sid)["characters"]
        assert roster[0]["candidate"] == "小秋"
        assert roster[1]["level"] == "blue"
        db.add(AnalyzerEntityOverride(id=901, novel_id=str(sid), override_key="林秋", override_type="alias_merge",
                                      override_json={"canonical": "林秋", "members": ["林秋", "小秋"]}))
        db.flush()
        assert health_check.build_health_report(db, sid)["characters"][0]["last_chapter"] == 1
        db.rollback()
