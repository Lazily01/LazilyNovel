"""回归测试：声音家族范例回退注入、文学/古言豁免、样章校准基线与漂移评分。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from app.services import chapter_v2_pipeline as pipe
from app.services import scene_draft
from app.services.prose_hygiene_lint import scan_prose_slop
from app.services.style_constraint_schema import normalize_constraint
from app.services.style_fingerprint import (
    calibration_anchor_text,
    compute_style_calibration,
    score_voice_and_drift,
)
from app.services.style_service import extract_style_constraint
from app.services.writing_packs import preserves_figurative_voice, switch_style_pack


def test_preserves_figurative_voice_classification():
    assert preserves_figurative_voice({"style_pack_id": "literary-restraint"}) is True
    assert preserves_figurative_voice({"style_pack_id": "guyan-elegant"}) is True
    assert preserves_figurative_voice({"style_pack_id": "xianxia-classical"}) is True
    assert preserves_figurative_voice({"style_pack_id": "fantasy-romance"}) is True
    assert preserves_figurative_voice({"style_pack_id": "tomato-fast"}) is False
    assert preserves_figurative_voice({"style_pack_id": "suspense-mystery"}) is False
    assert preserves_figurative_voice(
        {"style_pack_id": "tomato-fast", "calibration": {"preserves_figurative": True}}
    ) is True


def test_scene_draft_exempts_literary_and_classical_voices():
    base_ctx = {
        "chapter_number": 1,
        "title": "夜雨",
        "genre": "古言",
        "perspective": "third",
        "summary": "雨夜对账",
        "style_note": "古雅克制",
    }
    plain_mat = scene_draft.assemble({**base_ctx, "preserves_figurative": False}, [], "")
    plain_sys, plain_user = plain_mat.draft_request("1. 开场", 2000, "")
    assert "整章比喻尽量不超过 2 处" in plain_sys
    assert "仍须少造比喻" in plain_user

    lit_mat = scene_draft.assemble({**base_ctx, "preserves_figurative": True}, [], "")
    lit_sys, lit_user = lit_mat.draft_request("1. 开场", 2000, "")
    assert "整章比喻尽量不超过 2 处" not in lit_sys
    assert "保留本书选定的文学/古典声线" in lit_sys
    assert "保留所选文学/古典声线意象" in lit_user


def test_auto_trim_skips_figurative_voice(monkeypatch):
    calls = []

    async def fake_complete(*args, **kwargs):
        calls.append(1)
        return "{}"

    monkeypatch.setattr(pipe, "complete_chat", fake_complete)
    heavy = "\n\n".join(["地裂像龟壳，雨像针，风像刀，心像冰。" for _ in range(4)])
    out, removed = asyncio.run(pipe.auto_trim_excess_similes({"preserves_figurative": True}, heavy, SimpleNamespace(model="m")))
    assert out == heavy and removed == 0 and calls == []


def test_build_style_expression_note_injects_family_examples_and_normalizes_quotes():
    class _FakeDB:
        def get(self, *args):
            return None

    # 1. 无自定义样章 + 都市番茄包 -> 自动注入 style_examples 范例（直角引号转为中文双引号）
    story_urban = SimpleNamespace(
        id=1,
        genre="都市",
        style_template_id=None,
        style_constraint=json.dumps({
            "tone": "番茄快节奏",
            "style_pack_id": "tomato-fast",
            "rules": ["开篇即冲突"],
        }, ensure_ascii=False),
    )
    note_urban = pipe._build_style_expression_note(_FakeDB(), story_urban, scene_hint="冲突 对话", genre="都市")
    assert "声线参考" in note_urban
    assert "「" not in note_urban and "」" not in note_urban

    # 2. 无自定义样章 + 题材不匹配范例库 genres（如奇幻选 tomato-fast）-> 回退声音家族 sample_excerpt
    story_odd = SimpleNamespace(
        id=2,
        genre="奇幻",
        style_template_id=None,
        style_constraint=json.dumps({
            "tone": "番茄快节奏",
            "style_pack_id": "tomato-fast",
            "rules": ["开篇即冲突"],
        }, ensure_ascii=False),
    )
    note_odd = pipe._build_style_expression_note(_FakeDB(), story_odd, scene_hint="山神", genre="奇幻")
    assert "声线参考" in note_odd
    assert "陈默" in note_odd
    assert "「" not in note_odd

    # 3. 有作者样章 -> 优先作者样章，不混入声音家族范例
    story_custom = SimpleNamespace(
        id=3,
        genre="都市",
        style_template_id=None,
        style_constraint=json.dumps({
            "tone": "自定义冷冽",
            "style_pack_id": "tomato-fast",
            "sample_excerpt": "「门开了。」林周没有抬头，只把钥匙推到桌角。",
            "calibration": {
                "char_count": 120,
                "para_len_avg": 28.0,
                "avg_sentence_len": 11.5,
                "dialogue_ratio": 0.35,
                "simile_per_1000": 0.0,
                "avoid_terms": ["空气凝固", "眼神一冷"],
            },
        }, ensure_ascii=False),
    )
    note_custom = pipe._build_style_expression_note(_FakeDB(), story_custom, scene_hint="冲突", genre="都市")
    assert "林周没有抬头" in note_custom
    assert "实测基线参考" in note_custom
    assert "空气凝固" in note_custom
    assert "陈默" not in note_custom


def test_style_calibration_avoid_terms_and_drift_scoring():
    sample = (
        "“这账不对。”他把单子按在桌上，手指点着末尾那一行。\n\n"
        "对方笑了：“哪儿不对？”\n\n"
        "“日期。”他说，“你盖章那天，会计根本没上班。”\n\n"
        "店里静了一会儿，只有门口电扇吱呀转着。他眼底闪过一丝疑虑，没再往下追问。\n\n"
    ) * 3
    cal = compute_style_calibration(sample)
    assert cal["char_count"] >= 200
    assert cal["dialogue_ratio"] > 0.2
    assert "眼底" not in cal["avoid_terms"]  # 样章中出现过的词不进零频避用名单
    assert "空气凝固" in cal["avoid_terms"]
    assert "实测基线参考" in calibration_anchor_text(cal)

    # 干净正文得分高；塞入避用套话 + 负向平行连发 + 高密度比喻 -> 得分下降且标出 avoid_term
    dirty = (
        "空气凝固了。他眼神一冷，指节发白。\n\n"
        "这不是误会，是挑衅。这不是试探，是威胁。\n\n"
        "风像刀子一样刮过来，天像破布，雨像铁钉，心像枯井。\n\n"
    ) * 4
    lint = scan_prose_slop(dirty, avoid_terms=cal["avoid_terms"])
    assert any(f["category"] == "avoid_term" for f in lint["findings"])

    rep_clean = score_voice_and_drift(sample, baseline=cal, avoid_terms=cal["avoid_terms"])
    rep_dirty = score_voice_and_drift(dirty, baseline=cal, avoid_terms=cal["avoid_terms"])
    assert rep_clean["ai_voice_score"] > rep_dirty["ai_voice_score"]
    assert rep_dirty["drift"]["source"] == "sample_baseline"
    assert len(rep_dirty["avoid_term_hits"]) >= 2

    # 声音家族区间模式
    rep_fam = score_voice_and_drift(
        dirty,
        family_vector={"dialogue_ratio": [0.32, 0.5], "avg_sentence_len": [8, 14], "paragraph_len_median": [16, 28], "simile_per_1000": [0, 1.0]},
    )
    assert rep_fam["drift"]["source"] == "voice_family"
    assert rep_fam["drift"]["deltas"]["simile_per_1000"]["status"] == "high"

    # 文学/古言豁免对等量比喻扣分更轻
    lit_body = "月光像霜，檐水像银线，钟声像旧事，风像凉茶。" * 8
    plain_score = score_voice_and_drift(lit_body, preserves_figurative=False)["ai_voice_score"]
    lit_score = score_voice_and_drift(lit_body, preserves_figurative=True)["ai_voice_score"]
    assert lit_score >= plain_score


def test_extract_style_attaches_calibration_and_switch_clears_it(monkeypatch):
    from app.services import style_service

    async def fake_chat(**kwargs):
        return json.dumps({"tone": "冷峻克制", "taboos": ["少用感叹号"]}, ensure_ascii=False)

    monkeypatch.setattr(style_service, "complete_chat", fake_chat)
    res = asyncio.run(extract_style_constraint("“开门。”他拍了下铁门，手里握着扳手。\n\n门里没声。", SimpleNamespace(model="m")))
    assert isinstance(res.get("calibration"), dict)
    assert res["calibration"]["char_count"] > 10

    # schema 校验保留 dict、丢弃非法非 dict
    assert "calibration" in normalize_constraint({"calibration": {"char_count": 100}})
    assert "calibration" not in normalize_constraint({"calibration": "bad"})

    # 切换内置声线包时清除旧样章的 calibration
    old = json.dumps({"tone": "自定义", "sample_excerpt": "旧样章", "calibration": {"char_count": 300}}, ensure_ascii=False)
    switched = json.loads(switch_style_pack(old, "tomato-fast") or "{}")
    assert switched["style_pack_id"] == "tomato-fast"
    assert "calibration" not in switched
    assert switched["sample_excerpt_archive"] == "旧样章"
