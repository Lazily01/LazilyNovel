"""小说写作流水线的最终交付判定。"""
from types import SimpleNamespace

import pytest

from app.services.chapter_contract import ChapterContract, ContractItem
from app.services.chapter_writer import ChapterExpansionResult
from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.writing import modes
from app.services.final_chapter_review import FinalChapterReview, FinalGoal
from shared.text_stats import count_content_words


@pytest.mark.parametrize("message", ["请按全书规划连续写10章。", "请连续写10章。", "按照蓝图连着写10章。"])
def test_natural_batch_instructions_authorize_writing(message):
    from app.services.conversation_tools.writing._guard import _author_write_intent

    draft, edit, targets = _author_write_intent(message)
    assert draft and not edit and targets is None


def test_newline_padding_cannot_make_an_underlength_manuscript_pass():
    from app.exceptions import BadRequest
    from app.services.chapter_text import count_draft_words
    from app.services.conversation_tools.textutils import _content_to_html
    from app.services.conversation_tools.writing._guard import _hard_length_gate

    body = "\n\n".join(["甲" * 20] * 85)
    deps = _ConvDeps(story_id=130)
    assert len(body) > 1800
    assert count_draft_words(body) == count_content_words(_content_to_html(body)) == 1700
    with pytest.raises(BadRequest, match="字数=1700"):
        _hard_length_gate(deps, 1, body, 2000)
    assert deps.turn_retained_drafts[1] == body


def test_draft_count_matches_persistence_for_html_escapes_and_blank_lines():
    from app.services.chapter_text import count_draft_words
    from app.services.conversation_tools.textutils import _content_to_html

    body = "  陈默说：A & B。  \n\n\n林晚写下“3 < 5”。\n"
    html = _content_to_html(body)
    assert count_draft_words(body) == count_content_words(html)
    assert count_draft_words(html) == count_content_words(html)


@pytest.mark.asyncio
async def test_an_unresolved_canonical_name_cannot_be_committed(monkeypatch):
    from app.exceptions import BadRequest

    body = "另一个人推门走进档案室，取走了封存的物证。" * 20

    async def empty(*_args, **_kwargs):
        return ""

    async def write(*_args, **_kwargs):
        return body

    def commit(*_args, **_kwargs):
        raise AssertionError("主角名硬约束失败时不得落库")

    monkeypatch.setattr(modes, "_bible_platform", empty)
    monkeypatch.setattr(modes, "_get_or_generate_beats", empty)
    monkeypatch.setattr(modes, "_commit_chapter_html", commit)
    monkeypatch.setattr("app.services.chapter_writer.stream_chapter_body", write)
    monkeypatch.setattr("app.services.chapter_quality_controller.should_repair", lambda _snapshot: (False, "no-budget"))
    contract = ChapterContract(135, 1, None, (ContractItem(
        id="hero_name", kind="delivery", severity="hard", source="主角卡", requirement="主角为秦岚",
        check="name_present", params={"keys": ["秦岚"], "hero": "秦岚"},
    ),))
    info = dict(contract=contract, title="物证", summary="秦岚取回物证", style_note="", style_profile="",
                style_layer="", prev_ending="", genre="悬疑", audience="", anchors="",
                protagonist_name="秦岚", target_words=None)
    deps = _ConvDeps(story_id=135, user_message="请写第1章。")
    with pytest.raises(BadRequest, match="设定硬约束未通过"):
        await modes._ProseMode().write(SimpleNamespace(deps=deps), object(), 1, info, "物证", "")
    assert deps.turn_retained_drafts[1] == body


@pytest.mark.asyncio
async def test_script_uses_the_selected_pack_when_no_template_is_selected(monkeypatch):
    from app.core import database
    from app.services import script_writer
    from app.services.conversation_tools import anchors

    class ReadOnlySession:
        def __enter__(self): return self
        def __exit__(self, *_args): return None

    async def no_anchors(*_args):
        return ""

    async def generate(_cfg, _outline, _ep, instruction, **_kwargs):
        assert "每次对话只推进一个信息" in instruction
        return "场 1 · 屋内 · 夜 · 内\n苏念：先检查报告。\n△苏念翻开档案。\n" * 3, {"gates": [{"ok": True}]}, False

    monkeypatch.setattr(database, "SessionLocal", ReadOnlySession)
    monkeypatch.setattr(script_writer, "load_script_outline", lambda *_args: {"episodes": [{}]})
    monkeypatch.setattr(script_writer, "generate_episode_with_quality", generate)
    monkeypatch.setattr(anchors, "_build_writing_anchors_text", no_anchors)
    monkeypatch.setattr(modes, "_commit_chapter_html", lambda *_a, **_kw: None)
    monkeypatch.setattr(modes, "_after_write_sync", lambda *_a, **_kw: None)
    ctx = SimpleNamespace(deps=_ConvDeps(story_id=136, auto_sync=False))
    await modes._ScriptMode().write(ctx, object(), 1,
        {"content_version": 0, "style_layer": "", "style_profile": "每次对话只推进一个信息"}, "物证", "")


@pytest.mark.asyncio
@pytest.mark.parametrize("check_fails", [False, True])
@pytest.mark.parametrize("final_chapter", [False, True])
@pytest.mark.parametrize("final_timeout", [False, True])
async def test_semantic_findings_are_reported_without_rewriting_chapter(monkeypatch, check_fails, final_chapter, final_timeout):
    original = "秦岚在空荡的旧站台上来回走动。" * 140
    assert count_content_words(original) == 2100
    saved = {}

    async def platform(*_args):
        return ""

    async def word_count(*_args):
        return 2100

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
        if final_timeout:
            await modes.asyncio.sleep(1)
        if check_fails:
            raise TimeoutError("终章审查超时")
        return FinalChapterReview((FinalGoal("揭示真相", False),))

    if final_timeout:
        timeout = modes.asyncio.timeout

        def fast_deadline(seconds):
            assert seconds == 90
            return timeout(0.001)

        monkeypatch.setattr(modes.asyncio, "timeout", fast_deadline)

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
    assert "启发式信号" not in result
    assert "词面线索覆盖率" not in result
    assert "不保证无误" not in result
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
        if check_fails or final_timeout:
            assert "终章目标未证实/待复核（审查失败），全书闭环待核" in result
        else:
            assert "终章目标未证实/待修订，全书闭环待核" in result
    else:
        assert "终章目标" not in result


@pytest.mark.asyncio
async def test_prose_pipeline_uses_append_only_expansion_for_underlength_once(monkeypatch):
    from app.exceptions import BadRequest

    original = "秦岚站在旧站台上等车。" * 160
    expansion_calls = 0

    async def platform(*_args):
        return ""

    async def word_count(*_args):
        return 2100

    async def beats(*_args, **_kwargs):
        return ""

    async def write(*_args, **_kwargs):
        return original

    async def expand(*_args, **_kwargs):
        nonlocal expansion_calls
        expansion_calls += 1
        return ChapterExpansionResult(
            original + "\n\n秦岚又往前走了半步，听见车轮压过积水。",
            added_words=20,
        )

    async def patch_must_not_run(*_args, **_kwargs):
        raise AssertionError("短稿应走只追加补写，不走向量补丁")

    monkeypatch.setattr(modes, "_bible_platform", platform)
    monkeypatch.setattr(modes, "_bible_word_count", word_count)
    monkeypatch.setattr(modes, "_get_or_generate_beats", beats)
    monkeypatch.setattr("app.services.chapter_writer.stream_chapter_body", write)
    monkeypatch.setattr("app.services.chapter_writer.expand_chapter_body", expand)
    monkeypatch.setattr("app.services.chapter_writer.patch_chapter_body", patch_must_not_run)
    monkeypatch.setattr(
        "app.services.chapter_quality_controller.paired_drift",
        lambda *_args: 0.0,
    )

    contract = ChapterContract(131, 1, 2100, (
        ContractItem(
            id="length", kind="delivery", severity="hard", source="作品圣经",
            requirement="1900~2300 字", check="word_range",
            params={"lo": 1900, "hi": 2300, "gate_lo": 1860, "gate_hi": 2340},
        ),
    ))
    info = {
        "contract": contract, "summary": "车站等人", "style_note": "", "style_profile": "",
        "style_layer": "", "prev_ending": "", "genre": "悬疑", "audience": "",
        "anchors": "", "protagonist_name": "秦岚", "key_chapters": (),
        "leaf_texts": ["第一章", "第二章"], "content_version": 0,
        "prev_source_excerpt": "", "target_words": 2100,
    }
    ctx = SimpleNamespace(deps=_ConvDeps(
        story_id=131, auto_sync=False, user_message="请写第1章。",
    ))

    with pytest.raises(BadRequest):
        await modes._ProseMode().write(ctx, object(), 1, info, "旧站等车", "")

    assert expansion_calls == 1
