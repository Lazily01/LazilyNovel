"""章节写作质量基准：可重复、离线、不依赖 LLM 的文本指标。

用法（在 backend 目录下运行）：
    .venv/bin/python scripts/quality_benchmark.py 章节1.txt 章节2.md
    .venv/bin/python scripts/quality_benchmark.py --baseline human_sample.txt --candidate generated.txt
    .venv/bin/python scripts/quality_benchmark.py --baseline human_sample.txt --candidate generated.txt --format json

输出：默认打印可读摘要 + JSON；--json-out 可把完整 JSON 落到指定文件。
本工具只做“文本体征”统计，用于同口径比较不同稿件，不冒充 AI 检测器，也不调用任何模型。

指标口径统一在 `app.services.quality_metrics`（v1.1）：
- 字数：去空白后的字符数（含标点）
- 对话字数占比：引号内文字占全文字数比例（不含引号本身）
- 句长：按 。！？!?；;… 切句后的去空白字符数
- 段落长度：按换行切自然段后的去空白字符数
- 模板词 / AI味词：复用 app.services.deai_rules（与生产校验同一清单）
- 比喻句数：含比喻词的句子数，排除图像/录像/摄像头等非比喻词
- 身体反应词频：部位+反应词或固定搭配
- 重复时间量词：同一个“数字 + 时间/次数单位”出现 ≥2 次
- 开头 200 字 / 章末 200 字：对话、冲突、动作收尾信号
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# 唯一指标源：生产门禁、评分接口、本脚本共用同一套口径。
from app.services.quality_metrics import (  # noqa: E402,F401  （后三个为兼容旧 import 的再导出）
    analyze_text,
    evaluate_flags,
    extract_dialogue_spans,
    split_paragraphs,
    split_sentences,
)

TOOL_NAME = "quality_benchmark"
TOOL_VERSION = "1.1.0"
SUPPORTED_SUFFIXES = {".txt", ".md"}

_OPENING_LABELS = {
    "dialogue": "对话切入",
    "conflict": "冲突切入",
    "dialogue+conflict": "对话+冲突切入",
    "plain": "平铺直叙",
}
_ENDING_LABELS = {
    "dialogue": "对话收尾",
    "action": "动作收尾",
    "dialogue+action": "动作+对话收尾",
    "plain": "其他收尾",
}
_FLAG_LABELS = {
    "empty_text": "空文本",
    "dialogue_low": "对话占比偏低",
    "dialogue_high": "对话占比偏高",
    "template_phrase": "出现模板词",
    "template_dense": "模板词密度偏高",
    "flavor_dense": "AI味词密度偏高",
    "duplicate_paragraphs": "重复段落偏多",
    "opening_plain": "开头缺少对话/冲突钩子",
    "ending_flat": "章末非动作/对话收尾",
}


def analyze_file(path: Path) -> dict[str, Any]:
    """读取单个 .txt/.md 文件并产出 {file, name, metrics, flags}。"""
    text = path.read_text(encoding="utf-8-sig")
    metrics = analyze_text(text)
    return {
        "file": str(path),
        "name": path.stem,
        "suffix": path.suffix.lower(),
        "metrics": metrics,
        "flags": evaluate_flags(metrics),
    }


def collect_files(inputs: Sequence[Path]) -> list[Path]:
    """展开输入路径（支持目录递归收集 .txt/.md），保持顺序并去重。"""
    files: list[Path] = []
    seen: set[Path] = set()
    for item in inputs:
        if item.is_dir():
            candidates = sorted(
                child for child in item.rglob("*") if child.is_file() and child.suffix.lower() in SUPPORTED_SUFFIXES
            )
        elif item.suffix.lower() in SUPPORTED_SUFFIXES:
            if not item.exists():
                raise FileNotFoundError(f"文件不存在：{item}")
            candidates = [item]
        else:
            raise ValueError(f"不支持的文件类型：{item}（只接受 .txt / .md）")
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                files.append(candidate)
    if not files:
        raise FileNotFoundError("没有找到可分析的 .txt / .md 文件")
    return files


_COMPARE_KEYS = (
    "char_count",
    "dialogue_ratio",
    "dialogue_paragraph_ratio",
    "avg_sentence_len",
    "sentence_len_std",
    "paragraph_len_median",
    "paragraph_len_max",
    "paragraph_len_std",
    "template_count",
    "template_narration_count",
    "template_per_500",
    "flavor_count",
    "flavor_per_500",
    "simile_sentence_count",
    "body_reaction_count",
    "body_reaction_per_500",
    "repeated_time_count",
    "duplicate_paragraph_count",
    "dash_count",
)

# 方向明确、越低越好的指标（用于 A/B 结论）
_LOWER_IS_BETTER = {
    "template_count": "模板词",
    "template_narration_count": "叙述层模板词",
    "flavor_per_500": "AI味词密度",
    "duplicate_paragraph_count": "重复段落",
    "dash_count": "破折号",
}


def compare_metrics(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """A/B 指标差值（候选 - 基线）+ 方向明确项的胜负。"""
    deltas = {
        key: round(float(candidate[key]) - float(baseline[key]), 3)
        for key in _COMPARE_KEYS
        if key in baseline and key in candidate
    }
    winners: dict[str, str] = {}
    for key, label in _LOWER_IS_BETTER.items():
        base_value = float(baseline[key])
        cand_value = float(candidate[key])
        if cand_value < base_value:
            winners[label] = "candidate"
        elif cand_value > base_value:
            winners[label] = "baseline"
        else:
            winners[label] = "tie"
    return {
        "deltas": deltas,
        "winners": winners,
        "hooks": {
            "opening": {"baseline": baseline["opening_type"], "candidate": candidate["opening_type"]},
            "ending": {"baseline": baseline["ending_type"], "candidate": candidate["ending_type"]},
        },
    }


def build_report(paths: Sequence[Path]) -> dict[str, Any]:
    """多文件体检报告。"""
    items = [analyze_file(path) for path in paths]
    return {"tool": TOOL_NAME, "version": TOOL_VERSION, "mode": "files", "files": items}


def build_ab_report(baseline: Path, candidate: Path) -> dict[str, Any]:
    """单基线 vs 单候选的 A/B 报告。"""
    baseline_item = analyze_file(baseline)
    candidate_item = analyze_file(candidate)
    return {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "mode": "ab",
        "baseline": baseline_item,
        "candidate": candidate_item,
        "comparison": compare_metrics(baseline_item["metrics"], candidate_item["metrics"]),
    }


def _format_repeated_times(value: dict[str, int]) -> str:
    if not value:
        return "无"
    return "、".join(f"{unit}×{count}" for unit, count in sorted(value.items()))


def _format_flags(flags: Sequence[str]) -> str:
    return "；".join(_FLAG_LABELS.get(flag, flag) for flag in flags) if flags else "无"


def _render_file_block(item: dict[str, Any]) -> str:
    metrics = item["metrics"]
    return "\n".join(
        [
            f"【{item['file']}】",
            f"  字数 {metrics['char_count']} ｜ 段落 {metrics['paragraph_count']} ｜ 句子 {metrics['sentence_count']}",
            f"  对话字数占比 {metrics['dialogue_ratio'] * 100:.1f}% ｜ 含对话段落占比 {metrics['dialogue_paragraph_ratio'] * 100:.1f}%",
            f"  平均句长 {metrics['avg_sentence_len']:.1f} ｜ 句长标准差 {metrics['sentence_len_std']:.1f}",
            f"  段落长度 中位 {metrics['paragraph_len_median']:.1f} / 最长 {metrics['paragraph_len_max']} / 标准差 {metrics['paragraph_len_std']:.1f}",
            f"  模板词 {metrics['template_count']} 次（{metrics['template_per_500']:.2f}/500字；叙述层 {metrics['template_narration_count']} 次）",
            f"  AI味词 {metrics['flavor_count']} 次（{metrics['flavor_per_500']:.2f}/500字）",
            f"  比喻句 {metrics['simile_sentence_count']} ｜ 身体反应词 {metrics['body_reaction_count']} 次（{metrics['body_reaction_per_500']:.2f}/500字）",
            f"  重复时间量词 {_format_repeated_times(metrics['repeated_time_quantifiers'])} ｜ 重复段落 {metrics['duplicate_paragraph_count']}",
            f"  开头200字 {_OPENING_LABELS.get(metrics['opening_type'], metrics['opening_type'])} ｜ 章末200字 {_ENDING_LABELS.get(metrics['ending_type'], metrics['ending_type'])}",
            f"  提示：{_format_flags(item['flags'])}",
        ]
    )


def _format_metric_value(key: str, value: Any) -> str:
    if key in {"dialogue_ratio", "dialogue_paragraph_ratio"}:
        return f"{float(value) * 100:.1f}%"
    if key in {
        "avg_sentence_len",
        "sentence_len_std",
        "paragraph_len_median",
        "paragraph_len_std",
        "template_per_500",
        "flavor_per_500",
        "body_reaction_per_500",
    }:
        return f"{float(value):.2f}"
    return str(value)


def _format_delta(key: str, delta: float) -> str:
    if key in {"dialogue_ratio", "dialogue_paragraph_ratio"}:
        return f"{delta * 100:+.1f}pp"
    if float(delta).is_integer():
        return f"{int(delta):+d}"
    return f"{delta:+.2f}"


def _render_ab_summary(report: dict[str, Any]) -> str:
    baseline = report["baseline"]
    candidate = report["candidate"]
    comparison = report["comparison"]
    deltas = comparison["deltas"]
    rows = [
        ("字数", "char_count"),
        ("对话字数占比", "dialogue_ratio"),
        ("含对话段落占比", "dialogue_paragraph_ratio"),
        ("平均句长", "avg_sentence_len"),
        ("句长标准差", "sentence_len_std"),
        ("段落长度中位数", "paragraph_len_median"),
        ("段落最长", "paragraph_len_max"),
        ("段落长度标准差", "paragraph_len_std"),
        ("模板词次数", "template_count"),
        ("模板词·叙述层", "template_narration_count"),
        ("模板词/500字", "template_per_500"),
        ("AI味词次数", "flavor_count"),
        ("AI味词/500字", "flavor_per_500"),
        ("比喻句数", "simile_sentence_count"),
        ("身体反应词次数", "body_reaction_count"),
        ("身体反应词/500字", "body_reaction_per_500"),
        ("重复时间量词数", "repeated_time_count"),
        ("重复段落数", "duplicate_paragraph_count"),
        ("破折号数", "dash_count"),
    ]
    lines = [
        "== A/B 章节质量对比 ==",
        f"基线：{baseline['file']}",
        f"候选：{candidate['file']}",
        "",
        "指标 ｜ 基线 ｜ 候选 ｜ 差值（候选-基线）",
        "--- ｜ --- ｜ --- ｜ ---",
    ]
    for label, key in rows:
        base_value = baseline["metrics"][key]
        cand_value = candidate["metrics"][key]
        lines.append(
            f"{label} ｜ {_format_metric_value(key, base_value)} ｜ "
            f"{_format_metric_value(key, cand_value)} ｜ {_format_delta(key, deltas[key])}"
        )
    lines += [
        "",
        f"开头200字：基线 {_OPENING_LABELS.get(baseline['metrics']['opening_type'], baseline['metrics']['opening_type'])}"
        f" / 候选 {_OPENING_LABELS.get(candidate['metrics']['opening_type'], candidate['metrics']['opening_type'])}",
        f"章末200字：基线 {_ENDING_LABELS.get(baseline['metrics']['ending_type'], baseline['metrics']['ending_type'])}"
        f" / 候选 {_ENDING_LABELS.get(candidate['metrics']['ending_type'], candidate['metrics']['ending_type'])}",
        "",
        "方向明确项：",
    ]
    winner_label = {"candidate": "候选更好", "baseline": "基线更好", "tie": "持平"}
    for label, winner in comparison["winners"].items():
        lines.append(f"- {label}：{winner_label[winner]}")
    lines += [
        "",
        f"基线提示：{_format_flags(baseline['flags'])}",
        f"候选提示：{_format_flags(candidate['flags'])}",
    ]
    return "\n".join(lines)


def render_summary(report: dict[str, Any]) -> str:
    """把报告 dict 渲染成中文可读摘要（与 JSON 同源）。"""
    if report.get("mode") == "ab":
        return _render_ab_summary(report)
    blocks = [_render_file_block(item) for item in report.get("files", [])]
    return "\n\n".join(blocks)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="章节写作质量基准：离线统计文本指标，支持多文件体检与 A/B 对比。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python scripts/quality_benchmark.py chapter1.txt chapter2.md\n"
            "  python scripts/quality_benchmark.py --baseline human.txt --candidate generated.txt\n"
            "  python scripts/quality_benchmark.py --baseline human.txt --candidate generated.txt --format json\n"
        ),
    )
    parser.add_argument("files", nargs="*", type=Path, help="一个或多个 .txt/.md 章节文件（也可传目录）")
    parser.add_argument("--baseline", type=Path, help="A/B 对比的基线文件（人工样本）")
    parser.add_argument("--candidate", type=Path, help="A/B 对比的候选文件（生成稿）")
    parser.add_argument("--json-out", type=Path, help="把完整 JSON 写到指定文件")
    parser.add_argument(
        "--format",
        choices=("both", "summary", "json"),
        default="both",
        help="输出格式：both=摘要+JSON（默认），summary=仅摘要，json=仅 JSON",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if bool(args.baseline) != bool(args.candidate):
        parser.error("--baseline 与 --candidate 必须成对提供")
    if args.baseline and args.candidate:
        if args.files:
            parser.error("使用 --baseline/--candidate 时不要再传位置文件参数")
        if not args.baseline.exists() or not args.candidate.exists():
            parser.error("--baseline / --candidate 文件不存在")
        report = build_ab_report(args.baseline, args.candidate)
    elif args.files:
        try:
            report = build_report(collect_files(args.files))
        except (ValueError, FileNotFoundError) as exc:
            parser.error(str(exc))
            raise AssertionError("unreachable") from exc
    else:
        parser.error("请提供章节文件，或使用 --baseline/--candidate 做 A/B 对比")
        raise AssertionError("unreachable")

    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")

    if args.format in ("both", "summary"):
        print(render_summary(report))
        if args.format == "both":
            print("\n--- JSON ---")
    if args.format in ("both", "json"):
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
