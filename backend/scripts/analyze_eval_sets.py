"""已保存评测结果的离线复算（**不调 LLM、不花钱**）。

为什么需要它
------------
`eval_extraction_golden.py` 只输出一个 strict 口径的 P/R。实测发现这个数在
**低分章上不能直接读成「抽取能力差」**——错项里有很大一部分是同一实体的
不同写法/不同粒度（标注写 `史老太君`、抽取写 `贾母`；标注写 `王夫人正房`、
抽取写 `王夫人房中`）。同一个实体既算漏抽又算多抽，把 P/R 双向压低。

更关键的一点（2026-09-20 查证）：`{book}_spot_check.json` 的 characters/locations
**不是人工从原文抄出来的真值** —— 它是 v0.70 引擎的输出，人工只回填了
`extraction_quality`（good/acceptable/poor）和一句 `_note`（如「人物23/25在原文」
是在**核对引擎输出**，不是补漏）。所以 strict P/R 度量的是
「**与 v0.70 引擎输出的一致度**」，其中包含 v0.70 自己的命名习惯
（`史老太君`、`梨香院·夹道`、`贾家（宁国府、荣国府）`）与它自己没过滤干净的泛称
（`原告`、`贾宅族中子侄` —— 而项目自己的《标注指南》第 3 节把这些泛称明确列为**要过滤的 bug**）。

本脚本做三件事：
1. 用同一批抽取结果，换口径重算指标（strict / entity / 变体容忍 / 剔泛称）；
2. 把每个错项归类，让「能力问题」和「口径问题」分开看；
3. 可选：把每个多抽项在**原文里的上下文**打印出来，暴露「引文内被当成场景地点」这类真错。

用法::

    .venv/bin/python scripts/analyze_eval_sets.py \
        analysis_engine/data/review/eval_results/honglou_None_1789824975.json \
        --novel-id ef7c2104-6d5a-4cb3-b847-616f90cf88ec
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
ENGINE_DIR = BACKEND_DIR / "analysis_engine"
REVIEW_DIR = ENGINE_DIR / "data" / "review"

# ── 泛称/描述性指称标记 ─────────────────────────────────────────────
# 项目《标注指南》§3 明确把泛称混入列为要过滤的 bug（"别名泛称黑名单"），
# 所以标注集里出现这些词本身就是标注缺陷，不能拿它压抽取。
_GENERIC_MARKERS = (
    "原告", "被告", "子侄", "干妈", "家的", "女人", "姐妹", "公子", "财主",
    "衙内", "财主", "大姐姐", "宝姐姐", "妹妹", "哥哥", "姐姐", "姑爷",
    "和尚", "道士", "丫头", "婆子", "媳妇", "老爷", "太太", "夫人",
)


def _norm(items) -> set[str]:
    return {str(x).strip() for x in (items or []) if x and str(x).strip()}


def _name_of(item) -> str:
    """抽取结果里的人物/地点可能带副字段，取名字。"""
    if isinstance(item, dict):
        return str(item.get("name") or "").strip()
    return str(item).strip()


# ── 别名（只用人工标注的 alias_groups，不引系统自己的别名表）──────────
def _alias_groups(book: str) -> list[list[str]]:
    path = REVIEW_DIR / f"{book}_aliases.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[list[str]] = []
    for g in data.get("alias_groups") or []:
        canon = str(g.get("canonical_name") or "").strip()
        if not canon:
            continue
        out.append([canon] + [str(a).strip() for a in (g.get("system_aliases") or []) if a])
    return out


def _alias_siblings(name: str, groups: list[list[str]]) -> set[str]:
    for g in groups:
        if name in g:
            return set(g)
    return set()


def _lcs_len(a: str, b: str) -> int:
    """最长公共子串长度（名字都很短，O(n*m) 足够）。"""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def _is_variant(a: str, b: str) -> bool:
    """同一实体的书写/粒度变体：包含关系，或共享 ≥2 字的公共子串。

    2 字阈值是刻意的保守选择：`王夫人正房` vs `王夫人房中`（公共子串 王夫人）、
    `贾母上房` vs `贾母住处`（公共子串 贾母）都命中；而 `贾政` vs `贾赦` 只有 1 字公共
    子串，不命中——避免把「同姓不同人」也算成变体。
    """
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    return _lcs_len(a, b) >= 2


def _is_generic(name: str) -> bool:
    return any(m in name for m in _GENERIC_MARKERS)


def _classify_miss(name: str, got: set[str], groups: list[list[str]]) -> str:
    if got & _alias_siblings(name, groups):
        return "别名"
    if any(_is_variant(name, r) for r in got):
        return "粒度变体"
    if _is_generic(name):
        return "泛称"
    return "真漏"


def _classify_extra(name: str, gold: set[str], groups: list[list[str]]) -> str:
    if gold & _alias_siblings(name, groups):
        return "别名"
    if any(_is_variant(name, g) for g in gold):
        return "粒度变体"
    return "真错"


def _pr(got: set[str], gold: set[str]) -> tuple[float, float]:
    tp = got & gold
    p = len(tp) / len(got) if got else 0.0
    r = len(tp) / len(gold) if gold else 0.0
    return round(p, 3), round(r, 3)


def _canon(items: set[str], groups: list[list[str]]) -> set[str]:
    """别名归一：命中任一别名组就换成该组的 canonical（取组内第一个）。"""
    out: set[str] = set()
    for n in items:
        sib = _alias_siblings(n, groups)
        out.add(sorted(sib)[0] if sib else n)
    return out


def _loose_pair(got: set[str], gold: set[str]) -> tuple[set[str], set[str]]:
    """变体容忍口径：把「互相构成变体」的名字并成一个连通分量，两侧都投影到分量代表。

    不能用「就地对齐到对方的名字」——那样两边的投影目标不同（gold 侧投到 got 的名字、
    got 侧投到 gold 的名字），同一对反而比不出相等。连通分量是唯一自洽的做法。
    """
    parent: dict[str, str] = {n: n for n in got | gold}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    pool = sorted(got | gold)
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            if _is_variant(a, b):
                union(a, b)
    return {find(n) for n in got}, {find(n) for n in gold}


def _drop_generic(items: set[str]) -> set[str]:
    return {n for n in items if not _is_generic(n)}


# ── 可选：原文上下文，用于识别「引文内被当成场景地点」───────────────
_QUOTE_PAIRS = (("「", "」"), ("“", "”"), ("‘", "’"), ("《", "》"), ("（", "）"))


def _quote_spans(text: str) -> list[tuple[int, int]]:
    """返回所有引号/书名号区间的 [start, end)，逐个字符扫描维护深度。"""
    spans, stack = [], []
    for i, ch in enumerate(text):
        for op, cl in _QUOTE_PAIRS:
            if ch == op:
                stack.append(i)
            elif ch == cl and stack:
                spans.append((stack.pop(), i))
    return spans


def _occurrences(text: str, name: str, limit: int = 4) -> list[int]:
    out, i = [], 0
    while len(out) < limit:
        i = text.find(name, i)
        if i < 0:
            break
        out.append(i)
        i += len(name)
    return out


def _line_indented(text: str, idx: int) -> bool:
    """该位置所在行是否**缩进**。

    这套语料里正文段落顶格、诗词/谚语/判词块统一缩进（如第 4 章护官符
    "⏎⏎    阿房宫，三百里…"）。所以「名字只出现在缩进行」是个可靠的
    「这名字来自引文块，不是叙事场景地点」的机械信号。
    """
    line_start = text.rfind("\n", 0, idx) + 1
    return text[line_start: idx].strip() == "" and text[line_start: idx] != ""


def _verse_only(text: str, name: str) -> bool:
    idxs = _occurrences(text, name, limit=20)
    return bool(idxs) and all(_line_indented(text, i) for i in idxs)


def _longest_in_text(text: str, name: str) -> str:
    """该名字在原文里能找到的**最长子串**（≥2 字）。

    用来区分两种「原文里没有这个名字」：
    - 找得到子串 → 归一化补全（原文写 `宁府`、抽取写 `宁国府`），不是幻觉；
    - 找不到 → 抽取自造的写法（`庄户人家` vs 原文 `庄农人家`）或纯幻觉。
    """
    best = ""
    for i in range(len(name)):
        for j in range(len(name), i + 1, -1):
            if j - i > len(best) and name[i:j] in text:
                best = name[i:j]
    return best if len(best) >= 2 else ""


def _quoted_contexts(text: str, name: str) -> tuple[list[str], bool]:
    """该名在原文中每次出现的 ±12 字上下文；并判断出现位置是否**整体落在引号内**。"""
    idxs = _occurrences(text, name)
    if not idxs:
        return [], False
    spans = _quote_spans(text)
    ctx, all_q = [], True
    for i in idxs:
        ctx.append(text[max(0, i - 12): i + len(name) + 12].replace("\n", "⏎"))
        if not any(s <= i and i + len(name) <= e for s, e in spans):
            all_q = False
    return ctx, all_q


async def _load_chapter_texts(novel_id: str, chapters: list[int]) -> dict[int, str]:
    os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/lazilynovel")
    sys.path.insert(0, str(ENGINE_DIR))
    sys.path.insert(0, str(BACKEND_DIR))
    import app.models  # noqa: F401  注册 ORM，否则引擎的 chapter_store 找不到模型
    from src.db import chapter_store

    out: dict[int, str] = {}
    for n in chapters:
        try:
            d = await chapter_store.get_chapter_content(novel_id, n)
        except Exception as e:  # noqa: BLE001
            print(f"[!] 第 {n} 章正文读取失败：{e}")
            continue
        if d:
            out[n] = d.get("novel_content") or d.get("content") or ""
    return out


def _analyze(result: dict, groups: list[list[str]], texts: dict[int, str]) -> dict:
    per_chapter, agg = [], {"strict": [], "entity": [], "loose": [], "no_generic": []}
    for r in result.get("results") or []:
        if r.get("skipped"):
            continue
        ch = r["chapter"]
        got_c, got_l = _norm([_name_of(x) for x in (r["raw"].get("characters") or [])]), _norm(
            [_name_of(x) for x in (r["raw"].get("locations") or [])]
        )
        row = {"chapter": ch, "characters": {}, "locations": {}}
        for kind, got, field in (("characters", got_c, "characters"), ("locations", got_l, "locations")):
            block = r.get(field) or {}
            gold = _norm(block.get("missing", [])) | (got & set()) | set()
            # 重新拼出 gold：评测脚本只存了 missing/extra，gold = (got - extra) ∪ missing
            extra = _norm(block.get("extra", []))
            gold = (got - extra) | _norm(block.get("missing", []))
            views = {
                "strict": _pr(got, gold),
                "entity": _pr(_canon(got, groups), _canon(gold, groups)),
                "loose": _pr(*_loose_pair(got, gold)),
                "no_generic": _pr(_drop_generic(got), _drop_generic(gold)),
            }
            miss = sorted(gold - got)
            ext = sorted(got - gold)
            detail = {
                "n_gold": len(gold),
                "n_got": len(got),
                "metrics": views,
                "miss": {m: _classify_miss(m, got, groups) for m in miss},
                "extra": {e: _classify_extra(e, gold, groups) for e in ext},
            }
            # 原文上下文只对「多抽」打，用来分辨文学典故/引文
            text = texts.get(ch)
            if text:
                ec: dict[str, dict] = {}
                for e in ext:
                    ctx, all_q = _quoted_contexts(text, e)
                    if ctx:
                        ec[e] = {
                            "ctx": ctx,
                            "quoted": all_q,
                            "verse_only": _verse_only(text, e),
                            "nearest": _longest_in_text(text, e),
                        }
                detail["extra_context"] = ec
                mc: dict[str, dict] = {}
                for m in miss:
                    ctx, _ = _quoted_contexts(text, m)
                    if ctx:
                        mc[m] = {"ctx": ctx}
                detail["miss_context"] = mc
            row[kind] = detail
            for k, v in views.items():
                agg[k].append((field, v))
        per_chapter.append(row)
    summary = {
        k: {
            "char_p": round(sum(v[1][0] for v in vs if v[0] == "characters") / max(1, sum(1 for v in vs if v[0] == "characters")), 3),
            "char_r": round(sum(v[1][1] for v in vs if v[0] == "characters") / max(1, sum(1 for v in vs if v[0] == "characters")), 3),
            "loc_p": round(sum(v[1][0] for v in vs if v[0] == "locations") / max(1, sum(1 for v in vs if v[0] == "locations")), 3),
            "loc_r": round(sum(v[1][1] for v in vs if v[0] == "locations") / max(1, sum(1 for v in vs if v[0] == "locations")), 3),
        }
        for k, vs in agg.items()
    }
    return {"summary": summary, "chapters": per_chapter}


def _report(analysis: dict, texts: dict[int, str]) -> None:
    print("\n=== 四种口径的聚合指标（5 章均值）===")
    print(f"{'口径':<12} {'人物P':>7} {'人物R':>7} {'地点P':>7} {'地点R':>7}")
    label = {
        "strict": "strict(原始)",
        "entity": "人工标注别名归一",
        "loose": "变体容忍(含粒度)",
        "no_generic": "剔泛称后",
    }
    for k, v in analysis["summary"].items():
        print(f"{label[k]:<12} {v['char_p']:>7.3f} {v['char_r']:>7.3f} {v['loc_p']:>7.3f} {v['loc_r']:>7.3f}")

    print("\n=== 错项归类 ===")
    for field in ("characters", "locations"):
        print(f"-- {field}")
        for row in analysis["chapters"]:
            d = row[field]
            ms = {}
            for name, cat in d["miss"].items():
                ms[cat] = ms.get(cat, 0) + 1
            es = {}
            for name, cat in d["extra"].items():
                es[cat] = es.get(cat, 0) + 1
            print(f"   第{row['chapter']:>3}章 漏{len(d['miss'])}{ms}  多{len(d['extra'])}{es}")
        # 汇总明细
        allm: dict[str, list[str]] = {}
        alle: dict[str, list[str]] = {}
        for row in analysis["chapters"]:
            for n, c in row[field]["miss"].items():
                allm.setdefault(c, []).append(f"ch{row['chapter']}:{n}")
            for n, c in row[field]["extra"].items():
                alle.setdefault(c, []).append(f"ch{row['chapter']}:{n}")
        for c in ("别名", "粒度变体", "泛称", "真漏"):
            if allm.get(c):
                print(f"   漏/{c}({len(allm[c])}): {' '.join(allm[c])}")
        for c in ("别名", "粒度变体", "真错"):
            if alle.get(c):
                print(f"   多/{c}({len(alle[c])}): {' '.join(alle[c])}")

    # 引文块内 / 原文无此名 —— 两类「多抽」里的真错
    verse, absent = [], []
    for row in analysis["chapters"]:
        for name, info in (row["locations"].get("extra_context") or {}).items():
            if info.get("verse_only"):
                verse.append((row["chapter"], name, info["ctx"][0] if info["ctx"] else ""))
        for name in row["locations"]["extra"]:
            if name not in (row["locations"].get("extra_context") or {}):
                absent.append((row["chapter"], name))
    if verse:
        print("\n=== 多抽地点中「只出现在缩进行的」（疑诗词/谚语/判词块，非场景地点）===")
        for ch, name, ctx in verse:
            print(f"   ch{ch} {name}: …{ctx}…")
    if absent:
        print("\n=== 多抽地点中「原文里找不到这个名字」的 ===")
        print("   （文本取自本章原文；📝=原文另有写法(归一化补全)，❓=原文找不到，疑自造/幻觉）")
        for c, n in absent:
            text = texts.get(c)
            if not text:
                print(f"   ch{c} {n}  （缺原文，无法核对）")
                continue
            nearest = _longest_in_text(text, n)
            print(f"   ch{c} {n}  " + (f"📝原文作「{nearest}」" if nearest else "❓原文找不到"))


async def main() -> int:
    ap = argparse.ArgumentParser(description="已保存评测结果的离线复算（不调 LLM）")
    ap.add_argument("result", help="eval_results/*.json 路径")
    ap.add_argument("--novel-id", help="引擎侧 novel id（提供则拉原文做引文上下文判断）")
    ap.add_argument("--out", help="分析结果输出路径（默认 <result>.analysis.json）")
    args = ap.parse_args()

    path = Path(args.result)
    result = json.loads(path.read_text(encoding="utf-8"))
    book = result.get("book") or "honglou"
    groups = _alias_groups(book)
    print(f"[i] {book}：人工标注别名组 {len(groups)} 个（全部为人物）")

    texts: dict[int, str] = {}
    if args.novel_id:
        chapters = [r["chapter"] for r in result.get("results") or [] if not r.get("skipped")]
        texts = await _load_chapter_texts(args.novel_id, chapters)
        print(f"[i] 已取原文 {len(texts)} 章（用于引文上下文判断）")

    analysis = _analyze(result, groups, texts)
    _report(analysis, texts)
    out = Path(args.out) if args.out else path.with_suffix(".analysis.json")
    out.write_text(json.dumps({"result_file": path.name, **analysis}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[i] 明细已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
