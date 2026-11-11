"""quality_benchmark 纯函数测试：只测离线指标，不调用任何模型。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.quality_benchmark import (  # noqa: E402
    analyze_file,
    analyze_text,
    build_ab_report,
    build_report,
    collect_files,
    compare_metrics,
    evaluate_flags,
    extract_dialogue_spans,
    main,
    render_summary,
    split_paragraphs,
    split_sentences,
)


class TestAnalyzeText:
    def test_basic_metrics(self):
        text = """「你来了。」他抬头。

雨下得很大。他站起来，把门关上。"""
        metrics = analyze_text(text)
        assert metrics["char_count"] == len("「你来了。」他抬头。雨下得很大。他站起来，把门关上。")
        assert metrics["paragraph_count"] == 2
        assert metrics["dialogue_chars"] == len("你来了。")
        assert 0 < metrics["dialogue_ratio"] < 1
        assert metrics["dialogue_paragraph_ratio"] == 0.5
        assert metrics["avg_sentence_len"] > 0
        assert metrics["sentence_len_std"] >= 0
        assert metrics["paragraph_len_max"] > 0
        assert metrics["paragraph_len_std"] >= 0

    def test_empty_text_is_all_zero(self):
        metrics = analyze_text("")
        assert metrics["char_count"] == 0
        assert metrics["dialogue_ratio"] == 0
        assert metrics["dialogue_paragraph_ratio"] == 0
        assert metrics["avg_sentence_len"] == 0
        assert metrics["paragraph_len_median"] == 0
        assert metrics["opening_type"] == "plain"
        assert metrics["ending_type"] == "plain"
        assert metrics["repeated_time_quantifiers"] == {}

    def test_dialogue_spans_support_all_quote_styles(self):
        text = '“第一句。”\n「第二句。」\n"第三句。"'
        assert extract_dialogue_spans(text) == ["第一句。", "第二句。", "第三句。"]
        assert analyze_text(text)["dialogue_chars"] == len("第一句。第二句。第三句。")

    def test_template_words_reuse_deai_rules_and_exempt_dialogue(self):
        text = """他心中一凛，顿时后退半步。

「心中一凛？」她问。"""
        metrics = analyze_text(text)
        assert metrics["template_count"] == 2
        assert metrics["template_narration_count"] == 1
        assert metrics["flavor_count"] >= 1
        assert metrics["template_per_500"] > 0

    def test_repeated_time_quantifiers(self):
        metrics = analyze_text("等了三秒，又过了三秒。两分钟后，两分钟过去。")
        assert metrics["repeated_time_quantifiers"] == {"三秒": 2, "两分钟": 2}
        assert metrics["repeated_time_count"] == 2

    def test_simile_and_body_reaction_counts(self):
        metrics = analyze_text("他像一只猫，蹲在门口。她的心跳得很快，指尖发凉。")
        assert metrics["simile_sentence_count"] == 1
        assert metrics["body_reaction_count"] == 2
        assert metrics["body_reaction_per_500"] > 0

    def test_opening_and_ending_classification(self):
        dialogue_open = analyze_text("「你凭什么？」他把杯子砸在桌上。\n\n他关上门走了。")
        assert dialogue_open["opening_type"] == "dialogue+conflict"
        assert dialogue_open["ending_type"] == "action"

        plain = analyze_text("天气很好，风从窗外吹进来。\n\n窗外的雪落得很慢。")
        assert plain["opening_type"] == "plain"
        assert plain["ending_type"] == "plain"

        dialogue_end = analyze_text("他看着她。\n\n她低声说：「早点回来。」")
        assert dialogue_end["ending_dialogue"] is True
        assert dialogue_end["ending_type"] == "dialogue"

    def test_duplicate_paragraphs(self):
        para = "这是一段会重复出现的段落。"
        metrics = analyze_text("\n\n".join([para, para, para, "另外一段。"]))
        assert metrics["paragraph_count"] == 4
        assert metrics["duplicate_paragraph_count"] == 2

    def test_split_helpers(self):
        text = "第一句。第二句！\n\n第三句？"
        assert split_paragraphs(text) == ["第一句。第二句！", "第三句？"]
        assert split_sentences(text) == ["第一句", "第二句", "第三句"]


class TestFlagsAndCompare:
    def test_evaluate_flags_catches_template_and_flat_open(self):
        metrics = analyze_text("他心中一凛，顿时后退。")
        flags = evaluate_flags(metrics)
        assert "template_phrase" in flags
        assert "opening_plain" in flags

    def test_evaluate_flags_empty_text(self):
        assert evaluate_flags(analyze_text("")) == ["empty_text"]

    def test_compare_metrics_delta_and_winner(self):
        baseline = analyze_text("他走。")
        candidate = analyze_text("他心中一凛，顿时心中一动。")
        comparison = compare_metrics(baseline, candidate)
        assert comparison["deltas"]["template_count"] == candidate["template_count"] - baseline["template_count"]
        assert comparison["winners"]["模板词"] == "baseline"
        assert comparison["hooks"]["opening"]["baseline"] == baseline["opening_type"]


class TestReports:
    def test_build_report_and_render_summary(self, tmp_path):
        path = tmp_path / "sample.txt"
        path.write_text("「你来了。」他关上门。", encoding="utf-8")
        report = build_report([path])
        assert report["mode"] == "files"
        assert report["files"][0]["name"] == "sample"
        summary = render_summary(report)
        for label in (
            "字数",
            "对话字数占比",
            "含对话段落占比",
            "平均句长",
            "句长标准差",
            "段落长度",
            "模板词",
            "AI味词",
            "比喻句",
            "身体反应词",
            "重复时间量词",
            "开头200字",
            "章末200字",
        ):
            assert label in summary

    def test_build_ab_report_and_summary(self, tmp_path):
        baseline = tmp_path / "human.txt"
        candidate = tmp_path / "generated.txt"
        baseline.write_text("「走。」他关上门。", encoding="utf-8")
        candidate.write_text("他心中一凛，顿时后退。", encoding="utf-8")
        report = build_ab_report(baseline, candidate)
        assert report["mode"] == "ab"
        assert report["comparison"]["deltas"]["template_count"] > 0
        summary = render_summary(report)
        assert "A/B 章节质量对比" in summary
        assert "方向明确项" in summary

    def test_analyze_file_supports_markdown(self, tmp_path):
        path = tmp_path / "chapter.md"
        path.write_text("# 第一章\n\n正文只有一句话。", encoding="utf-8")
        result = analyze_file(path)
        assert result["suffix"] == ".md"
        assert result["metrics"]["char_count"] == len("第一章正文只有一句话。")

    def test_collect_files_expands_directory_and_rejects_other_suffix(self, tmp_path):
        folder = tmp_path / "manuscripts"
        folder.mkdir()
        (folder / "b.md").write_text("正文。", encoding="utf-8")
        (folder / "a.txt").write_text("正文。", encoding="utf-8")
        (folder / "ignore.json").write_text("{}", encoding="utf-8")
        files = collect_files([folder])
        assert [item.name for item in files] == ["a.txt", "b.md"]

        with pytest.raises(ValueError):
            collect_files([tmp_path / "bad.pdf"])


class TestCli:
    def test_main_ab_json_output(self, tmp_path, capsys):
        baseline = tmp_path / "base.txt"
        candidate = tmp_path / "cand.txt"
        baseline.write_text("「走。」他关上门。", encoding="utf-8")
        candidate.write_text("他心中一凛，顿时后退。", encoding="utf-8")

        code = main(["--baseline", str(baseline), "--candidate", str(candidate), "--format", "json"])
        captured = capsys.readouterr()
        assert code == 0
        payload = json.loads(captured.out)
        assert payload["mode"] == "ab"
        assert payload["comparison"]["deltas"]["template_count"] > 0

    def test_main_requires_paired_ab_arguments(self):
        with pytest.raises(SystemExit):
            main(["--baseline", "only-baseline.txt"])
