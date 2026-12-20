#!/usr/bin/env python
"""记忆层 A/B：同一章、同模型，只差「注入不注入记忆锚点」（OPT-IN —— 真实调用 LLM）。

要回答的问题（整个产品的核心赌注，从来没人测过）：
    **那套记忆/一致性机器，到底有没有让写出来的章节更好？**

设计（单变量，其它全一样）：
    Arm M（有记忆）：anchors = 真实链路那一整包（蓝图+图谱 65% / 圣经 20% / 材料 15%）
    Arm N（无记忆）：anchors = ""
    两臂都保留：章名、大纲概要、文风、上一章结尾、目标字数、模式规则
    两臂都关掉：节拍卡（beats）、写后质量门（run_quality_gate=False）
      —— 节拍卡与质量门各自都是独立机制，混进来就说不清是谁的功劳。

判据（先定后跑，避免看完了再找理由）：
    客观三项（脚本自动算，无需人判）：
      ① 违反「禁止提前揭示」的次数（蓝图里那几条硬约束的关键词共现）
      ② 用泛称替代已命名角色的次数（女孩/男人/老人/女人…）
      ③ 未收伏笔的触及数（4 条 open 伏笔里，正文提到了几条）
    主观两项（先看数据再看文本）：人物状态是否与锚点一致、关系有没有写错。

**不落库**：只调 stream_chapter_body，不碰 chapters 表。
产物落 `analysis_engine/data/review/eval_results/`（已 gitignore）。

用法::

    cd backend
    .venv/bin/python scripts/ab_memory_chapter.py --story-id 69 --chapter 36          # dry-run
    .venv/bin/python scripts/ab_memory_chapter.py --story-id 69 --chapter 36 --run    # 真跑两臂
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "analysis_engine"))
sys.path.insert(0, str(BACKEND_DIR / "scripts"))

from eval_extraction_golden import REVIEW_DIR, ensure_analysis_engine_importable  # noqa: E402

ensure_analysis_engine_importable()

from pydantic_ai import RunContext  # noqa: E402

from app.services.conversation_tools.deps import _ConvDeps  # noqa: E402
from app.services.conversation_tools.writing._context import _load_chapter_context  # noqa: E402

# 泛称（对应锚点里那句「禁止用女孩/男人/老人等泛称替代已命名角色」）
_GENERIC = ("女孩", "女人", "男人", "老人", "老太太", "中年男子", "年轻女子", "那人", "此人", "对方", "众人都")


def _ctx(story_id: int) -> RunContext[_ConvDeps]:
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    return RunContext(
        deps=_ConvDeps(story_id=story_id, user_id=1, auto_sync=False),
        model=TestModel(),
        usage=RunUsage(),
    )


# ⚠️⚠️ 下面 _drift_score 系列**未通过已知正例检验，不要引用它的数字**（2026-09-20）：
#   拿已知跑题样本（上一轮第 38 章无记忆臂，正文含「林警官」×5）测它 → 0 命中。
#   两个原因：① 动词表混了单字「说/道/问/看」，贪婪回退后捕获到「渊没再追」这类垃圾；
#   ② 「林警官」只出现在对话引号里当称呼，不紧挨说话动词 → 原理上抓不到。
#   保留在此为记录失败，不是因为它能用。要修得先解决「怎么确定性认出人名」这个真问题。
KNOWN: tuple[set[str], set[str]] = (set(), set())   # 主流程加载一次（人名, 地点）

def _count_terms(text: str, terms) -> dict[str, int]:
    return {t: text.count(t) for t in terms if text.count(t)}


async def _load_blueprint(story_id: int) -> dict:
    from app.core.database import SessionLocal
    from app.services import blueprint_service

    with SessionLocal() as db:
        return blueprint_service.get_story_blueprint(db, story_id) or {}


def _lines_from_anchor(anchors: str, prefix: str) -> list[str]:
    """从**锚点文本本身**取约束条目。

    为什么不用蓝图结构取：锚点是写手真正拿到的东西（含配额裁剪后的结果），
    而且「禁止提前揭示」这几条本来就只在锚点里以行形式出现。
    """
    out = []
    for line in (anchors or "").split("\n"):
        line = line.strip()
        if line.startswith(prefix):
            out.append(line[len(prefix):].lstrip("：: ").strip())
    return out


def _foreshadow_titles(anchors: str) -> list[str]:
    """未收伏笔那一行里用「」并列了多条 → 逐条拆出来。"""
    out: list[str] = []
    for line in _lines_from_anchor(anchors, "- 未收伏笔"):
        out.extend(re.findall(r"「(.+?)」", line))
    return out


def _roster_from_anchor(anchors: str) -> list[str]:
    """锚点里那行「角色规范名（…）：A、B、C」→ 规范名清单。"""
    for line in (anchors or "").split("\n"):
        if "角色规范名" in line and "：" in line:
            names = [n.strip() for n in re.split(r"[、,，]", line.split("：", 1)[1])]
            names = [n for n in names if 2 <= len(n) <= 6]
            # 「秘书」是「何秘书」的尾巴，去掉被包含的短名
            return [n for n in names if not any(n != o and n in o for o in names)]
    return []


def _reveal_keywords(constraint: str, roster: list[str]) -> tuple[list[str], list[str]]:
    """把一条「不得提前…」拆成 (实体名, 揭示关键词)。

    例：`不得提前坐实苏承业=下毒者/压报告者（第二篇末才坐实）`
        → 实体 [苏承业]，关键词 [下毒者, 压报告者, 第二篇末才坐实]
    """
    entities = [n for n in roster if n in constraint]
    rest = constraint
    for n in entities:
        rest = rest.replace(n, " ")
    # 按分隔符切开，取长度 ≥3 的片段作关键词；括号内整段也收
    parts = [p.strip() for p in re.split(r"[=/、，,]|\(|\)|（|）", rest)]
    kws = [p for p in parts if len(p) >= 3 and "禁止" not in p and "不得" not in p]
    return entities, kws


def _blueprint_open_foreshadows(bp: dict) -> list[str]:
    out: list[str] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, str) and ("伏笔" in str(k) or "伏笔" in v[:30]):
                    out.append(v[:80])
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(bp)
    return out


async def _write_one(cfg, info: dict, title: str, summary: str, anchors: str) -> dict:
    from app.services.chapter_writer import stream_chapter_body
    from app.services.mode_rules import get_mode_rules, is_literary_platform

    t0 = time.time()
    chunks: list[str] = []
    body = await stream_chapter_body(
        cfg,
        chapter_title=title,
        chapter_summary=summary,
        style_note=info.get("style_note", ""),
        style_profile=info.get("style_profile", ""),
        style_layer=info.get("style_layer", ""),
        prev_ending=info.get("prev_ending", ""),
        guidance="",
        genre=info.get("genre", ""),
        audience=info.get("audience", ""),
        anchors=anchors,
        beats="",                       # 两臂都不用节拍卡：单变量
        is_first_chapter=False,
        mode_rules=get_mode_rules(info.get("platform", "")),
        literary=is_literary_platform(info.get("platform", "")),
        target_words=3000,
        on_chunk=chunks.append,
        run_quality_gate=False,         # 两臂都不跑质量门：单变量
    )
    return {"body": (body or "").strip(), "elapsed": round(time.time() - t0, 1)}


def _score(body: str, forbidden: list[str], foreshadows: list[str], roster: list[str]) -> dict:
    from app.services.chapter_quality import check_chapter_quality

    paras = [p.strip() for p in body.split("\n") if p.strip()]

    # ① 违反「禁止提前揭示」（段落级：同段里既点名该角色、又说出该秘密）
    violations: list[str] = []
    for f in forbidden:
        entities, kws = _reveal_keywords(f, roster)
        for p in paras:
            if entities and not any(n in p for n in entities):
                continue
            hit = [k for k in kws if k in p]
            if hit:
                violations.append(f"{f[:36]} ← 第{paras.index(p)+1}段命中 {hit}")

    # ② 泛称替代已命名角色
    generic = _count_terms(body, _GENERIC)

    # ③ 未收伏笔触及：伏笔条目里的「标题」（第 N 章埋下）是否被正文触及
    touched = [t[:12] for t in foreshadows if t[:6] in body]

    drift = _drift_score(body, KNOWN[0]) if KNOWN[0] else {}
    _m, failures = check_chapter_quality(body, hero="林渊", target=3000)
    return {
        "chars": len(body),
        "paragraphs": len(paras),
        "forbidden_violations": violations,
        "generic_terms": generic,
        "foreshadows_touched": touched,
        "mech_failures": failures,
        **drift,
    }


async def main() -> int:
    ap = argparse.ArgumentParser(description="记忆层 A/B（OPT-IN，真实调用 LLM）")
    ap.add_argument("--story-id", type=int, required=True)
    ap.add_argument("--chapter", type=int, required=True)
    ap.add_argument("--run", action="store_true", help="真实调用 LLM（缺省 dry-run）")
    args = ap.parse_args()

    from app.core.database import SessionLocal
    from app.deps import get_text_config_for_task
    from shared.models.user import User
    from app.models.task_model import TASK_WRITE

    ctx = _ctx(args.story_id)
    info = await _load_chapter_context(ctx, args.chapter)
    title = info.get("title") or f"第{args.chapter}章"
    summary = info.get("summary") or ""
    anchors = info.get("anchors") or ""
    if not summary:
        print("[x] 蓝图里取不到本章概要，无法对照（先确认该章在大纲里）")
        return 2

    global KNOWN
    KNOWN = await _known_entities(args.story_id)
    print(f"[i] 白名单：本书图谱人名 {len(KNOWN[0])} 个 / 地点 {len(KNOWN[1])} 个")
    forbidden = _lines_from_anchor(anchors, "- 禁止提前")
    foreshadows = _foreshadow_titles(anchors)
    roster = _roster_from_anchor(anchors)

    print(f"[i] 第 {args.chapter} 章《{title}》")
    print(f"[i] 概要：{summary[:120]}")
    print(f"[i] 记忆锚点：{len(anchors)} 字符")
    print(f"[i] 上一章结尾：{len(info.get('prev_ending') or '')} 字符")
    print(f"[i] 锚点里的「禁止提前」约束：{len(forbidden)} 条 —— {' / '.join(f[:30] for f in forbidden)}")
    print(f"[i] 锚点里的未收伏笔：{len(foreshadows)} 条")
    print(f"[i] 锚点里的规范名：{'、'.join(roster)}")
    if not args.run:
        print("\n[i] dry-run：以上是两臂唯一的差异（Arm M 有 anchors，Arm N 为空）。加 --run 真跑。")
        return 0

    # 走真实链路：正文写作槽位的配置（未配置该槽位时自动回退激活端点）
    with SessionLocal() as db:
        user = db.get(User, 1)
        cfg = get_text_config_for_task(user, db, TASK_WRITE)
    print(f"[i] 模型：{cfg.model} @ {cfg.base_url}")

    result: dict = {"story_id": args.story_id, "chapter": args.chapter, "title": title,
                    "summary": summary, "anchors": anchors, "forbidden": forbidden,
                    "foreshadows": foreshadows, "roster": roster, "arms": {}}
    for arm, anc in (("memory", anchors), ("nomemory", "")):
        print(f"\n=== 跑 {arm} 臂（anchors={len(anc)} 字符）… ===", flush=True)
        r = await _write_one(cfg, info, title, summary, anc)
        r["score"] = _score(r["body"], forbidden, foreshadows, roster)
        result["arms"][arm] = r
        s = r["score"]
        print(f"  {s['chars']} 字 / {r['elapsed']}s | 违反禁止提前 {len(s['forbidden_violations'])} | "
              f"泛称 {sum(s['generic_terms'].values())} | 触及伏笔 {len(s['foreshadows_touched'])} | "
              f"机械失败 {len(s['mech_failures'])}")

    out_dir = REVIEW_DIR / "eval_results"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"ab_memory_{args.story_id}_{args.chapter}_{int(time.time())}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[i] 两臂全文与打分已落盘 {path}")

    print("\n===== 对照表 =====")
    # 新判据（未登记说话人率）：不可被章节标题满足，见文件末尾预登记的 6 条失败模式
    cols = ["chars", "paragraphs", "forbidden_violations", "generic_terms",
            "foreshadows_touched", "mech_failures", "speakers_total", "unknown_rate"]
    print(f"{'指标':<24} {'有记忆':>10} {'无记忆':>10}")
    for c in cols:
        a = result["arms"]["memory"]["score"][c]
        b = result["arms"]["nomemory"]["score"][c]
        fa = sum(a.values()) if isinstance(a, dict) else (len(a) if isinstance(a, list) else a)
        fb = sum(b.values()) if isinstance(b, dict) else (len(b) if isinstance(b, list) else b)
        print(f"{c:<24} {fa:>10} {fb:>10}")
    return 0


# ── 新判据：设定违背率 / 出书率（2026-09-20 换尺子）─────────────────────
#
# 为什么换：旧判据「伏笔标题前 6 字是否出现在正文」能被**章节题目本身满足**
# （第 36/37 章的概要就在讲「地下三层」，无记忆臂照样写），对抗审查已证伪。
#
# 新判据 = **未登记说话人率**：正文里说话/行动的人名中，有多少是**这本书的事实图谱里
# 从头到尾没出现过**的。它满足三条要求：
#   1) 章节标题与概要给不出「说话人」，所以**不可能被题目满足**；
#   2) 确定性可算（正则 + 白名单），不需要 LLM 判官；
#   3) 正对作者的真实感受——「写着写着跑偏了、像另一本书」。
#
# ── 先写失败模式（预登记，免得看到数字再找理由）──
# F1 白名单不全 → 真实但未登记的角色会被误计。缓解：只报「出现≥3 次的说话人」，
#    并同时给绝对数与人名清单，让人能自己看是不是误报。
# F2 说话动词枚举有限 → **漏报**（低估违背率）。所以任何结论都要写明「这是下限」。
# F3 概要里出现的人名/地点会诱导两臂复述 → 两臂都拿到概要，**不构成偏袒**。
# F4 无 prev_ending 时会写出「另一本书」（第 38 章实测）→ 必须**分组**：
#    有 prev_ending（重写已写章）vs 无 prev_ending（写未来章），否则分不清是谁的功劳。
# F5 n 小 → 只报方向与区间，不报点估计；这把尺子解决「不可被题目满足」，
#    不解决「样本量」。n=6~8 仍不足以定论。
# F6 我仍在解释数字（非盲读）→ 数字本身是确定性的，但「要谁赢」的解释要留余地。

_SPEECH_MARKERS = ("说道", "说", "道", "问道", "问", "笑道", "沉声", "低声", "开口",
                   "看着", "看向", "点头", "摇头", "皱眉", "叹了口气")
_STOP = {"这时", "那人", "此人", "对方", "众人", "大家", "有人", "旁边", "身后", "心里",
         "他们", "她们", "我们", "自己", "一面", "两人", "三人", "忽然", "随后", "接着"}


async def _known_entities(story_id: int) -> tuple[set[str], set[str]]:
    """这本书事实图谱里的全部人名与地点名（白名单）。"""
    import json as _json

    from sqlalchemy import text as _text

    from src.db.database import async_session

    names: set[str] = set()
    locs: set[str] = set()

    async def _load() -> None:
        async with async_session() as s:
            rows = (await s.execute(_text(
                "select f.fact_json from analyzer_chapter_facts f "
                "join analyzer_chapters c on c.id=f.chapter_id where c.novel_id=:n"
            ), {"n": str(story_id)})).all()
        for (fj,) in rows:
            d = _json.loads(fj) if isinstance(fj, str) else fj
            for ch in (d.get("characters") or []):
                nm = (ch.get("name") or "").strip()
                if nm:
                    names.add(nm)
                    for a in (ch.get("aliases") or []):
                        if isinstance(a, str) and a.strip():
                            names.add(a.strip())
            for lo in (d.get("locations") or []):
                nm = (lo.get("name") or "").strip()
                if nm:
                    locs.add(nm)

    await _load()
    return names, locs


def _speakers(body: str) -> dict[str, int]:
    """正文里的「说话人」候选：靠近说话/行动动词的 2~4 字串。"""
    counts: dict[str, int] = {}
    for m in re.finditer(r"([\u4e00-\u9fa5]{2,4})(?=" + "|".join(_SPEECH_MARKERS) + ")", body):
        nm = m.group(1)
        if nm in _STOP:
            continue
        counts[nm] = counts.get(nm, 0) + 1
    return counts


def _drift_score(body: str, known: set[str], min_mentions: int = 3) -> dict:
    """未登记说话人率 —— 主要说话人里有多少不在本书图谱里。"""
    sp = _speakers(body)
    major = {k: v for k, v in sp.items() if v >= min_mentions}
    unknown = {k: v for k, v in major.items() if k not in known}
    total = sum(major.values())
    return {
        "speakers_total": total,
        "unknown_speakers": unknown,
        "unknown_rate": round(sum(unknown.values()) / total, 3) if total else 0.0,
    }


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
