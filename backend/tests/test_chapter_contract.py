"""章节交付契约测试（2026-09-23 P1）。

契约存在的意义是消灭「告诉了却不检查 / 检查了却没告诉」的不对称，所以测试也按这个来：
- 告诉写手的清单里必须有这些条目（写手才知道要交什么）；
- 写后核对必须真能判出达标/不达标（否则清单是装饰）；
- 判据必须是零 LLM、可复算的（同一份正文两次核对结果一致）。
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services.chapter_contract import (  # noqa: E402
    SEVERITY_HARD,
    SEVERITY_STYLE,
    build_chapter_contract,
    check_contract,
    coverage_ratio,
    extract_beat_field,
    render_for_writer,
    summarize,
    with_beats,
)


class _Story:
    def __init__(self, perspective: str = "第三人称", style_constraint: str | None = None):
        self.perspective = perspective
        self.style_constraint = style_constraint


BP = {
    "length_type": "long",
    "acts": [{
        "name": "第一卷",
        "range": [1, 12],
        "volumes": [{
            "name": "第一卷",
            "range": [1, 12],
            "chapters": [
                {"number": 6, "name": "冷冻室的尸体", "summary": "主角潜入冷冻室",
                 "story": "陈默撬开铁门进入冷冻室，发现一具与妹妹同名的遗体"},
                {"number": 7, "name": "停职", "summary": "陈默被认定精神异常",
                 "story": "反转：陈默被认定精神异常，失去工作"},
            ],
        }],
    }],
    "characters_state": [{"name": "陈默"}, {"name": "老赵"}, {"name": "周婷"}],
    "aliases": {"陈默": ["老陈"]},
    "foreshadowing": [
        {"seed": "地下室冷冻室的门", "setup_chapter": 5, "payoff_chapter": 6, "status": "live"},
        {"seed": "妹妹旧照与照片同底", "setup_chapter": 8, "payoff_chapter": 12, "status": "pending"},
    ],
    "progress": {"forbidden": ["第9章前不得揭晓周婷是卧底", "不得把老赵写成凶手"]},
}

BIBLE = {
    "protagonist": {"name": "陈默"},
    "word_count": 2000,
    "foreshadowing_plan": [{"seed": "老赵的搪瓷缸子", "setup_chapter": 7, "payoff_chapter": 15}],
    "forbidden": ["第10章前不得说明照片来源"],
}


def _contract(
    chapter: int = 7,
    *,
    perspective: str = "第三人称",
    beats: str = "",
    style_constraint: str | None = None,
):
    return build_chapter_contract(
        story_id=118, chapter_number=chapter, bp=BP, bible=BIBLE,
        story=_Story(perspective, style_constraint), target_words=2000, beats_text=beats,
    )


class TestContractShape:
    def test_first_person_can_narrate_without_an_unnatural_self_introduction(self):
        first = _contract(perspective="第一人称")
        third = _contract(perspective="第三人称")
        body = "我推开冷冻室铁门，拿起了沾水的照片。"
        assert next(r for r in check_contract(body, first) if r.item_id == "hero_name").ok
        assert not next(r for r in check_contract(body, third) if r.item_id == "hero_name").ok

    def test_plain_and_saved_html_have_identical_length_verdicts_with_entities(self):
        from app.services.chapter_contract import ChapterContract, ContractItem
        from app.services.chapter_text import prose_text_to_html
        from shared.text_stats import count_content_words

        plain = "陈默说：A & B，三 < 五。\n\n" * 20
        saved = prose_text_to_html(plain)
        words = count_content_words(saved)
        contract = ChapterContract(118, 1, words, (ContractItem(
            id="length", kind="delivery", severity="hard", source="字数", requirement="保存口径",
            check="word_range", params={"lo": words, "hi": words},
        ),))
        for source in (plain, saved):
            result = check_contract(source, contract)[0]
            assert result.ok
            assert f"字数={words}，" in result.detail

    def test_length_is_hard_and_exact(self):
        c = _contract()
        item = c.by_id("length")
        assert item is not None and item.severity == SEVERITY_HARD
        assert item.params == {
            "lo": 1800,
            "hi": 2200,
            "gate_lo": 1760,
            "gate_hi": 2240,
        }

    def test_story_event_from_blueprint(self):
        item = _contract(7).by_id("story_event")
        assert item is not None and "陈默被认定精神异常" in item.requirement
        assert item.severity == SEVERITY_STYLE

    def test_bible_foreshadowing_merged_in(self):
        """伏笔有两个来源（蓝图 + 圣经），契约必须合并 —— 第 7 章埋的是圣经里那条。"""
        ids = [i.id for i in _contract(7).items if i.check == "seed_present"]
        seeds = [i.params["seed"] for i in _contract(7).items if i.check == "seed_present"]
        assert ids and any("搪瓷缸子" in s for s in seeds)
        assert all(i.severity == SEVERITY_STYLE for i in _contract(7).items if i.check == "seed_present")

    def test_payoff_chapter_lists_seed(self):
        seeds = [i.params["seed"] for i in _contract(6).items if i.check == "seed_present"]
        assert any("冷冻室的门" in s for s in seeds)

    def test_hero_name_uses_bible_with_aliases(self):
        item = _contract().by_id("hero_name")
        assert item is not None
        assert item.params["hero"] == "陈默"
        assert "老陈" in item.params["keys"]

    def test_forbidden_scope_expires(self):
        """第 9 章前不许揭周婷 → 第 7 章列；第 10 章不再列（禁令已过期）。"""
        assert _contract(7).by_id("forbidden") is not None
        late = _contract(10).by_id("forbidden")
        assert late is None or "周婷" not in late.requirement

    def test_pov_unknown_perspective_skipped(self):
        assert _contract(perspective="").by_id("pov") is None
        assert _contract(perspective="第三人称").by_id("pov") is not None

    def test_cast_from_story_text(self):
        """章纲点到、档案里有的角色要进清单（第 7 章章纲没点到别人 → 无此项）。"""
        assert _contract(7).by_id("cast") is None
        # 第 6 章章纲没点名，改成点名场景验证
        bp = dict(BP)
        bp["acts"][0]["volumes"][0]["chapters"][0]["story"] = "陈默与周婷一起撬开铁门"
        c = build_chapter_contract(story_id=1, chapter_number=6, bp=bp, bible=BIBLE, target_words=2000)
        item = c.by_id("cast")
        assert item is not None and "周婷" in item.requirement

    def test_beats_adds_hook_item(self):
        c = with_beats(_contract(), "情绪·紧张\n章末钩子：老赵的反常让陈默决定夜里再回来\n")
        item = c.by_id("hook")
        assert item is not None and item.severity == SEVERITY_STYLE
        assert "夜里再回来" in item.requirement

    def test_style_pack_params_enter_contract_and_writer_checklist(self):
        constraint = json.dumps({
            "tone": "番茄快节奏",
            "style_pack_id": "tomato-fast",
            "params": {
                "dialogue_ratio": [0.35, 0.55],
                "para_max_chars": 80,
                "sentence_max_chars": 150,
                "opening_type": "conflict_dialogue",
                "ending_type": "hook_dialogue",
            },
        }, ensure_ascii=False)
        contract = _contract(style_constraint=constraint)
        ids = {item.id for item in contract.items}
        assert {
            "style_dialogue_ratio", "style_para_max", "style_sentence_max",
            "style_opening_dialogue", "style_ending_dialogue",
        } <= ids
        writer = render_for_writer(contract)
        assert "文风包：对话占比 35%~55%" in writer
        assert "每段不超过 80 字" in writer
        assert "开篇 120 字内直接出现冲突性对话" in writer

    def test_beat_field_extraction(self):
        assert extract_beat_field("章末钩子：他不知道该信谁\n其它：x", "章末钩子") == "他不知道该信谁"
        assert extract_beat_field("没有这个字段", "章末钩子") == ""


class TestWriterChecklist:
    def test_renders_hard_requirements(self):
        text = render_for_writer(_contract())
        assert "本章交付清单" in text
        assert "1800~2200 字" in text
        assert "陈默被认定精神异常" in text        # 章纲核心事件（章纲原文，不是章名）
        assert "陈默" in text                      # 主角规范名
        assert "第三章" not in text and "第三人称" in text

    def test_renders_forbidden(self):
        assert "禁止提前" in render_for_writer(_contract(7))

    def test_empty_contract_renders_nothing(self):
        c = build_chapter_contract(story_id=1, chapter_number=99, bp={}, bible={})
        assert render_for_writer(c) == ""


class TestContractChecks:
    """写后核对：每条都要真的判得出来。"""

    def _body(self, *, words: int = 2000, extra: str = "") -> str:
        """造一段约 words 字、含主角名与伏笔的正文。"""
        base = "陈默推开门，冷风灌进来。他站了一会儿，老赵的搪瓷缸子放在桌上，里面还有半缸凉水。"
        n = max(1, words // len(base))
        return base * n + extra

    def test_all_pass_when_requirements_met(self):
        body = (
            "陈默撬开铁门进入冷冻室，发现一具与妹妹同名的遗体。"
            "陈默被认定精神异常，失去工作。"
            "老赵的搪瓷缸子还在桌上，里面还有半缸凉水。"
        ) * 33
        results = check_contract(body, _contract(7))
        summary = summarize(results)
        assert summary["ok"] is True, summary

    def test_length_failure_detected(self):
        results = check_contract("陈默很累。" * 10, _contract(7))
        failed = {r.item_id: r for r in results if not r.ok}
        assert "length" in failed
        assert failed["length"].severity == SEVERITY_HARD
        assert "要求 1800~2200" in failed["length"].detail

    def test_length_gate_and_contract_share_the_same_engineering_tolerance(self):
        contract = _contract(7)
        length_result = next(
            result for result in check_contract("字" * 1795, contract)
            if result.item_id == "length"
        )
        assert length_result.ok is True
        assert "工程容差 1760~2240" in length_result.detail

    def test_story_coverage_failure_detected(self):
        body = ("陈默在街上买了个包子。老赵的搪瓷缸子放在桌上。" * 60)
        failed = {r.item_id: r for r in check_contract(body, _contract(7)) if not r.ok}
        assert "story_event" in failed
        assert "精神异常" in failed["story_event"].detail
        assert "不能证明情节缺失" in failed["story_event"].detail

    def test_paraphrased_story_event_is_not_reported_as_missing(self):
        """QA 130：车票、明日、红线都写出时，不能因没照抄章纲而报 0%。"""
        outline = "铺垫与钩子：秦岚捡到明日车票，红线引起注意。"
        body = (
            "秦岚在月台排水沟边抽出一张纸片。是车票。"
            "她翻过票面，乘车日期那栏写着：明日。"
            "秦岚注意到老陈袖口的一根红线，与票边那根颜色一样。"
        )
        assert coverage_ratio(outline, body) >= 0.6

    def test_story_coverage_is_a_signal_not_an_objective_hard_failure(self):
        """词面覆盖无法判断否定、因果，不能拿来驱动昂贵的硬伤修订。"""
        assert _contract(7).by_id("story_event").severity == SEVERITY_STYLE

    def test_foreshadow_description_is_not_a_hard_failure(self):
        """计划写法不等于正文用词；漏命中不能单独触发昂贵修订。"""
        body = "钟针一直没走，广播却报出了不存在的时间。"
        failed = [r for r in check_contract(body, _contract(7)) if r.item_id.startswith("foreshadow_") and not r.ok]
        assert failed
        assert all(r.severity == SEVERITY_STYLE for r in failed)
        assert all("不能证明" in r.detail for r in failed)

    def test_hero_name_missing_detected(self):
        body = ("老赵把缸子端起来，喝了口水，没说话。" * 60)
        failed = {r.item_id: r for r in check_contract(body, _contract(7)) if not r.ok}
        assert "hero_name" in failed

    def test_style_pack_param_failures_are_detected(self):
        constraint = json.dumps({
            "tone": "番茄快节奏",
            "params": {
                "dialogue_ratio": [0.35, 0.55],
                "para_max_chars": 80,
                "sentence_max_chars": 150,
                "opening_type": "conflict_dialogue",
                "ending_type": "hook_dialogue",
            },
        }, ensure_ascii=False)
        body = "这是一段没有对白的叙述。" * 80
        failed = {
            r.item_id: r for r in check_contract(
                body, _contract(style_constraint=constraint)
            ) if not r.ok
        }
        assert "style_dialogue_ratio" in failed
        assert "style_opening_dialogue" in failed
        assert "style_ending_dialogue" in failed
        assert "style_para_max" in failed or "style_sentence_max" in failed

    def test_style_pack_param_pass_when_body_matches(self):
        constraint = json.dumps({
            "tone": "番茄快节奏",
            "params": {
                "dialogue_ratio": [0.35, 0.55],
                "para_max_chars": 80,
                "sentence_max_chars": 150,
                "opening_type": "conflict_dialogue",
                "ending_type": "hook_dialogue",
            },
        }, ensure_ascii=False)
        body = (
            "“你终于来了。”陈默把门推开。\n"
            "“东西呢？”老赵盯着他的手。\n"
            "“先回答我。”陈默没有让开。\n"
            "“你妹妹还活着。”老赵压低声音。\n"
        ) * 35
        results = {
            r.item_id: r for r in check_contract(
                body, _contract(style_constraint=constraint)
            )
            if r.item_id.startswith("style_")
        }
        assert results and all(r.ok for r in results.values()), {
            key: value.detail for key, value in results.items() if not value.ok
        }

    def test_style_paragraph_check_reads_html_paragraph_boundaries(self):
        constraint = json.dumps({
            "tone": "番茄快节奏",
            "params": {"para_max_chars": 80},
        }, ensure_ascii=False)
        body = (
            "<p>“你终于来了。”陈默把门推开。</p>"
            "<p>“东西呢？”老赵盯着他的手。</p>"
        ) * 20
        result = next(
            r for r in check_contract(body, _contract(style_constraint=constraint))
            if r.item_id == "style_para_max"
        )
        assert result.ok, result.detail

    def test_hook_signal(self):
        beats = "章末钩子：老赵的反常让陈默决定夜里再回来"
        c = with_beats(_contract(), beats)
        bad = ("陈默把搪瓷缸子放下，回宿舍睡了。" * 60)
        failed = {r.item_id: r for r in check_contract(bad, c) if not r.ok}
        assert "hook" in failed and failed["hook"].severity == SEVERITY_STYLE
        good = bad + "夜里，他又走到了那扇铁门前。他决定夜里再回来一次。"
        assert "hook" not in {r.item_id for r in check_contract(good, c) if not r.ok}

    def test_pov_warns_on_first_person_in_third_person_book(self):
        body = ("我心里发慌，我站起来，我推开门，我又想起妹妹。" * 40) + "老赵的搪瓷缸子还在。"
        failed = {r.item_id: r for r in check_contract(body, _contract(7)) if not r.ok}
        assert "pov" in failed and failed["pov"].severity == SEVERITY_STYLE

    def test_dialogue_quotes_excluded_from_pov(self):
        """第三人称书里对白中的「我」不算违规。"""
        body = ("「我不知道。」老赵说。" * 40) + standalone_hook()
        assert "pov" not in {r.item_id for r in check_contract(body, _contract(7)) if not r.ok}

    def test_forbidden_signal_is_style_and_specific(self):
        """「周婷是卧底」在第 7 章说出来 → 可疑信号（只报，不硬判）。"""
        body = "陈默这才明白，原来周婷就是卧底。老赵的搪瓷缸子还在。"
        failed = {r.item_id: r for r in check_contract(body, _contract(7)) if not r.ok}
        assert "forbidden" in failed and failed["forbidden"].severity == SEVERITY_STYLE
        assert "周婷" in failed["forbidden"].detail

    def test_plain_mention_not_flagged(self):
        body = "陈默问周婷有没有见过那扇门。老赵的搪瓷缸子还在桌上。"
        assert "forbidden" not in {r.item_id for r in check_contract(body, _contract(7)) if not r.ok}

    def test_checks_are_deterministic(self):
        body = "陈默撬开铁门进入冷冻室，发现一具与妹妹同名的遗体。" * 30
        first = summarize(check_contract(body, _contract(7)))
        second = summarize(check_contract(body, _contract(7)))
        assert first == second


def standalone_hook() -> str:
    return "陈默撬开铁门进入冷冻室。陈默被认定精神异常，失去工作。老赵的搪瓷缸子还在桌上。" * 30


class TestSummarize:
    def test_summary_splits_severity(self):
        results = check_contract("陈默很累。" * 5, _contract(7))
        s = summarize(results)
        assert s["ok"] is False
        assert "length" in s["hard_failed"]
        assert s["line"]


def test_directory_contract_separates_style_signal_from_hard_failure(monkeypatch):
    """1363/1500 字已达硬门槛；章纲词面未命中只能提示待复核。"""
    from app.core import database
    from app.routers.chapters import _contract_check_sync
    from app.services import blueprint_service, story_service

    chapter = SimpleNamespace(chapter_number=1, novel_content="路" * 1363)

    class FakeQuery:
        def filter(self, *_args):
            return self

        def order_by(self, *_args):
            return self

        def all(self):
            return [chapter]

    class FakeDb:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def get(self, *_args):
            return SimpleNamespace(id=131, perspective="")

        def query(self, *_args):
            return FakeQuery()

    blueprint = {
        "length_type": "short",
        "acts": [{"chapters": [{
            "number": 1,
            "story": "秦岚发现旧车票和新车票的日期相同，决定追查车站时钟的秘密",
        }]}],
    }
    monkeypatch.setattr(database, "SessionLocal", FakeDb)
    monkeypatch.setattr(blueprint_service, "get_story_blueprint", lambda *_args: blueprint)
    monkeypatch.setattr(story_service, "get_story_bible", lambda *_args: {})

    passed = _contract_check_sync(131, [1], 1500)[0]
    assert passed["ok"] is True
    assert passed["failed"] == []
    assert [w["item_id"] for w in passed["warnings"]] == ["story_event"]

    chapter.novel_content = "路" * 1000
    short = _contract_check_sync(131, [1], 1500)[0]
    assert short["ok"] is False
    assert [f["item_id"] for f in short["failed"]] == ["length"]
    assert [w["item_id"] for w in short["warnings"]] == ["story_event"]
