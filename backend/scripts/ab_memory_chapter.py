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

    _m, failures = check_chapter_quality(body, hero="林渊", target=3000)
    return {
        "chars": len(body),
        "paragraphs": len(paras),
        "forbidden_violations": violations,
        "generic_terms": generic,
        "foreshadows_touched": touched,
        "mech_failures": failures,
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
    cols = ["chars", "paragraphs", "forbidden_violations", "generic_terms",
            "foreshadows_touched", "mech_failures"]
    print(f"{'指标':<24} {'有记忆':>10} {'无记忆':>10}")
    for c in cols:
        a = result["arms"]["memory"]["score"][c]
        b = result["arms"]["nomemory"]["score"][c]
        fa = sum(a.values()) if isinstance(a, dict) else (len(a) if isinstance(a, list) else a)
        fb = sum(b.values()) if isinstance(b, dict) else (len(b) if isinstance(b, list) else b)
        print(f"{c:<24} {fa:>10} {fb:>10}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
