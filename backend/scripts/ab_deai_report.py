"""A/B生成结果的统计对比报告：对话占比 / AI模板词（叙述层，对话豁免）/ 特征词密度 / 段落节奏。

用法：python scripts/ab_deai_report.py
输出：小说文章/AB测试/统计对比.md
"""
from __future__ import annotations

import re
import statistics
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.services.deai_rules import AI_FLAVOR_WORDS, AI_TEMPLATES  # noqa: E402

OUT_DIR = Path("/Users/lazily/Desktop/懒人写作/小说文章/AB测试")

DIALOGUE_RE = re.compile(r"「[^」]*」|“[^”]*”|\"[^\"]*\"")


def analyze(path: Path) -> dict:
    t = path.read_text(encoding="utf-8").strip()
    paras = [p.strip() for p in re.split(r"\n+", t) if p.strip()]
    lens = [len(p) for p in paras]
    total = sum(lens)
    dlg_spans = DIALOGUE_RE.findall(t)
    dlg_chars = sum(len(s) for s in dlg_spans)
    dlg_paras = sum(1 for p in paras if DIALOGUE_RE.search(p))

    narration = DIALOGUE_RE.sub("", t)  # 对话豁免后的叙述层
    templates_all = [(w, t.count(w)) for w in AI_TEMPLATES if t.count(w)]
    templates_narr = [(w, narration.count(w)) for w in AI_TEMPLATES if narration.count(w)]
    flavor = [(w, t.count(w)) for w in AI_FLAVOR_WORDS if t.count(w)]
    flavor_density = sum(c for _, c in flavor) / max(total / 500, 1)
    na_start = sum(1 for p in paras if p.startswith("那"))
    dup = len(paras) - len({p for p in paras if len(p) > 6})

    return {
        "字数": total,
        "对话字数占比": f"{dlg_chars / total * 100:.0f}%",
        "含对话段落占比": f"{dlg_paras / len(paras) * 100:.0f}%",
        "段落长度中位/最长": f"{statistics.median(lens):.0f}/{max(lens)}",
        "段落长度标准差": f"{statistics.stdev(lens):.1f}",
        "模板词·全文": f"{sum(c for _, c in templates_all)}次",
        "模板词·叙述层(豁免对话)": f"{sum(c for _, c in templates_narr)}次",
        "特征词密度/500字": f"{flavor_density:.2f} ({sum(c for _, c in flavor)}次)",
        "「那」开头段": na_start,
        "重复段落": dup,
    }


def main() -> None:
    files = sorted(OUT_DIR.glob("*.txt"))
    if not files:
        raise SystemExit("AB测试目录下没有 .txt 生成结果，先跑 ab_deai_test.py")
    rows = {f.stem: {k: str(v) for k, v in analyze(f).items()} for f in files}
    keys = list(next(iter(rows.values())).keys())

    lines = ["# A/B去AI味统计对比", "", "| 指标 | " + " | ".join(rows.keys()) + " |",
             "|" + "---|" * (len(rows) + 1)]
    for k in keys:
        lines.append(f"| {k} | " + " | ".join(rows[name][k] for name in rows) + " |")
    lines += [
        "",
        "说明：",
        "- 模板词/特征词口径来自 backend/app/services/deai_rules.py（生产校验同一份清单）。",
        "- 「叙述层」= 去掉引号内对话后计数：对话里的口语词不算AI指纹。",
        "- 基线：基线_家宴文=检测器100%人工的对照样本；基线_夜间循环=检测器100%AI的对照样本。",
        "- 本报告是文本侧统计，不是检测器分数；最终以检测器实测为准。",
        "- 检测器实测分数与结论见同目录《检测器实测记录.md》（本脚本重写本文件，不会动那份记录）。",
    ]
    report = OUT_DIR / "统计对比.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n[done] {report}")


if __name__ == "__main__":
    main()
