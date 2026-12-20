"""文风与引导系统全量改造回归测试。

覆盖：
1. style_examples.json v2：8 个声线家族均指向有效正文样例（无自序/无地铁误植）及场景匹配。
2. writing_packs：6 个精选核心声线标记 + 同题试读 sample_excerpt 透传，且 24 包兼容不变。
3. prompt_presets：官方预设从 writing_packs 同步最新规则，古言包不再自相矛盾推模板身体反应。
4. chapter_quality_controller：objective_slop_items 与 judge_style_polish 防退化闸门。
5. writing/_context：_pack_constraint_block 正确注入 tuning_rules。
6. story_bootstrap：create_story_from_outline 持久化 custom_style_constraint。
7. routers：POST /api/stories/{id}/style-tune 与 POST /api/ai/stories/{id}/chapters/{n}/beats-preview。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app as fastapi_app


def test_style_examples_no_preface_or_subway_mismatch():
    from app.services.style_examples import render_example_block

    cfg_path = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "data"
        / "writing_packs"
        / "style_examples.json"
    )
    payload = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert payload["version"] == 2
    examples = payload["examples"]
    assert len(examples) == 8

    for family_id, entries in examples.items():
        assert entries, f"{family_id} 缺少样章条目"
        for item in entries:
            ex_path = Path(item["path"])
            if not ex_path.is_absolute():
                ex_path = Path(__file__).resolve().parents[3] / item["path"]
            text = ex_path.read_text(encoding="utf-8").strip()
            assert len(text) >= 60, f"{family_id} 样章过短: {ex_path}"
            if family_id == "literary-restraint":
                assert "自序" not in text
                assert not text.startswith("===")
            if family_id in ("classical-elegance", "hardcore-procedural"):
                assert "安检" not in text
                assert "第十一站" not in text

    block = render_example_block("classical-elegance", scene_hint="权谋 对话 试探", limit=500)
    assert "【原文范例·" in block
    assert "含蓄交锋" in block


def test_writing_packs_featured_and_sample_excerpt():
    from app.services.writing_packs import FEATURED_STYLE_PACK_IDS, get_pack, list_packs

    packs = list_packs("styles")["styles"]
    assert len(packs) == 24
    featured = [p for p in packs if p.get("featured")]
    assert [p["id"] for p in featured] == list(FEATURED_STYLE_PACK_IDS)
    for pack in featured:
        assert pack.get("voice_family_name")
        assert pack.get("sample_excerpt")

    tomato = get_pack("styles", "tomato-fast")
    assert tomato is not None
    assert tomato.get("featured") is True
    assert "雨" in str(tomato.get("sample_excerpt") or "")


def test_prompt_presets_synced_with_writing_packs():
    from app.services.prompt_presets import _sync_preset_with_pack
    from app.services.writing_packs import get_pack

    guyan_pack = get_pack("styles", "guyan-elegant")
    assert guyan_pack is not None
    joined_rules = "\n".join(guyan_pack.get("instructions") or [])
    assert "眼神一凝" not in joined_rules
    assert "心头微微一颤" not in joined_rules

    synced = _sync_preset_with_pack({"name": "女频古言·典雅细腻", "is_official": True})
    assert guyan_pack["instructions"][0] in synced["content"]
    assert synced["description"] == guyan_pack["desc"]


def test_objective_slop_and_judge_style_polish():
    from app.services.chapter_quality_controller import (
        evaluate_chapter_quality,
        judge_style_polish,
        objective_slop_items,
    )

    clean = (
        "周起拧紧保温杯盖，把值班记录压到柜台最底下的牛皮本里，顺手拉灭了桌上的台灯。\n\n"
        "铁门外又响了三声，间隔很匀，三下连成一串，绝不是风把门栓吹得磕碰。\n\n"
        "「老张？」他贴到门缝边压低嗓子喊了一句，脚底往后退了半寸，右手已经摸到墙角的铁棍。"
    )
    sloppy = (
        clean
        + "\n\n这一刻，他心中一凛，瞳孔微缩，深吸一口气，眼里闪过一丝寒光。"
        + "\n\n说到底，命运的齿轮在这一刻悄悄转动，这意味着更大的风暴即将来临。"
    )
    snap_slop = evaluate_chapter_quality(sloppy, contract=None, hero="周起")
    snap_clean = evaluate_chapter_quality(clean, contract=None, hero="周起")

    slop_items = objective_slop_items(snap_slop)
    assert any(item.code in ("template_phrase", "flavor_per_500", "thesis_tail") for item in slop_items)

    # 过度删除致保段率过高变形时，如果连保段/客观净降未同时成立则返回 rejected
    decision_too_short = judge_style_polish(snap_slop, snap_clean, target_words=None)
    assert decision_too_short.accepted is False

    kept_enough = (
        "周起拧紧保温杯盖，把值班记录压到柜台最底下的牛皮本里，顺手拉灭了桌上的台灯。\n\n"
        "铁门外又响了三声，间隔很匀，三下连成一串，绝不是风把门栓吹得磕碰。\n\n"
        "「老张？」他贴到门缝边压低嗓子喊了一句，脚底往后退了半寸，右手已经摸到墙角的铁棍。\n\n"
        "走廊里没人答应，只有水渍顺着水泥台阶往下渗。\n\n"
        "雨顺着铁门底下的缝隙往里渗，积在水泥地上亮出一条细线。"
    )
    sloppy_long = (
        "周起拧紧保温杯盖，把值班记录压到柜台最底下的牛皮本里，顺手拉灭了桌上的台灯。\n\n"
        "铁门外又响了三声，间隔很匀，三下连成一串，绝不是风把门栓吹得磕碰。\n\n"
        "「老张？」他贴到门缝边压低嗓子喊了一句，脚底往后退了半寸，右手已经摸到墙角的铁棍。\n\n"
        "走廊里没人答应，他心中一凛，瞳孔微缩，深吸一口气，眼里闪过一丝寒光。\n\n"
        "雨顺着铁门底下的缝隙往里渗，积在水泥地上亮出一条细线。"
    )
    snap_before = evaluate_chapter_quality(sloppy_long, contract=None, hero="周起")
    snap_after = evaluate_chapter_quality(kept_enough, contract=None, hero="周起")
    decision_ok = judge_style_polish(snap_before, snap_after, target_words=None)
    assert decision_ok.accepted is True


def test_context_includes_tuning_rules():
    from app.services.conversation_tools.writing._context import _pack_constraint_block

    block = _pack_constraint_block({
        "style_pack_id": "tomato-fast",
        "tone": "番茄快节奏",
        "rules": ["开篇见冲突"],
        "tuning_rules": ["口语与人味加重：允许生活化吐槽与半句话"],
    })
    assert "【作者手感微调" in block
    assert "口语与人味加重" in block


@pytest.mark.asyncio
async def test_story_bootstrap_persists_custom_style_constraint():
    import app.models  # noqa: F401
    from shared.models.user import User, UserRole, UserStatus
    from app.services.story_bootstrap import create_story_from_outline

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == 1).first()
        if user is None:
            user = User(
                id=1,
                username="admin",
                password_hash="x",
                role=UserRole.admin,
                status=UserStatus.active,
            )
            db.add(user)
            db.commit()
            db.refresh(user)

        story, _ = await create_story_from_outline(
            db,
            user,
            title="样章配方测试书",
            premise="雨夜追查旧表账目",
            genre="悬疑",
            audience_raw="all",
            length_raw="短篇",
            perspective="third",
            outline_vols=[{"volume": "第一卷", "chapters": [{"name": "第1章", "summary": "夜访维修铺"}]}],
            custom_style_constraint={
                "tone": "冷峻短句",
                "pacing": "两句一推进，不拖环境描",
                "taboos": ["禁止心里咯噔", "少用泛比喻"],
            },
        )
        saved = json.loads(story.style_constraint or "{}")
        assert saved.get("tone") == "冷峻短句"
        assert "冷峻短句" in str((saved.get("style_profile") or {}).get("recipe") or "")
        assert "回避：禁止心里咯噔" in (saved.get("rules") or [])
    finally:
        db.close()


def _setup_client_story() -> tuple[TestClient, int]:
    import app.models  # noqa: F401
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == 1).first()
        if user is None:
            user = User(
                id=1,
                username="admin",
                password_hash="x",
                role=UserRole.admin,
                status=UserStatus.active,
            )
            db.add(user)
            db.commit()
        story = Story(
            title="手感与戏眼测试书",
            user_id=1,
            style_constraint=json.dumps({"style_pack_id": "tomato-fast", "tone": "番茄快节奏"}, ensure_ascii=False),
        )
        db.add(story)
        db.commit()
        db.refresh(story)
        story_id = story.id
    finally:
        db.close()
    return TestClient(fastapi_app), story_id


def test_style_tune_endpoint_persists_rules_and_confirms():
    client, story_id = _setup_client_story()
    with client:
        r1 = client.post(
            f"/api/stories/{story_id}/style-tune",
            json={"preset_key": "more_colloquial"},
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["ok"] is True
        assert d1["constraint"]["vibe_confirmed"] is True
        assert len(d1["constraint"]["tuning_rules"]) == 1

        # 重复提交同项不重复堆叠
        r2 = client.post(
            f"/api/stories/{story_id}/style-tune",
            json={"preset_key": "more_colloquial"},
        )
        assert r2.status_code == 200
        assert len(r2.json()["constraint"]["tuning_rules"]) == 1

        # confirm_good 不增加规则，保持确认状态
        r3 = client.post(
            f"/api/stories/{story_id}/style-tune",
            json={"preset_key": "confirm_good"},
        )
        assert r3.status_code == 200
        assert r3.json()["added_rule"] == ""
        assert r3.json()["constraint"]["vibe_confirmed"] is True


def test_beats_preview_endpoint_returns_three_lines(monkeypatch):
    from app import deps
    from app.services.conversation_tools.writing import _beats, _context

    client, story_id = _setup_client_story()

    fake_cfg = SimpleNamespace(provider="openai", model="fake-model", api_key="k", base_url="http://x")
    monkeypatch.setattr(deps, "get_text_config_for_task", lambda *a, **kw: fake_cfg)
    monkeypatch.setattr(deps, "build_task_config_map", lambda *a, **kw: {})

    async def fake_load_ctx(_ctx, ch_num: int):
        return {"title": "雨夜盘店", "summary": f"第{ch_num}章夜访旧修表铺"}

    async def fake_beats(_ctx, _cfg, *, chapter_number: int, info: dict, guidance: str = ""):
        return "\n".join([
            "人物·陈默：只在柜台后接招，不知来人真实身份",
            "人物·来客：手里拎着旧表，故意压价试探",
            "对话场景·来客把密码箱砸上柜台，反手掏出去年修坏的旧表",
            "价值转折：从谈盘店价钱转成追查十年前的失踪案",
            "章末钩子：表壳内侧刻着陈默父亲的警号",
        ])

    monkeypatch.setattr(_context, "_load_chapter_context", fake_load_ctx)
    monkeypatch.setattr(_beats, "_get_or_generate_beats", fake_beats)

    with client:
        resp = client.post(
            f"/api/ai/stories/{story_id}/chapters/1/beats-preview",
            json={"guidance": "开篇冲突快一点"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["chapter_number"] == 1
        assert data["chapter_title"] == "雨夜盘店"
        assert "陈默" in data["cast_boundary"]
        assert "价值转折" in data["conflict_turn"]
        assert "警号" in data["ending_hook"]


def test_strip_agent_receipt_guards():
    from app.routers.ai_conversations import _strip_agent_receipt_guards

    raw = (
        "已写完第1章《第七天还亮着》（2080 字）。记忆同步已排入后台，稍后可在右侧「作品记忆」查看。"
        "\n\n[内部回执指令] 这是落库回执，不含最终正文；不要根据章纲或节拍卡推测已写情节。"
    )
    cleaned = _strip_agent_receipt_guards(raw)
    assert cleaned == "已写完第1章《第七天还亮着》（2080 字）。记忆同步已排入后台，稍后可在右侧「作品记忆」查看。"
    assert "落库回执" not in cleaned
    assert "不要根据章纲" not in cleaned

