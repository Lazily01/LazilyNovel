"""共享写作质量 pipeline 回归：规范化/跨章评估/一次修复验收/直连质量门接线。"""
from __future__ import annotations

import pytest

from app.services.chapter_contract import build_chapter_contract
from app.services.chapter_quality import QualityItem
from app.services.chapter_quality_controller import ChapterQualitySnapshot
from app.services.chapter_quality_pipeline import (
    RepairOutcome,
    normalize_body_for_quality,
    previous_texts_from_info,
    repair_chapter_once,
)
from app.services.chapter_writer import ChapterPatchResult


def _contract():
    bp = {
        "characters_state": [{"name": "陈默"}],
        "acts": [{"volumes": [{"chapters": [
            {"number": 1, "story": "陈默撬开铁门进入冷库，发现一具与妹妹同名的遗体"},
        ]}]}],
    }
    bible = {"protagonist": {"name": "陈默"}, "word_count": 2000}
    return build_chapter_contract(
        story_id=1, chapter_number=1, bp=bp, bible=bible, target_words=2000,
    )


def test_previous_texts_from_info_prefers_recent_chapters():
    info = {
        "previous_chapter_texts": ["第一章全文", "第二章全文"],
        "prev_source_excerpt": "上一章摘要",
    }
    assert previous_texts_from_info(info) == ["第一章全文", "第二章全文"]
    assert previous_texts_from_info({"prev_ending": "尾句"}) == ["尾句"]


def test_normalize_body_for_quality_includes_cross_chapter_items():
    previous = "走廊尽头的灯忽明忽暗，他把钥匙攥在手心里。\n\n窗外的雨点砸在铁皮棚上。"
    draft = "走廊尽头的灯忽明忽暗，他把钥匙攥在手心里。\n\n他推门进去，屋里没人。"
    normalized = normalize_body_for_quality(
        draft,
        contract=None,
        include_canon_fix=False,
        previous_texts=[previous],
    )
    assert normalized.cross_repeats
    assert "cross_chapter_repeat" in {item.code for item in normalized.snapshot.items}


@pytest.mark.asyncio
async def test_repair_chapter_once_uses_patch_and_accepts_improvement(monkeypatch):
    before_text = "第一段。\n\n第二段。\n\n这一刻，他心中一凛，瞳孔微缩，深吸一口气。"
    after_text = "第一段。\n\n第二段。\n\n他关门。"
    before = ChapterQualitySnapshot(
        text=before_text,
        items=(QualityItem("template_phrase", "style", "模板高频词"),),
    )

    async def fake_patch(*_args, **_kwargs):
        return ChapterPatchResult(after_text, operations=2, error="")

    monkeypatch.setattr("app.services.chapter_writer.patch_chapter_body", fake_patch)
    outcome = await repair_chapter_once(
        object(),
        before_text,
        before,
        contract=None,
        failures=["模板高频词"],
    )
    assert outcome.accepted is True
    assert outcome.repair_kind == "patch"
    assert outcome.repair_units == 2
    assert outcome.body == after_text
    assert all(item.code != "template_phrase" for item in outcome.snapshot.items)


@pytest.mark.asyncio
async def test_direct_quality_gate_delegates_to_shared_pipeline(monkeypatch):
    from app.services import chapter_quality, chapter_writer

    async def fake_rubric(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(chapter_quality, "build_quality_rubric", fake_rubric)
    captured = {}

    async def fake_repair(cfg, body, before, **kwargs):
        captured.update({"body": body, "before": before, **kwargs})
        return RepairOutcome(
            body="改后的正文",
            snapshot=before,
            accepted=True,
            reason="hard-improved",
            repair_kind="expand",
            repair_units=100,
        )

    monkeypatch.setattr(
        "app.services.chapter_quality_pipeline.repair_chapter_once", fake_repair,
    )
    contract = _contract()
    body, report = await chapter_writer._run_quality_gate(
        object(),
        "短稿。",
        chapter_title="第一章",
        target=2000,
        contract=contract,
        previous_texts=["上一章原文"],
    )
    assert body == "改后的正文"
    assert report["revised"] is True
    assert captured["previous_texts"] == ["上一章原文"]
    assert captured["target"] == 2000
    assert captured["judge"] == "auto"


def test_both_write_entries_use_shared_quality_pipeline():
    import pathlib

    from app.services import chapter_writer

    modes_path = (
        pathlib.Path(chapter_writer.__file__).parent
        / "conversation_tools/writing/modes.py"
    )
    modes_src = modes_path.read_text(encoding="utf-8")
    writer_src = pathlib.Path(chapter_writer.__file__).read_text(encoding="utf-8")
    for src in (modes_src, writer_src):
        assert "normalize_body_for_quality" in src
        assert "repair_chapter_once" in src


def test_slop_repair_hints_include_paragraph_ids():
    from app.services.chapter_quality_pipeline import slop_repair_hints

    body = (
        "他推门进屋，窗外有风。\n\n"
        "那张纸压在桌角。\n\n"
        "屋里死寂。\n\n"
        "他等了三次，又抬手敲了三次。\n\n"
        + "这一段非常非常长用于测试超长段落定位" * 6
    )
    items = [
        QualityItem("that_start", "style", "那字开头句=2（要求 ≤1）"),
        QualityItem("template_phrase", "style", "模板高频词=1（要求 ≤0）"),
        QualityItem("repeated_time_unit", "style", "重复时间量词=['三次']"),
        QualityItem("style_para_max", "style", "最长段落 108 字，要求 ≤80"),
    ]
    hints = slop_repair_hints(body, items, limit=6)
    assert "[P2]那张纸压在桌角" in hints[0]
    assert "[P3]" in hints[1] and "死寂" in hints[1]
    assert "[P4]" in hints[2] and "三次" in hints[2]
    assert "[P5]" in hints[3]


def test_apply_chapter_patch_records_pure_replace_ops_only():
    from app.services.chapter_writer import apply_chapter_patch

    body = "甲。\n\n乙。\n\n丙。"
    pure = apply_chapter_patch(body, '{"replace":[{"id":2,"text":"乙改。"}]}')
    assert pure.replace_ops == ((2, "乙改。"),)
    mixed = apply_chapter_patch(body, '{"replace":[{"id":2,"text":"乙改。"}],"delete":[3]}')
    assert mixed.replace_ops == ()


@pytest.mark.asyncio
async def test_repair_chapter_once_salvages_clean_polish_replace_subset(monkeypatch):
    from app.services.chapter_quality_controller import evaluate_chapter_quality

    body = (
        "他把文件合上，放到柜子最上层。\n\n"
        "屋里死寂。\n\n"
        "苏晚晴拉开门，指尖敲了敲门框，看向窗外。\n\n"
        "他没有说话，转身走向走廊尽头。"
    )
    before = evaluate_chapter_quality(body, contract=None, hero="")
    assert any(item.code == "template_phrase" for item in before.items)

    # 模拟整包补丁：P2 干净删掉模板词「死寂」，P3 却误加了新的机械句式「连…都/也」和「没有A没有B」导致整包 quality-regressed
    bad_full = (
        "他把文件合上，放到柜子最上层。\n\n"
        "屋里没了声响。\n\n"
        "连空气都静下来，没有声音，没有回音，连门外的脚步也都听不见。\n\n"
        "他没有说话，转身走向走廊尽头。"
    )

    async def fake_patch(*_args, **_kwargs):
        return ChapterPatchResult(
            bad_full,
            operations=2,
            replace_ops=(
                (2, "屋里没了声响。"),
                (3, "连空气都静下来，没有声音，没有回音，连门外的脚步也都听不见。"),
            ),
        )

    monkeypatch.setattr("app.services.chapter_writer.patch_chapter_body", fake_patch)
    outcome = await repair_chapter_once(
        object(),
        body,
        before,
        contract=None,
        judge="polish",
        failures=["模板高频词=1"],
    )
    assert outcome.accepted is True
    assert outcome.repair_kind == "patch-subset"
    assert outcome.repair_units == 1
    assert "死寂" not in outcome.body
    assert "连空气都静下来" not in outcome.body
    assert all(item.code != "template_phrase" for item in outcome.snapshot.items)


@pytest.mark.asyncio
async def test_patch_chapter_body_guards_existing_word_range(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import patch_chapter_body

    captured = {}

    async def fake_complete(messages, _cfg, **_kwargs):
        captured["user"] = messages[1]["content"]
        return '{"replace":[{"id":1,"text":"他推开铁门。"}]}'

    monkeypatch.setattr(text_model, "complete_chat", fake_complete)
    body = "他推开门。" * 400
    await patch_chapter_body(
        object(),
        body,
        ["模板高频词=1"],
        chapter_title="测试",
        target_words=2000,
    )
    assert "已在目标区间 1800~2200 字内" in captured["user"]


def test_dialogue_polish_hint_matches_violation_direction():
    from app.services.conversation_tools.writing.modes import _dialogue_polish_hint

    too_high = _dialogue_polish_hint("对话占比 40.5%，要求 24%~38%", current_words=2000, target=2000)
    assert "高于声线要求" in too_high
    assert "降回要求区间" in too_high

    too_low_tight = _dialogue_polish_hint("对话占比 26.9%，要求 35%~55%", current_words=2330, target=2200)
    assert "低于声线要求" in too_low_tight
    assert "仅剩 70 字" in too_low_tight


def test_tune_story_style_allows_empty_dict_and_rejects_corrupt_json():
    from types import SimpleNamespace

    from app.routers.stories.style import StyleTuneIn, tune_story_style

    class _FakeDB:
        def __init__(self):
            self.committed = False

        def commit(self):
            self.committed = True

    story_empty = SimpleNamespace(style_constraint="{}")
    db = _FakeDB()
    res_empty = tune_story_style(StyleTuneIn(preset_key="more_colloquial"), story=story_empty, db=db)
    assert res_empty["ok"] is True
    assert db.committed is True

    story_bad = SimpleNamespace(style_constraint="{broken")
    res_bad = tune_story_style(StyleTuneIn(preset_key="more_colloquial"), story=story_bad, db=_FakeDB())
    assert res_bad["ok"] is False
    assert "损坏" in res_bad["error"]
