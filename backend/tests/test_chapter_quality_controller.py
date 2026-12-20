"""统一质量控制器：回归保护、定向补丁和单次修复边界。"""
from __future__ import annotations

import pytest

from app.services.chapter_contract import ContractResult
from app.services.chapter_quality import QualityItem
from app.services.chapter_quality_controller import (
    ChapterQualitySnapshot,
    QualityPolicy,
    judge_author_edit,
    judge_auto_repair,
    paragraph_preservation,
    should_repair,
)
from app.services.chapter_writer import apply_chapter_patch, expand_chapter_body


def _snapshot(
    text: str,
    items: tuple[QualityItem, ...] = (),
    contract: tuple[ContractResult, ...] = (),
) -> ChapterQualitySnapshot:
    return ChapterQualitySnapshot(text=text, items=items, contract_results=contract)


def test_multiple_unconfirmed_plot_signals_do_not_buy_an_automatic_rewrite():
    codes = ("story_event", "hook", "cast")
    snapshot = _snapshot("正文。", tuple(QualityItem(c, "style", c) for c in codes),
                         tuple(ContractResult(c, "style", False, c) for c in codes))
    assert should_repair(snapshot) == (False, "no-issue")
    hard = _snapshot("短稿。", (QualityItem("length", "hard", "偏短"),), ())
    assert should_repair(hard) == (True, "hard")


def test_objective_length_repair_does_not_also_rewrite_style():
    from app.services.chapter_quality_controller import repairable_items

    snapshot = _snapshot("正文。", (QualityItem("length", "hard", "偏长"),
                                   QualityItem("dash", "style", "破折号多")))
    assert [item.code for item in repairable_items(snapshot)] == ["length"]


@pytest.mark.parametrize("invalid_id", [True, 1.5, 1.0, "1.5", None])
def test_invalid_patch_ids_cannot_be_coerced_into_editing_paragraph_one(invalid_id):
    import json

    original = "第一段保持原样。\n\n第二段是结尾。"
    patch = apply_chapter_patch(original, json.dumps({"replace": [{"id": invalid_id, "text": "错误替换。"}]}))
    assert patch.error
    assert patch.text == original


def test_expansion_preserves_original_paragraphs_but_rewrite_does_not():
    before = "第一段。\n\n第二段。\n\n第三段。"
    expanded = before + "\n\n第四段。\n\n第五段。"
    rewritten = "甲。\n\n乙。\n\n丙。"
    assert paragraph_preservation(before, expanded) == 1.0
    assert paragraph_preservation(before, rewritten) == 0.0


def test_auto_repair_rejects_new_failure_even_if_target_improves(monkeypatch):
    before = _snapshot(
        "甲。\n\n乙。\n\n丙。",
        items=(QualityItem("length", "hard", "字数不够"),),
    )
    after = _snapshot(
        "甲。\n\n乙。\n\n丙。\n\n丁。",
        items=(QualityItem("dash", "style", "破折号过多"),),
    )
    monkeypatch.setattr("app.services.chapter_quality_controller.paired_drift", lambda *_args: 0.0)
    decision = judge_auto_repair(before, after, target_words=2000)
    assert decision.accepted is False
    assert decision.reason == "quality-regressed"
    assert "dash" in decision.regressions
    # 仅偏短补写路径显式允许「补进字数区间 + 带出新风格项」交付，不让整章拒写
    flagged = judge_auto_repair(
        before, after, target_words=2000, allow_length_style_tradeoff=True,
    )
    assert flagged.accepted is True
    assert flagged.reason == "length-improved-style-flagged"
    assert "dash" in flagged.regressions


def test_auto_repair_rejects_full_resample_of_a_short_chapter(monkeypatch):
    before = _snapshot(
        "第一段。\n\n第二段。\n\n第三段。",
        items=(QualityItem("length", "hard", "字数不够"),),
    )
    after = _snapshot("完全不同。\n\n重新写过。\n\n没有保留。")
    monkeypatch.setattr("app.services.chapter_quality_controller.paired_drift", lambda *_args: 0.0)
    decision = judge_auto_repair(before, after, target_words=2000)
    assert decision.accepted is False
    assert decision.reason == "too-much-unrequested-change"


def test_append_is_only_allowed_when_draft_is_not_barely_started():
    policy = QualityPolicy.auto_chapter()
    assert policy.allows_append(1737, 2000) is True
    assert policy.allows_append(1599, 2000) is True
    assert policy.allows_append(1299, 2000) is False


def test_author_edit_accepts_safe_local_change(monkeypatch):
    before = _snapshot("第一段。\n\n第二段。\n\n第三段。")
    after = _snapshot("第一段。\n\n第二段改得更冷峻。\n\n第三段。")
    monkeypatch.setattr("app.services.chapter_quality_controller.paired_drift", lambda *_args: 0.0)
    decision = judge_author_edit(before, after, policy=QualityPolicy.author_edit())
    assert decision.accepted is True
    assert decision.reason == "author-edit-safe"


def test_style_polish_can_accept_when_repair_also_fixes_hard_issue():
    from app.services.chapter_quality_controller import judge_style_polish

    before = _snapshot(
        "第一段。\n\n第二段。\n\n第三段。\n\n这一刻，他心中一凛，瞳孔微缩，深吸一口气。",
        items=(
            QualityItem("length", "hard", "字数不够"),
            QualityItem("template_phrase", "style", "模板高频词"),
        ),
    )
    after = _snapshot(
        "第一段。\n\n第二段。\n\n第三段。\n\n他停下来，把门轻轻带上，屋里只剩雨声。",
        items=(),
    )
    decision = judge_style_polish(before, after, target_words=None)
    assert decision.accepted is True
    assert decision.reason == "style-polish-improved"


def test_accept_revision_rejects_style_gain_that_widens_length_gap():
    cur = [QualityItem("length", "hard", "字数不够"), QualityItem("dash", "style", "破折号")]
    cand = [QualityItem("length", "hard", "字数不够")]
    from app.services.chapter_quality import accept_revision
    ok, reason = accept_revision(
        cand_items=cand, cur_items=cur,
        cand_length_distance=800, cur_length_distance=200,
    )
    assert ok is False and reason == "length-regressed"


def test_style_polish_accepts_dialogue_ratio_entering_voice_range(monkeypatch):
    from app.services.chapter_quality_controller import judge_style_polish

    def snap(text, ok):
        return ChapterQualitySnapshot(
            text=text,
            items=(),
            contract_results=(
                ContractResult("style_dialogue_ratio", "style", ok, "对话占比"),
            ),
        )

    before = snap("第一段。\n\n第二段。\n\n第三段。\n\n第四段。", False)
    after = snap("第一段。\n\n“第二段。”\n\n第三段。\n\n第四段。", True)
    monkeypatch.setattr("app.services.chapter_quality_controller.paired_drift", lambda *_args: 0.0)
    decision = judge_style_polish(before, after, target_words=None)
    assert decision.accepted is True
    assert decision.reason == "style-polish-improved"


def test_style_polish_accepts_same_item_count_when_slop_severity_drops(monkeypatch):
    from app.services.chapter_quality_controller import judge_style_polish

    before = _snapshot(
        "第一段。\n\n第二段。\n\n第三段。\n\n他像风一样跑。",
        items=(QualityItem("simile", "style", "比喻密度"),),
    )
    before = ChapterQualitySnapshot(
        text=before.text, items=before.items, metrics={"simile_per_1000": 6.0},
    )
    after = _snapshot(
        "第一段。\n\n第二段。\n\n第三段。\n\n他跑得很快。",
        items=(QualityItem("simile", "style", "比喻密度"),),
    )
    after = ChapterQualitySnapshot(
        text=after.text, items=after.items, metrics={"simile_per_1000": 2.5},
    )
    decision = judge_style_polish(before, after, target_words=None)
    assert decision.accepted is True
    assert decision.reason == "style-polish-improved"


def test_apply_patch_supports_replace_delete_insert_and_keeps_other_paragraphs():
    body = "第一段。\n\n第二段。\n\n第三段。"
    raw = """
    {
      "replace": [{"id": 2, "text": "第二段改稿。"}],
      "delete": [3],
      "insert_after": [{"id": 1, "text": "新增一段。"}]
    }
    """
    result = apply_chapter_patch(body, raw)
    assert result.error == ""
    assert result.text == "第一段。\n\n新增一段。\n\n第二段改稿。"
    assert result.operations == 3


def test_invalid_patch_is_rejected_without_touching_body():
    body = "第一段。\n\n第二段。"
    result = apply_chapter_patch(body, '{"replace":[{"id":99,"text":"越界"}]}')
    assert result.text == body
    assert result.error.startswith("invalid-replace-id")


def test_single_newline_paragraphs_from_html_still_receive_distinct_ids():
    body = "第一段。\n第二段。\n第三段。"
    result = apply_chapter_patch(
        body,
        '{"replace":[{"id":2,"text":"第二段改稿。"}]}',
    )
    assert result.error == ""
    assert result.text == "第一段。\n\n第二段改稿。\n\n第三段。"


@pytest.mark.asyncio
async def test_underlength_expansion_inserts_before_ending_without_rewriting(monkeypatch):
    body = "第一段。\n\n第二段。\n\n章末钩子。"

    async def fake_complete(*_args, **_kwargs):
        return "补写一段推进和人物动作。" * 8 + "\n\n" + "补写一段有效对话。" * 8

    monkeypatch.setattr("app.services.text_model.complete_chat", fake_complete)
    result = await expand_chapter_body(
        object(),
        body,
        chapter_title="旧站",
        target_words=2000,
        needed_words=500,
    )
    assert result.error == ""
    assert result.text.startswith("第一段。\n\n第二段。\n\n补写一段推进")
    assert result.text.endswith("\n\n章末钩子。")
    assert result.added_words > 0
