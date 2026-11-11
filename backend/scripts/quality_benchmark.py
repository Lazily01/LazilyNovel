"""章节写作质量基准：可重复、离线、不依赖 LLM 的文本指标。

用法（在 backend 目录下运行）：
    .venv/bin/python scripts/quality_benchmark.py 章节1.txt 章节2.md
    .venv/bin/python scripts/quality_benchmark.py --baseline human_sample.txt --candidate generated.txt
    .venv/bin/python scripts/quality_benchmark.py --baseline human_sample.txt --candidate generated.txt --format json

输出：默认打印可读摘要 + JSON；--json-out 可把完整 JSON 落到指定文件。
本工具只做“文本体征”统计，用于同口径比较不同稿件，不冒充 AI 检测器，也不调用任何模型。

指标口径：
- 字数：去空白后的字符数（含标点），与 scripts/ab_deai_report.py 的历史口径一致；
- 对话字数占比：引号内文字（“”、「」、『』、""）占全文字数比例；
- 含对话段落占比：至少含一处引号对话的段落 / 非空段落数；
- 句长：按 。！？；…!?; 等句末标点切句后的去空白字符数；
- 段落长度：按换行切分后的去空白字符数；
- 模板词 / AI味词：复用 app.services.deai_rules 的 AI_TEMPLATES / AI_FLAVOR_WORDS（与生产校验同一清单）；
- 比喻句数：含“像/仿佛/如同/宛如/好似/犹如”的句子数（排除图像、影像、好像等非比喻用法）；
- 身体反应词频：心跳、喉结、瞳孔、指尖、胸口、后背等身体反应的次数与每 500 字密度；
- 重复时间量词：同一个“数字 + 时间/次数单位”（如 三秒、两分钟、第三次）出现 ≥2 次；
- 开头 200 字：前 200 个非空白字符内是否出现对话或冲突信号；
- 章末 200 字：末 200 个非空白字符的最后一个句子是否以动作或对话收尾。
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.deai_rules import (  # noqa: E402
    build_flavor_pattern,
    build_template_pattern,
)

TOOL_NAME = "quality_benchmark"
TOOL_VERSION = "1.0.0"
SUPPORTED_SUFFIXES = {".txt", ".md"}

# ─── 文本切分 ────────────────────────────────────────────────
_PARAGRAPH_SPLIT_RE = re.compile(r"\n+")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;…]+|(?<!\d)\.(?!\d)")
_SEPARATOR_RE = re.compile(r"^\s*(?:[=\-_*~]{3,})\s*$")
_MARKDOWN_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s*")
_MARKDOWN_QUOTE_RE = re.compile(r"^\s{0,3}>\s?")

# 对话：全角弯引号、直角引号、双直角引号、半角双引号（兼容半角标点稿）
_DIALOGUE_RE = re.compile(r"“([^”]*)”|「([^」]*)」|『([^』]*)』|\"([^\"\n]*)\"")

# 比喻句候选：排除“图像/影像/偶像/画像/像素/好像”等非比喻词
_SIMILE_RE = re.compile(r"(?<![图影偶画肖好])像|仿佛|如同|宛如|好似|犹如")

# 身体反应：部位 + 反应词，或常见固定搭配；比单字词表更少误报
_BODY_REACTION_RE = re.compile(
    r"(?:心口|胸口|喉咙|喉结|瞳孔|指尖|手心|指节|指关节|后背|后颈|头皮|胃里|太阳穴|膝盖|腿|脸|耳根)"
    r"[^，。！？!?；;\n]{0,6}(?:一紧|一沉|一颤|发紧|发凉|发冷|发烫|发热|发麻|发软|发白|冒汗|出汗|直跳|突突|痉挛|收缩|滚动|滚|僵|颤|抖)"
    r"|心跳[^，。！？!?；;\n]{0,6}|呼吸[^，。！？!?；;\n]{0,4}(?:滞|窒|乱|急|重)|"
    r"倒吸一口凉气|倒抽一口凉气|倒吸凉气|浑身一颤|打了个哆嗦|打了个寒颤|"
    r"咬紧牙关|咬住下唇|咬唇|指甲掐进|冷汗|冒冷汗|喘不过气|喘不上气"
)

# 重复时间量词：数字（阿拉伯/中文）+ 时间或次数单位
_TIME_QUANTIFIER_RE = re.compile(
    r"(?:[0-9]+|[一二两三四五六七八九十百千万]+)\s*"
    r"(?:分钟|小时|时辰|个月|秒钟|秒|天|日|周|月|年|遍|次|回|步|口)"
)

# 开头冲突信号（启发式：强冲突词，不追求覆盖所有情节冲突）
_CONFLICT_RE = re.compile(
    r"吵|骂|吼|喊|摔|砸|抢|夺|逼|质问|呵斥|冷笑|嘲笑|讥讽|拒绝|威胁|争执|争吵|动手|"
    r"巴掌|耳光|滚出去|闭嘴|凭什么|轮不到|少管|别管|不行|不准|不许|找死|脸色铁青|拍桌|瞪着|瞪了"
)

# 章末动作信号（启发式：常见肢体/位移动词）
_ACTION_RE = re.compile(
    r"走|跑|站|坐|躺|靠|推|拉|关门|关上|关掉|开门|开口|打开|推开|拉开|掀开|拿|放|转|抬|"
    r"点头|摇头|笑|叹|伸|握|捏|塞|扔|踢|踩|停|看|盯|望|吃|喝|洗|擦|穿|脱|爬|跳|冲|追|逃|躲|"
    r"抱|拍|敲|倒|递|接|夹|拧|按|摸|拽|扯|扑|跪|蹲|回头|转身|低头|抬头|起身"
)
_ENDS_WITH_DIALOGUE_RE = re.compile(r"[」”』\"]\s*[。！？!?…]*\s*$")

# deai_rules 的同一份清单，避免和 production 漂移
_TEMPLATE_PATTERN = build_template_pattern()
_FLAVOR_PATTERN = build_flavor_pattern()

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


def _compact(text: str) -> str:
    """去掉全部空白，作为字数/长度口径。"""
    return re.sub(r"\s+", "", text)


def _clean_markdown(text: str) -> str:
    """去掉会污染统计的 Markdown 标记（标题井号、引用号、粗体、代码围栏）。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    in_fence = False
    for raw in normalized.split("\n"):
        line = raw.rstrip()
        if _MARKDOWN_FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line = _MARKDOWN_HEADING_RE.sub("", line)
        line = _MARKDOWN_QUOTE_RE.sub("", line)
        line = line.replace("**", "").replace("__", "")
        lines.append(line)
    return "\n".join(lines)


def split_paragraphs(text: str) -> list[str]:
    """按换行切自然段；忽略空行与 ==== / ---- 之类的分隔线。"""
    paragraphs: list[str] = []
    for block in _PARAGRAPH_SPLIT_RE.split(text):
        para = block.strip()
        if not para or _SEPARATOR_RE.match(para):
            continue
        paragraphs.append(para)
    return paragraphs


def split_sentences(text: str) -> list[str]:
    """按中英文句末标点切句；段落内无句末标点则整段算一句。"""
    sentences: list[str] = []
    for para in split_paragraphs(text):
        start = 0
        for match in _SENTENCE_SPLIT_RE.finditer(para):
            chunk = para[start:match.start()].strip()
            if chunk:
                sentences.append(chunk)
            start = match.end()
        tail = para[start:].strip()
        if tail:
            sentences.append(tail)
    return sentences


def extract_dialogue_spans(text: str) -> list[str]:
    """提取所有引号内的对话文本（不含引号本身）。"""
    spans: list[str] = []
    for match in _DIALOGUE_RE.finditer(text):
        spans.append(next((group for group in match.groups() if group is not None), ""))
    return spans


def strip_dialogue(text: str) -> str:
    """去掉引号对话，留下叙述层，用于模板词的对话豁免统计。"""
    return _DIALOGUE_RE.sub("", text)


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: Sequence[float]) -> float:
    """总体标准差（单元素/空序列返回 0，避免 statistics.stdev 抛错）。"""
    return statistics.pstdev(values) if len(values) >= 1 else 0.0


def analyze_text(text: str) -> dict[str, Any]:
    """对一段章节文本计算全部基准指标（纯函数，无外部依赖）。"""
    cleaned = _clean_markdown(text or "")
    paragraphs = split_paragraphs(cleaned)
    sentences = split_sentences(cleaned)
    compact = _compact(cleaned)
    char_count = len(compact)

    paragraph_lens = [len(_compact(p)) for p in paragraphs]
    sentence_lens = [len(_compact(s)) for s in sentences if _compact(s)]

    dialogue_spans = extract_dialogue_spans(cleaned)
    dialogue_chars = sum(len(_compact(span)) for span in dialogue_spans)
    dialogue_paragraphs = sum(1 for p in paragraphs if _DIALOGUE_RE.search(p))

    template_count = len(_TEMPLATE_PATTERN.findall(cleaned))
    template_narration_count = len(_TEMPLATE_PATTERN.findall(strip_dialogue(cleaned)))
    flavor_count = len(_FLAVOR_PATTERN.findall(cleaned))

    simile_sentence_count = sum(1 for s in sentences if _SIMILE_RE.search(s))
    body_reaction_count = len(_BODY_REACTION_RE.findall(cleaned))

    time_units = [_compact(m) for m in _TIME_QUANTIFIER_RE.findall(cleaned)]
    repeated_times = {unit: count for unit, count in Counter(time_units).items() if count >= 2}

    duplicate_paragraphs = 0
    seen: set[str] = set()
    for para in paragraphs:
        key = _compact(para)
        if len(key) <= 6:
            continue
        if key in seen:
            duplicate_paragraphs += 1
        else:
            seen.add(key)

    head = compact[:200]
    tail = compact[-200:]
    opening_dialogue = bool(_DIALOGUE_RE.search(head))
    opening_conflict = bool(_CONFLICT_RE.search(head))
    if opening_dialogue and opening_conflict:
        opening_type = "dialogue+conflict"
    elif opening_dialogue:
        opening_type = "dialogue"
    elif opening_conflict:
        opening_type = "conflict"
    else:
        opening_type = "plain"

    last_sentence = split_sentences(tail)[-1] if tail else ""
    ending_dialogue = bool(_ENDS_WITH_DIALOGUE_RE.search(tail))
    ending_action = bool(_ACTION_RE.search(strip_dialogue(last_sentence)))
    if ending_dialogue and ending_action:
        ending_type = "dialogue+action"
    elif ending_dialogue:
        ending_type = "dialogue"
    elif ending_action:
        ending_type = "action"
    else:
        ending_type = "plain"

    base = max(char_count, 1)
    return {
        "char_count": char_count,
        "sentence_count": len(sentences),
        "paragraph_count": len(paragraphs),
        "dialogue_chars": dialogue_chars,
        "dialogue_ratio": round(dialogue_chars / base, 3),
        "dialogue_paragraph_ratio": round(dialogue_paragraphs / len(paragraphs), 3) if paragraphs else 0.0,
        "avg_sentence_len": round(_mean(sentence_lens), 2),
        "sentence_len_std": round(_std(sentence_lens), 2),
        "paragraph_len_median": round(float(statistics.median(paragraph_lens)), 1) if paragraph_lens else 0.0,
        "paragraph_len_max": max(paragraph_lens) if paragraph_lens else 0,
        "paragraph_len_std": round(_std(paragraph_lens), 2),
        "template_count": template_count,
        "template_narration_count": template_narration_count,
        "template_per_500": round(template_count * 500 / base, 2),
        "flavor_count": flavor_count,
        "flavor_per_500": round(flavor_count * 500 / base, 2),
        "simile_sentence_count": simile_sentence_count,
        "body_reaction_count": body_reaction_count,
        "body_reaction_per_500": round(body_reaction_count * 500 / base, 2),
        "repeated_time_quantifiers": repeated_times,
        "repeated_time_count": len(repeated_times),
        "duplicate_paragraph_count": duplicate_paragraphs,
        "dash_count": cleaned.count("——"),
        "opening_dialogue": opening_dialogue,
        "opening_conflict": opening_conflict,
        "opening_type": opening_type,
        "opening_hook": opening_dialogue or opening_conflict,
        "ending_dialogue": ending_dialogue,
        "ending_action": ending_action,
        "ending_type": ending_type,
        "ending_hook": ending_dialogue or ending_action,
    }


def evaluate_flags(metrics: dict[str, Any]) -> list[str]:
    """把明显偏离健康区间的指标翻译成提示码（参考，不做合格判定）。"""
    if metrics["char_count"] == 0:
        return ["empty_text"]
    flags: list[str] = []
    if metrics["dialogue_ratio"] < 0.15:
        flags.append("dialogue_low")
    elif metrics["dialogue_ratio"] > 0.70:
        flags.append("dialogue_high")
    if metrics["template_count"] > 0:
        flags.append("template_phrase")
    if metrics["template_per_500"] > 1:
        flags.append("template_dense")
    if metrics["flavor_per_500"] > 1:
        flags.append("flavor_dense")
    if metrics["duplicate_paragraph_count"] >= 2:
        flags.append("duplicate_paragraphs")
    if not metrics["opening_hook"]:
        flags.append("opening_plain")
    if not metrics["ending_hook"]:
        flags.append("ending_flat")
    return flags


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
