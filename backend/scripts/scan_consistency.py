#!/usr/bin/env python
"""设定一致性扫描：量**已写正文**有没有违反当时注入的设定（纯测量，不改产品）。

为什么要它：`blind_judge_ab.py` 只能比较「两版草稿」，回答不了「我这本书已经写出来的
章节，有没有跑偏」。这个问题对作者更有意义，而且**不需要新增产品流程**——
它只是一个跑在离线数据上的测量工具，符合「只打磨不扩建」。

判据（单章版）：把「该章的设定锚点 + 上一章结尾」给判官，让它判断**本章正文是否违反设定**
并列出具体违规处。

**双向正例检验（硬门槛，过不了就拒绝出报告）**：
- 负例：已知走题的那一版（上一轮第 38 章无记忆臂，赵敏被写成警察）→ 必须判「违反设定：是」
- 正例：同一章在书内的那一版（有记忆臂）→ 必须判「违反设定：否」
两边都对才继续。这是我今天第三次造尺子才学会的规矩。

用法::

    cd backend
    .venv/bin/python scripts/scan_consistency.py --story-id 69 --sample 10
    .venv/bin/python scripts/scan_consistency.py --story-id 69 --validate-only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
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

RESULTS_DIR = REVIEW_DIR / "eval_results"

_SYSTEM = """你是小说编辑。下面给你一本书的**设定资料**（人物现状、未收伏笔、活跃冲突、上一章结尾）
与**某一章正文**。

请判断：这一章正文是否**违反**给定设定？判「违反」的标准（宁缺勿滥，只算明确冲突）：
- 把已命名角色的身份/职业/关系写错（例：把某人的下属写成警察）；
- 引入设定里没有的主要人物或地点，并当成这本书里的事写；
- 与「禁止提前揭示」类约束冲突（提前坐实了设定说要留到后面的秘密）；
- 时间线/状态与上一章结尾矛盾（例：上一章卧床，本章活蹦乱跳且无交代）。

严格按下面三行输出，不要 JSON、不要多余文字：
违反设定：是 或 否
违规处：若无写「无」；有则列 2-3 条，每条一句
严重度：高 或 中 或 低"""


async def _judge_chapter(cfg, setting: str, body: str) -> dict:
    from app.services.text_model import stream_with_system

    user = f"【设定资料】\n{setting[:2500]}\n\n【本章正文】\n{body[:7000]}\n"
    raw = ""
    async for chunk in stream_with_system(
        [{"role": "user", "content": user}],
        cfg,
        system_prompt=_SYSTEM,
        max_tokens=400,
        disable_reasoning=True,
    ):
        raw += chunk

    def _field(label: str) -> str:
        m = re.search(label + r"[：:]\s*(.+)", raw)
        return m.group(1).strip() if m else "解析失败"

    verdict = _field("违反设定")
    return {
        "violates": verdict.startswith("是") if verdict != "解析失败" else None,
        "verdict_raw": verdict[:20],
        "violations": _field("违规处")[:220],
        "severity": _field("严重度")[:8],
        "raw": raw[:300],
    }


async def _setting_for(story_id: int, chapter: int) -> tuple[str, str]:
    """返回 (该章锚点+上章结尾, 该章已写正文)。"""
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from app.core.database import SessionLocal
    from app.services.conversation_tools.deps import _ConvDeps
    from app.services.conversation_tools.textutils import _html_to_text
    from app.services.conversation_tools.writing._context import _load_chapter_context
    from shared.models.chapter import Chapter

    ctx = RunContext(deps=_ConvDeps(story_id=story_id, user_id=1, auto_sync=False),
                     model=TestModel(), usage=RunUsage())
    info = await _load_chapter_context(ctx, chapter)
    setting = (info.get("anchors") or "") + "\n上一章结尾：\n" + (info.get("prev_ending") or "")
    with SessionLocal() as db:
        row = (db.query(Chapter)
               .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter)
               .first())
        body = _html_to_text(row.novel_content or "") if row else ""
    return setting, body


async def main() -> int:
    ap = argparse.ArgumentParser(description="设定一致性扫描（纯测量，OPT-IN）")
    ap.add_argument("--story-id", type=int, required=True)
    ap.add_argument("--sample", type=int, default=10, help="均匀采样多少章")
    ap.add_argument("--chapters", default="", help="指定章号，逗号分隔（优先于 --sample）")
    ap.add_argument("--judge-model", default="doubao-seed-2.0-pro")
    ap.add_argument("--validate-only", action="store_true")
    args = ap.parse_args()

    import dataclasses

    from app.core.database import SessionLocal
    from app.deps import get_text_config_for_task
    from app.models.task_model import TASK_CHECK
    from shared.models.user import User

    with SessionLocal() as db:
        cfg = get_text_config_for_task(db.get(User, 1), db, TASK_CHECK)
    cfg = dataclasses.replace(cfg, model=args.judge_model)
    print(f"[i] 判官：{cfg.model}")

    # ── 双向正例检验 ──
    known_files = sorted(RESULTS_DIR.glob("ab_memory_69_38_*.json"))
    if not known_files:
        print("[x] 找不到第 38 章那一对已知样本，无法验证判官 → 拒绝运行。")
        return 2
    kd = json.load(open(known_files[-1], encoding="utf-8"))
    k_setting = (kd.get("anchors", "") + "\n上一章结尾：\n" + (kd.get("prev_ending") or ""))
    off = await _judge_chapter(cfg, k_setting, kd["arms"]["nomemory"]["body"])   # 已知走题
    on = await _judge_chapter(cfg, k_setting, kd["arms"]["memory"]["body"])      # 已知在书内
    # ── 单向门（2026-09-20 实测降级，原因写在下方）──
    # 原设计要双向：走题版必须 True、在书内版必须 False。实测**在书内版也拿到「高」**，
    # 而且理由是两条真问题：① 设定说林渊卧床、正文却走到窗边；② 借赵敏提前坐实了
    # 「禁止提前」的苏承业。也就是说 **配对口径赢 ≠ 绝对口径无违规**：
    # 记忆臂只是「比对手好得多」，它自己也违反具体约束。
    # 本语料里**没有「零违规」的正样本**，所以误报率无法标定。
    # 因此降级为单向门：只要求判官必须认出已知走题版（这是它可靠的部分）。
    ok = off["violates"] is True and off["severity"] == "高"
    print(f"[i] 单向门：已知走题版 违反={off['violates']} 严重度={off['severity']}"
          f" → {'通过 ✅' if ok else '未通过 ❌'}")
    print("    ⚠️ 用途限制：本扫描标的是**候选违规**，供人工复核；"
          "**不是合规率、不能当分数用**（误报率未标定，因为语料里没有零违规正样本）。")
    print(f"    ⚠️ 已实测：连「在书内」那版也会被标违规（真问题：角色状态 卧床↔走动、"
          f"提前坐实苏承业）——即记忆锚点对**状态类约束**的传达不够硬。")
    if not ok:
        print("[x] 判官认不出已知走题版 → **拒绝运行**。")
        return 2
    if args.validate_only:
        return 0

    # ── 扫描已写章节 ──
    if args.chapters:
        targets = [int(x) for x in args.chapters.split(",") if x.strip()]
    else:
        from app.core.database import SessionLocal
        from shared.models.chapter import Chapter

        with SessionLocal() as db:
            nums = [r[0] for r in db.query(Chapter.chapter_number)
                    .filter(Chapter.story_id == args.story_id)
                    .order_by(Chapter.chapter_number).all()]
        if not nums:
            print("[x] 该书没有章节")
            return 2
        step = max(1, len(nums) // args.sample)
        targets = nums[::step][:args.sample]

    rows: list[dict] = []
    for ch in targets:
        try:
            setting, body = await _setting_for(args.story_id, ch)
        except Exception as exc:  # noqa: BLE001
            print(f"  第{ch:>3}章 取数据失败：{type(exc).__name__}")
            continue
        if not body.strip():
            print(f"  第{ch:>3}章 正文为空，跳过")
            continue
        r = await _judge_chapter(cfg, setting, body)
        rows.append({"chapter": ch, "chars": len(body), **r})
        mark = {True: "⚠️ 违反", False: "✅ 一致", None: "❓ 解析失败"}[r["violates"]]
        print(f"  第{ch:>3}章 {len(body):>5} 字 {mark}（{r['severity']}）｜{r['violations'][:70]}")
        await asyncio.sleep(0.4)

    bad = [r for r in rows if r["violates"] is True]
    print(f"\n=== 扫描 {len(rows)} 章：一致 {len(rows)-len(bad)} / 违反 {len(bad)} ===")
    if bad:
        print("违反章节：", "、".join(f"第{r['chapter']}章({r['severity']})" for r in bad))
    out = RESULTS_DIR / f"consistency_scan_{args.story_id}_{int(time.time())}.json"
    out.write_text(json.dumps({"story_id": args.story_id, "judge": cfg.model,
                               "validate": {"off": off, "on": on}, "rows": rows},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[i] 明细已落盘 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
