"""300 字试笔服务回归：两个声线并发生成、不落库、题材默认候选。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services import chapter_writer
from app.services.style_probe import default_probe_packs, probe_style_openings


def _story(style_constraint: dict | None = None, genre: str = "悬疑"):
    plots = json.dumps(
        [
            {"id": "vol1", "text": "第一卷", "order": 0, "parentId": None},
            {"id": "ch1", "text": "失忆的客人：陈默来访，描述自己遗忘了一个重要人物。", "order": 1, "parentId": "vol1"},
        ],
        ensure_ascii=False,
    )
    return SimpleNamespace(
        id=1,
        title="遗忘之名",
        description="记忆修复师的故事",
        plots=plots,
        genre=genre,
        audience="all",
        style_constraint=json.dumps(style_constraint or {}, ensure_ascii=False) if style_constraint is not None else None,
    )


def test_default_probe_packs_uses_current_then_genre_recommendation():
    story = _story({"style_pack_id": "tomato-fast", "platform_pack_id": "tomato"}, genre="悬疑")
    packs = default_probe_packs(story)
    assert packs[:2] == ["tomato-fast", "suspense-mystery"]


def test_default_probe_packs_includes_custom_sample_voice_as_current():
    from app.services.style_probe import CURRENT_VOICE_ID

    story = _story({
        "tone": "我的样章声线",
        "sample_excerpt": "他把杯子放下，指腹在桌沿蹭了一下。",
        "rules": ["保留作者样章口吻"],
    }, genre="悬疑")
    packs = default_probe_packs(story)
    assert packs[0] == CURRENT_VOICE_ID
    assert "suspense-mystery" in packs[:2]

    # 即使同时保留了一个内置包 id，只要有作者样章，当前声线仍应是样章版
    story_with_pack = _story({
        "tone": "我的样章声线",
        "style_pack_id": "tomato-fast",
        "sample_excerpt": "他把杯子放下，指腹在桌沿蹭了一下。",
    }, genre="悬疑")
    assert default_probe_packs(story_with_pack)[0] == CURRENT_VOICE_ID


@pytest.mark.asyncio
async def test_probe_custom_voice_uses_current_constraint_and_style_layer(monkeypatch):
    from app.services.style_probe import CURRENT_VOICE_ID

    calls = []

    async def fake_stream(_cfg, **kwargs):
        calls.append(kwargs)
        return "试笔开头……"

    monkeypatch.setattr(chapter_writer, "stream_chapter_body", fake_stream)
    story = _story({
        "tone": "我的样章声线",
        "sample_excerpt": "他把杯子放下，指腹在桌沿蹭了一下。",
        "rules": ["保留作者样章口吻"],
    }, genre="悬疑")
    results = await probe_style_openings(
        story, object(), style_pack_ids=[CURRENT_VOICE_ID, "suspense-mystery"],
        words=300, style_layer="【叠加模板】必须使用第一人称",
    )
    by_id = {r["style_pack_id"]: r for r in results}
    assert by_id[CURRENT_VOICE_ID]["is_current"] is True
    assert by_id["suspense-mystery"]["is_current"] is False
    current_call = calls[0]
    assert current_call["style_layer"] == "【叠加模板】必须使用第一人称"
    assert "作者样章原文" in current_call["style_profile"]
    assert "保留作者样章口吻" in current_call["style_profile"]


@pytest.mark.asyncio
async def test_probe_current_builtin_pack_uses_story_snapshot(monkeypatch):
    calls = []

    async def fake_stream(_cfg, **kwargs):
        calls.append(kwargs)
        return "当前声线开头……"

    monkeypatch.setattr(chapter_writer, "stream_chapter_body", fake_stream)
    story = _story({
        "tone": "我的旧版番茄",
        "style_pack_id": "tomato-fast",
        "rules": ["旧版快照规则：对话 30%-40%"],
        "params": {"dialogue_ratio": [0.3, 0.4]},
        "tuning_rules": ["口语再重一点"],
    }, genre="都市")
    results = await probe_style_openings(story, object(), style_pack_ids=["tomato-fast", "suspense-mystery"])
    by_id = {r["style_pack_id"]: r for r in results}
    assert by_id["tomato-fast"]["is_current"] is True
    assert by_id["suspense-mystery"]["is_current"] is False
    assert "旧版快照规则" in calls[0]["style_profile"]
    assert "口语再重一点" in calls[0]["style_profile"]


@pytest.mark.asyncio
async def test_probe_guidance_uses_requested_words_and_bad_profile_does_not_crash(monkeypatch):
    calls = []

    async def fake_stream(_cfg, **kwargs):
        calls.append(kwargs)
        return "试笔开头……"

    monkeypatch.setattr(chapter_writer, "stream_chapter_body", fake_stream)
    story = _story({
        "tone": "坏配置声线",
        "style_pack_id": "tomato-fast",
        "rules": ["规则"],
        "style_profile": "bad-not-dict",
    }, genre="都市")
    results = await probe_style_openings(
        story, object(), style_pack_ids=["tomato-fast", "suspense-mystery"], words=600,
    )
    assert len(results) == 2
    assert all(r.get("text") for r in results)
    assert all("600 字" in call["guidance"] and call["target_words"] == 600 for call in calls)


@pytest.mark.asyncio
async def test_probe_uses_blueprint_seed_and_style_baseline_overrides(monkeypatch):
    calls = []

    async def fake_stream(_cfg, **kwargs):
        calls.append(kwargs)
        return "试笔开头……"

    monkeypatch.setattr(chapter_writer, "stream_chapter_body", fake_stream)
    story = _story({"style_pack_id": "suspense-mystery", "tone": "悬疑"}, genre="悬疑")
    await probe_style_openings(
        story, object(), style_pack_ids=["suspense-mystery"],
        chapter_title="蓝图章名", chapter_summary="蓝图里的真实章纲",
        style_baseline="本书文风基准文本",
    )
    assert calls[0]["chapter_title"] == "蓝图章名"
    assert calls[0]["chapter_summary"] == "蓝图里的真实章纲"
    assert calls[0]["style_baseline"] == "本书文风基准文本"


@pytest.mark.asyncio
async def test_probe_generates_parallel_openings_without_writing(monkeypatch):
    calls = []

    async def fake_stream(_cfg, **kwargs):
        calls.append(kwargs)
        return f"试笔开头：{kwargs['style_note']}……"

    monkeypatch.setattr(chapter_writer, "stream_chapter_body", fake_stream)
    story = _story({"style_pack_id": "tomato-fast", "platform_pack_id": "tomato"}, genre="悬疑")
    results = await probe_style_openings(
        story, object(), style_pack_ids=["suspense-mystery", "tomato-fast"], words=300,
    )
    assert len(results) == 2
    assert {r["style_pack_id"] for r in results} == {"suspense-mystery", "tomato-fast"}
    for row in results:
        assert row["text"] and row["chars"] > 0
        assert not row.get("error")
    assert len(calls) == 2
    for kwargs in calls:
        assert kwargs["target_words"] == 300
        assert kwargs["run_quality_gate"] is False
        assert kwargs["is_first_chapter"] is True
        assert "试笔" in kwargs["guidance"]
        assert kwargs["genre"] == "悬疑"


@pytest.mark.asyncio
async def test_probe_single_candidate_failure_does_not_break_other(monkeypatch):
    async def fake_stream(_cfg, **kwargs):
        if kwargs["style_note"] == "番茄快节奏":
            raise RuntimeError("upstream down")
        return "另一路成功"

    monkeypatch.setattr(chapter_writer, "stream_chapter_body", fake_stream)
    story = _story({"style_pack_id": "tomato-fast", "platform_pack_id": "tomato"}, genre="悬疑")
    results = await probe_style_openings(
        story, object(), style_pack_ids=["tomato-fast", "suspense-mystery"], words=300,
    )
    by_id = {r["style_pack_id"]: r for r in results}
    assert by_id["tomato-fast"]["error"]
    assert by_id["suspense-mystery"]["text"] == "另一路成功"


def test_switch_style_pack_rebuilds_and_clears_custom_sample():
    from app.services.writing_packs import get_pack, switch_style_pack

    existing = json.dumps({
        "tone": "番茄快节奏",
        "style_pack_id": "tomato-fast",
        "platform_pack_id": "tomato",
        "rules": ["旧规则"],
        "params": {"dialogue_ratio": [0.22, 0.38]},
        "sample_excerpt": "旧样章原文",
        "style_profile": {
            "extracted": {"tone": "旧样"},
            "recipe": "【文风约束】旧配方",
            "fingerprint": {"char_count": 500},
            "source": "author_sample",
            "note": "保留",
        },
        "tuning_rules": ["保留手感"],
    }, ensure_ascii=False)
    switched = json.loads(switch_style_pack(existing, "suspense-mystery"))
    pack = get_pack("styles", "suspense-mystery")
    assert switched["style_pack_id"] == "suspense-mystery"
    assert switched["rules"] == pack["instructions"]
    assert switched["params"] == pack["params"]
    assert switched["platform_pack_id"] == "tomato"
    assert "sample_excerpt" not in switched
    # 不静默丢失作者样章：原文与提取配方归档保留，便于恢复/查看
    assert switched["sample_excerpt_archive"] == "旧样章原文"
    assert switched["style_profile_archive"]["extracted"] == {"tone": "旧样"}
    assert switched["style_profile_archive"]["recipe"] == "【文风约束】旧配方"
    # recipe/fingerprint 也必须从当前 style_profile 清掉，否则仍会注入旧样章配方/基准
    assert "recipe" not in switched["style_profile"]
    assert "fingerprint" not in switched["style_profile"]
    assert switched["style_profile_archive"]["fingerprint"] == {"char_count": 500}
    assert switched["style_profile"] == {"note": "保留"}
    assert switched["tuning_rules"] == ["保留手感"]
    assert switch_style_pack(existing, "no-such-pack") is None

    # 只有 fingerprint 的旧样章（无 recipe/extracted）同样要归档并清掉
    fingerprint_only = json.dumps({
        "style_pack_id": "tomato-fast",
        "style_profile": {"fingerprint": {"char_count": 300}},
    }, ensure_ascii=False)
    switched_fp = json.loads(switch_style_pack(fingerprint_only, "suspense-mystery"))
    assert "fingerprint" not in (switched_fp.get("style_profile") or {})
    assert switched_fp["style_profile_archive"]["fingerprint"] == {"char_count": 300}
