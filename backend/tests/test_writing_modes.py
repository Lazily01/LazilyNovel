"""小说写作流水线的最终交付判定。"""
from types import SimpleNamespace

import pytest

from app.services.chapter_contract import ChapterContract, ContractItem
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.writing import modes
from app.services.final_chapter_review import FinalChapterReview, FinalGoal
from shared.text_stats import count_content_words


@pytest.mark.asyncio
@pytest.mark.parametrize("check_fails", [False, True])
@pytest.mark.parametrize("final_chapter", [False, True])
async def test_semantic_findings_are_reported_without_rewriting_chapter(monkeypatch, check_fails, final_chapter):
    original = "秦岚在空荡的旧站台上来回走动。" * 140
    assert count_content_words(original) == 2100
    saved = {}

    async def platform(*_args):
        return ""

    async def word_count(*_args):
        return 2000

    async def beats(*_args, **_kwargs):
        return ""

    async def write(*_args, **_kwargs):
        assert _kwargs["author_request"] == "请保留前章清晨时间，写完检查，不自动改稿。"
        assert _kwargs["prev_source_excerpt"] == "清晨六点四十，秦岚走到旧站。"
        return original

    async def world_state(*_args, **kwargs):
        assert kwargs["chapter_end"] == 0
        return ""

    async def check(*_args):
        assert "挂钟永远停在三点十七分" in _args[1]
        if check_fails:
            raise RuntimeError("模型输出被截断")
        return [{"issue": "车票事件尚未落地", "status": "confirmed"}]

    async def revise(*_args, **_kwargs):
        raise AssertionError("疑似语义发现不得自动改写正文")

    async def review_final(*_args, **_kwargs):
        if check_fails:
            raise TimeoutError("终章审查超时")
        return FinalChapterReview((FinalGoal("揭示真相", False),))

    monkeypatch.setattr(modes, "_bible_platform", platform)
    monkeypatch.setattr(modes, "_bible_word_count", word_count)
    monkeypatch.setattr(modes, "_world_rule_evidence", lambda _story_id: "\n挂钟永远停在三点十七分")
    monkeypatch.setattr(modes, "_get_or_generate_beats", beats)
    monkeypatch.setattr(modes, "_commit_chapter_html", lambda _ctx, _n, html, **_kwargs: saved.update(html=html))
    monkeypatch.setattr(modes, "_after_write_sync", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("app.services.chapter_writer.stream_chapter_body", write)
    monkeypatch.setattr("app.services.chapter_writer.revise_chapter_body", revise)
    monkeypatch.setattr("app.services.chapter_quality.check_chapter_quality_items", lambda *_args, **_kwargs: ({}, []))
    monkeypatch.setattr("app.services.style_baseline.paired_drift", lambda *_args: 0.0)
    monkeypatch.setattr("src.services.consistency_service.load_world_state", world_state)
    monkeypatch.setattr("src.services.consistency_service.check_chapter_consistency", check)
    monkeypatch.setattr("app.services.final_chapter_review.review_final_chapter", review_final)

    contract = ChapterContract(130, 1, None, (
        ContractItem(
            id="story_event", kind="delivery", severity="style", source="蓝图",
            requirement="秦岚捡到明日车票", check="story_coverage",
            params={"story": "秦岚捡到明日车票", "min": 0.6},
        ),
    ))
    info = {
        "contract": contract, "summary": "揭示真相", "style_note": "", "style_profile": "",
        "style_layer": "", "prev_ending": "", "genre": "悬疑", "audience": "",
        "anchors": "", "protagonist_name": "秦岚", "key_chapters": (1,),
        "leaf_texts": ["第一章"] if final_chapter else ["第一章", "第二章"],
        "content_version": 0,
        "prev_source_excerpt": "清晨六点四十，秦岚走到旧站。",
    }
    ctx = SimpleNamespace(deps=_ConvDeps(story_id=130, auto_sync=False,
        user_message="请保留前章清晨时间，写完检查，不自动改稿。"))

    result = await modes._ProseMode().write(ctx, object(), 1, info, "旧站拾票", "")

    assert saved["html"].count("秦岚在空荡的旧站台") == 140
    assert "启发式信号待复核 1 项" in result
    if check_fails:
        assert "语义检查失败，未完成逻辑核对" in result
        assert "语义检查未检出" not in result
        assert not getattr(ctx.deps, "turn_builtin_checked_content", {})
    else:
        assert "语义检查确认 1 处高置信矛盾" in result
        assert "未自动修改正文" in result
        assert "车票事件尚未落地" in result
        assert ctx.deps.turn_builtin_checked_content[(130, 1)] == saved["html"]
    assert "交付清单硬性未达标" not in result
    assert f"（{count_content_words(saved['html'])} 字" in result
    assert "不含最终正文" in result
    assert "不要根据章纲或节拍卡推测已写情节" in result
    if final_chapter:
        if check_fails:
            assert "终章目标未证实/待复核（审查失败），全书闭环待核" in result
        else:
            assert "终章目标未证实/待修订，全书闭环待核" in result
    else:
        assert "终章目标" not in result
