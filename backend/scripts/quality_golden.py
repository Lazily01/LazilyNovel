"""黄金样本离线基准：固定语料 + 指标快照 diff（零 LLM、零网络）。

用法（在 backend 目录下运行）：
    .venv/bin/python scripts/quality_golden.py            # 打印当前快照
    .venv/bin/python scripts/quality_golden.py --check    # 对比 baseline；有漂移 exit 1
    .venv/bin/python scripts/quality_golden.py --update   # 有意变更后重写 baseline.json
    .venv/bin/python scripts/quality_golden.py --json     # 输出完整快照 JSON

改提示词 / 规则 / 指标 / 文本规范化后跑一次 --check：
- 通过 = 现有语料的客观指标与基线一致（测试既有的文本体征契约没有被意外改动）；
- 漂移 = 先看 diff 确认是否预期，预期才 --update，并随代码一起提交新的 baseline.json。
指标口径唯一来自 app.services.quality_metrics.analyze_text。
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

from app.services.quality_metrics import analyze_text  # noqa: E402

GOLDEN_DIR = _BACKEND_DIR / "evals" / "golden"
MANIFEST_PATH = GOLDEN_DIR / "manifest.json"
BASELINE_PATH = GOLDEN_DIR / "baseline.json"
TOOL_VERSION = "1.0.0"

# 黄金快照只锁「稳定且用于比较正文体征」的指标；新增指标需要在这里显式加入。
SNAPSHOT_KEYS: tuple[str, ...] = (
    "char_count",
    "dialogue_ratio",
    "dialogue_paragraph_ratio",
    "avg_sentence_len",
    "sentence_len_std",
    "paragraph_len_median",
    "paragraph_len_max",
    "short_para_ratio",
    "template_count",
    "template_per_500",
    "flavor_count",
    "flavor_per_500",
    "simile_sentence_count",
    "body_reaction_count",
    "body_reaction_per_500",
    "repeated_time_count",
    "duplicate_paragraph_count",
    "repeat_sentence",
    "event_restatement",
    "dash_narrative_count",
    "opening_type",
    "ending_type",
)


def _round(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 4)
    return value


def load_manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def build_snapshot() -> dict[str, Any]:
    manifest = load_manifest()
    samples: dict[str, Any] = {}
    for entry in manifest.get("samples") or []:
        path = GOLDEN_DIR / str(entry["file"])
        if not path.exists():
            raise FileNotFoundError(f"黄金样本缺失：{path}")
        text = path.read_text(encoding="utf-8-sig")
        metrics = analyze_text(text)
        samples[str(entry["id"])] = {
            "label": str(entry.get("label") or entry["id"]),
            **{key: _round(metrics.get(key)) for key in SNAPSHOT_KEYS},
        }
    return {
        "tool": "quality_golden",
        "tool_version": TOOL_VERSION,
        "manifest_version": manifest.get("version"),
        "samples": samples,
    }


def diff_snapshots(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if expected.get("manifest_version") != actual.get("manifest_version"):
        problems.append(
            f"manifest_version: baseline={expected.get('manifest_version')} actual={actual.get('manifest_version')}"
        )
    exp_samples = expected.get("samples") or {}
    act_samples = actual.get("samples") or {}
    for sample_id in sorted(set(exp_samples) | set(act_samples)):
        exp = exp_samples.get(sample_id)
        act = act_samples.get(sample_id)
        if exp is None:
            problems.append(f"{sample_id}: 基线缺少该样本")
            continue
        if act is None:
            problems.append(f"{sample_id}: 快照缺少该样本（样本被删除？）")
            continue
        for key in SNAPSHOT_KEYS:
            if exp.get(key) != act.get(key):
                problems.append(f"{sample_id}.{key}: baseline={exp.get(key)!r} actual={act.get(key)!r}")
    return problems


def render_summary(snapshot: dict[str, Any]) -> str:
    lines = [f"黄金样本快照 v{TOOL_VERSION}（{len(snapshot.get('samples') or {})} 条）"]
    for sample_id, data in (snapshot.get("samples") or {}).items():
        lines.append(
            f"  - {sample_id}: {data.get('char_count')} 字 / 对话 {data.get('dialogue_ratio')} / "
            f"句长 {data.get('avg_sentence_len')} / 模板词 {data.get('template_count')} / "
            f"AI味 {data.get('flavor_per_500')} / 复述 {data.get('event_restatement')}"
        )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="黄金样本离线质量基准")
    parser.add_argument("--check", action="store_true", help="对比 baseline.json，发现漂移则 exit 1")
    parser.add_argument("--update", action="store_true", help="用当前快照重写 baseline.json")
    parser.add_argument("--json", action="store_true", help="输出完整快照 JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    snapshot = build_snapshot()

    if args.update:
        BASELINE_PATH.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"已更新基线：{BASELINE_PATH}")
        return 0

    if args.json:
        print(json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    print(render_summary(snapshot))
    if args.check:
        if not BASELINE_PATH.exists():
            print(f"基线不存在：{BASELINE_PATH}（先运行 --update 生成）", file=sys.stderr)
            return 1
        expected = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        problems = diff_snapshots(expected, snapshot)
        if problems:
            print(f"黄金样本指标漂移 {len(problems)} 处：", file=sys.stderr)
            for item in problems:
                print(f"  - {item}", file=sys.stderr)
            return 1
        print("黄金样本无漂移（与 baseline.json 一致）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
