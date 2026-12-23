"""回归测试：Batch A/B/C 修复的中文数字、思考档位钳制、去味扫描与蓝图守卫。"""

from __future__ import annotations

from types import SimpleNamespace

from app.services import blueprint_state_guard as bsg
from app.services.continuity import check_continuity
from app.services.prose_hygiene_lint import scan_prose_slop
from app.services.text_model import (
    _apply_thinking_policy,
    reasoning_extra_for_effort,
    resolve_reasoning_effort,
)
from shared.chinese_numbers import parse_integer


def test_parse_integer_handles_colloquial_chinese_numbers():
    assert parse_integer("三千二") == 3200
    assert parse_integer("一万二") == 12000
    assert parse_integer("两千五") == 2500
    assert parse_integer("三百五") == 350
    assert parse_integer("三千零二") == 3002
    assert parse_integer("三千零二十") == 3020
    assert parse_integer("一万二千三") == 12300


def test_continuity_avoids_father_false_positives_and_catches_decimals():
    anchor = "主角林夜是单亲父亲。作为单亲父亲，林建国不是林晚的父亲。手术费只要50.5万。"
    body = "他哄小宇说：“你主叔叔明天回来。”你作叔叔也在。手术费只要8万。"
    issues = check_continuity(body, [], ["林夜", "林建国", "林晚", "小宇"], {}, anchor_text=anchor)
    titles = {i["title"] for i in issues}
    assert "核对称谓「你主叔叔」" not in titles
    assert "核对称谓「你作叔叔」" not in titles
    assert "核对称谓「你林叔叔」" not in titles
    assert "核对「手术费」金额" in titles

    # 金额位数取最近的一个万级金额，不误拿前文更远的五十万
    body2 = "差额五十万，实际缺口只有四万八，也就五位数。"
    issues2 = check_continuity(body2, [], [], {}, anchor_text="")
    assert not any(i["title"] == "核对金额位数" for i in issues2)


def test_reasoning_effort_caps_downward_and_avoids_conflicting_disabled():
    cfg_capped = SimpleNamespace(
        base_url="https://api.example.com/v1",
        model="m",
        display_name="m",
        capabilities={
            "disable_thinking": True,
            "thinks_by_default": True,
            "thinking_enabled_ok": True,
            "reasoning_effort_supported": True,
            "reasoning_efforts": ["low", "medium"],
        },
    )
    assert resolve_reasoning_effort(cfg_capped, "high") == "medium"
    assert reasoning_extra_for_effort(cfg_capped, "high") == {"reasoning_effort": "medium"}

    payload = {"reasoning_effort": "medium", "max_tokens": 800}
    _apply_thinking_policy(payload, cfg_capped, disable_reasoning=True, max_tokens=800)
    assert "thinking" not in payload
    assert payload["max_tokens"] == 1500


def test_simile_scanner_catches_rutong_ban_and_fourth_match():
    text = (
        "地裂如同龟壳。"
        "他冷得像块冰。"
        "雾气血丝般蔓延。"
        "她的眼神犹如刀锋。"
    )
    res = scan_prose_slop(text)
    assert res["simile_count"] >= 4
    assert any(f["category"] == "simile_density" for f in res["findings"])


def test_check_upcoming_blueprints_flags_deceased_and_destroyed_with_hash():
    upcoming = [
        {"number": 4, "name": "重逢", "summary": "王五拿着愿纸来找主角商议。"},
        {"number": 5, "name": "祭奠", "summary": "众人前往王五的墓前献花。"},
    ]
    suggestions = bsg.check_upcoming_blueprints(
        3,
        "王五当场身亡。那张愿纸彻底烧成灰。",
        upcoming,
        ["王五"],
    )
    kinds = {(s["chapter_number"], s["kind"], s["entity"]) for s in suggestions}
    assert (4, "deceased_character_planned", "王五") in kinds
    assert (4, "destroyed_item_planned", "愿纸") in kinds
    assert not any(s["chapter_number"] == 5 for s in suggestions)
    assert all(s["blueprint_hash"] for s in suggestions)
