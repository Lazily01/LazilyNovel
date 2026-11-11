"""修订验收与触发的判据测试（2026-09-23 P0）。

背景（书 118 的 13 次真实修订调用，全部记录在 var/revise_trace.jsonl）：

| 章 | 首检问题 | 轮数 | 修后 | 结果 |
|----|---------|------|------|------|
| 1  | 字数=1633（偏短） | 1 | 1 | 回退原稿 |
| 7  | 字数=3354 + 重复时间量词 | 1 | 2 | **回退原稿（超长稿入库）** |
| 9  | 字数=1451 + 没有A没有B + 重复量词 | 1 | 3 | 回退原稿 |
| 2/5/6 | 只有 1~2 条表达层问题 | 1 | 同首检 | 白花一次调用 |

两条根因：
1. **验收只数条数**（`len(failures2) < len(current_failures)`）——修好字数但多一条
   AI 味会被判「无改善」而丢掉；修好一条 AI 味但字数仍超标却算「改善」照收。
2. **修订者不知道目标字数**（提示词里从不写），还被禁止改动剧情 → 去掉 1150 字不可能。

这里把这两条的判据钉住。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services.chapter_quality import (  # noqa: E402
    SEVERITY_HARD,
    SEVERITY_STYLE,
    QualityItem,
    accept_revision,
    check_chapter_quality_items,
    severity_rank,
    should_attempt_revision,
)
from app.services.chapter_writer import build_revise_user_prompt  # noqa: E402


def _item(code: str, severity: str) -> QualityItem:
    return QualityItem(code=code, severity=severity, message=f"{code}")


def _body(n_periods: int, *, extra: str = "") -> str:
    """n_periods 句一段的正文（每句约 30 字），用于构造超长/偏短样本。"""
    sentence = "陈默走进走廊，冷风从门缝里钻进来，他站了一会儿才伸手推门。"
    return "<p>" + (sentence * n_periods) + extra + "</p>"


class TestSeverityMapping:
    """机械检查要按严重度分类：字数=硬伤，其余=表达层。"""

    def test_length_is_hard(self):
        _m, items = check_chapter_quality_items(_body(120), hero="陈默", target=2000)
        codes = {i.code: i.severity for i in items}
        assert codes.get("length") == SEVERITY_HARD

    def test_under_length_is_hard_too(self):
        _m, items = check_chapter_quality_items(_body(10), hero="陈默", target=2000)
        assert any(i.code == "length" and i.severity == SEVERITY_HARD for i in items)

    def test_style_items_are_style(self):
        text = _body(60, extra="他顿了顿——然后又顿了顿——最后还是走了。" + "一口" + "一口")
        _m, items = check_chapter_quality_items(text, hero="陈默", target=None)
        assert items, "样本应当触发至少一条机械问题"
        assert all(i.severity == SEVERITY_STYLE for i in items)

    def test_no_target_no_length_item(self):
        _m, items = check_chapter_quality_items(_body(120), hero="陈默", target=None)
        assert not any(i.code == "length" for i in items)


class TestReviseTrigger:
    """值不值得花一次 LLM 修订（旧实现：只要有问题就修）。"""

    def test_clean_text_not_revised(self):
        assert should_attempt_revision([]) == (False, "no-issue")

    def test_single_style_item_skipped(self):
        """1 条破折号不值得花 25 秒 —— 书 118 的 2/5/6 章就是这样白花的。"""
        assert should_attempt_revision([_item("dash", SEVERITY_STYLE)]) == (False, "below-threshold")

    def test_two_style_items_skipped(self):
        items = [_item("dash", SEVERITY_STYLE), _item("repeated_time_unit", SEVERITY_STYLE)]
        assert should_attempt_revision(items)[0] is False

    def test_style_batch_triggers(self):
        items = [_item(f"s{i}", SEVERITY_STYLE) for i in range(3)]
        assert should_attempt_revision(items) == (True, "style-batch")

    def test_hard_triggers_even_alone(self):
        assert should_attempt_revision([_item("length", SEVERITY_HARD)]) == (True, "hard")

    def test_hard_is_not_hidden_by_many_style_items(self):
        items = [_item(f"s{i}", SEVERITY_STYLE) for i in range(7)]
        items.append(_item("length", SEVERITY_HARD))
        assert should_attempt_revision(items) == (True, "hard")

    def test_too_many_skipped(self):
        items = [_item(f"s{i}", SEVERITY_STYLE) for i in range(7)]
        assert should_attempt_revision(items) == (False, "too-many")


class TestAcceptRevision:
    """验收判据：先比硬伤，再比表达层（替换旧的「条数减少」）。"""

    # 书 118 第 7 章的真实首检：字数=3354，要求 1800~2200 / 重复时间量词=['一口','一遍']
    CH7_INITIAL = [_item("length", SEVERITY_HARD), _item("repeated_time_unit", SEVERITY_STYLE)]

    def test_hard_improved_with_style_regression_is_rejected(self):
        """字数修好但文字更差：不自动收，保留原稿并交作者复核。

        旧判据只看 hard 条数，会把「3354 字→2200 字但多 3 条 AI 味」的稿子静默入库；
        实测这正是「越修越像 AI」的来源。
        """
        cand = [_item("dash", SEVERITY_STYLE), _item("flavor", SEVERITY_STYLE),
                _item("template", SEVERITY_STYLE)]
        assert severity_rank(cand) == (0, 3)
        assert severity_rank(self.CH7_INITIAL) == (1, 1)
        ok, reason = accept_revision(cand_items=cand, cur_items=self.CH7_INITIAL)
        assert ok is False and reason == "hard-improved-style-regressed"

    def test_hard_regression_rejected_even_if_style_better(self):
        """把字数修坏去换表达层，不划算 → 拒绝。"""
        cur = [_item("dash", SEVERITY_STYLE)]
        cand = [_item("length", SEVERITY_HARD)]
        ok, reason = accept_revision(cand_items=cand, cur_items=cur)
        assert ok is False and reason == "hard-regressed"

    def test_style_improved_accepted(self):
        ok, reason = accept_revision(
            cand_items=[_item("length", SEVERITY_HARD)],
            cur_items=self.CH7_INITIAL,   # 少了重复时间量词，字数仍是硬伤
        )
        assert ok is True and reason == "style-improved"

    def test_no_improvement_rejected(self):
        ok, reason = accept_revision(cand_items=self.CH7_INITIAL, cur_items=self.CH7_INITIAL)
        assert ok is False and reason == "no-improvement"

    def test_partial_length_reduction_can_continue_to_next_round(self):
        current = [_item("length", SEVERITY_HARD), _item("dash", SEVERITY_STYLE)]
        ok, reason = accept_revision(
            cand_items=current, cur_items=current,
            cand_length_distance=100, cur_length_distance=500,
        )
        assert ok is True and reason == "length-closer"

    def test_partial_length_reduction_cannot_hide_new_hard_or_style_regression(self):
        current = [_item("length", SEVERITY_HARD)]
        for candidate in (
            [_item("length", SEVERITY_HARD), _item("hero_name", SEVERITY_HARD)],
            [_item("length", SEVERITY_HARD), _item("dash", SEVERITY_STYLE)],
        ):
            ok, _ = accept_revision(
                cand_items=candidate, cur_items=current,
                cand_length_distance=100, cur_length_distance=500,
            )
            assert ok is False

    def test_template_regression_rejected(self):
        """表达层条数少了，但把模板词引回来了 → 不收。"""
        cur = [_item("dash", SEVERITY_STYLE), _item("flavor", SEVERITY_STYLE)]
        cand = [_item("dash", SEVERITY_STYLE)]
        ok, reason = accept_revision(
            cand_items=cand, cur_items=cur, cand_template_count=2, cur_template_count=0,
        )
        assert ok is False and reason == "template-regressed"


class TestRevisePromptCarriesLengthMandate:
    """修订请求必须带上目标字数（旧提示词里根本没有）。"""

    def test_length_block_present(self):
        prompt = build_revise_user_prompt(
            chapter_title="停职",
            failures=["字数=3354，要求 1800~2200"],
            body=_body(120),
            target_words=2000,
        )
        assert "【本章字数硬要求：1800~2200 字" in prompt
        assert "超长时按此顺序删" in prompt          # 复用写手提示词的删除顺序
        assert "偏短时把缺的那一拍写足" in prompt
        # 当前字数要如实告知（修订者据此判断砍多少）
        assert f"当前 {len(_body(120).replace('<p>', '').replace('</p>', ''))} 字" in prompt

    def test_no_block_without_target(self):
        prompt = build_revise_user_prompt(
            chapter_title="停职", failures=["破折号=10（要求 ≤5）"], body=_body(10),
        )
        assert "字数硬要求" not in prompt

    def test_overlength_revision_requires_explicit_net_cut_without_expansion(self):
        prompt = build_revise_user_prompt(
            chapter_title="废土诬陷", failures=["字数超出上限"],
            body="字" * 1800, target_words=1200,
        )
        assert "本轮至少净删 400 字" in prompt
        assert "压缩到 1400 字以内之前" in prompt
        assert "不要补无关景物、重复心理或新桥段" in prompt

    def test_failures_and_body_included(self):
        prompt = build_revise_user_prompt(
            chapter_title="停职", failures=["破折号=10（要求 ≤5）"], body="正文内容",
            target_words=2000,
        )
        assert "- 破折号=10（要求 ≤5）" in prompt
        assert prompt.rstrip().endswith("正文内容")

    def test_selected_style_template_is_kept_during_targeted_revision(self):
        prompt = build_revise_user_prompt(
            chapter_title="停职",
            failures=["字数=3354，要求 1800~2200"],
            body="正文内容",
            target_words=2000,
            style_layer="克制叙述；对话短促；不用形容词堆叠。",
        )
        assert "【文风模板（作者最后一次选择，唯一文风依据" in prompt
        assert "克制叙述；对话短促；不用形容词堆叠。" in prompt
