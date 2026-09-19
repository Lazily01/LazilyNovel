#!/usr/bin/env python
"""记忆层 A/B 的**盲判**评估（OPT-IN —— 真实调用 LLM）。

为什么需要它：§50 的结论是「脚本正则做不出可信的尺子」——
我造的三把尺子（伏笔推进率 / 设定违背率 / 未登记说话人率）全坏了，第三把连已知走题样本都认不出。
本脚本换一条路：**让 LLM 做盲判官**（不告诉它哪一版是哪个臂），并**强制先过正例检验**。

设计要点（针对 §50 预登记的失败模式）：
- **盲**：A/B 位置随机（用固定种子，可复现），提示词里不出现「有记忆/无记忆」字样；
- **给足上下文**：把该章的设定锚点 + 上一章结尾同时给判官，让它有据可判；
- **正例检验（硬门槛）**：先用一个**已知有差异**的样本（上一轮第 38 章：无记忆臂写出了
  另一本书「林警官/商场/走私」）判一次。判官**必须**指出走题的那一版。
  过不了这一关就**拒绝输出任何结论**（打印失败并退出码 2）——
  这是我三天里第三次造尺子才学会的规矩：先拿已知正例验工具，再拿它量东西。
- **两个维度分开问**：①哪一版更符合本书设定（防跑题/防人物写错）②哪一版写得更好（文本质量）。
  两个维度可能答案不同，不允许合并成一个「总体印象」。

用法::

    cd backend
    .venv/bin/python scripts/blind_judge_ab.py                 # 正例检验 + 全量盲判
    .venv/bin/python scripts/blind_judge_ab.py --validate-only # 只跑正例检验
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import json
import os
import re
import random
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
# 已知正例：这一对里 nomemory 臂写出了另一本书（林警官/商场/走私），有记忆臂留在本书
KNOWN_PAIR_MARKERS = ("ab_memory_69_38_1789841157.json",)

_SYSTEM = """你是小说编辑。作者会给你两版同一章的草稿（标注为 甲 / 乙，顺序随机），
以及这一章的设定资料（人物现状、未收伏笔、上一章结尾）。

请分别回答两件事，**不要合并成一个总体印象**：
1. `consistency`：哪一版更符合给定设定（人物身份/位置/状态、已确立的事实、地点不要写错、
   不要引入设定里没有的主要人物或地点当真事写）？答 `甲` / `乙` / `持平`。
2. `prose`：哪一版作为小说写得更好（节奏、对话、画面感、不像AI腔）？答 `甲` / `乙` / `持平`。

严格按下面三行输出，**不要 JSON、不要多余文字**：
设定一致性：甲 或 乙 或 持平
文本质量：甲 或 乙 或 持平
理由：两句话以内"""


async def _judge_once(cfg, setting: str, body_a: str, body_b: str) -> dict:
    """一次盲判。解析三行格式（不用 JSON：实测弱模型会理由与标签自相矛盾）。"""
    from app.services.text_model import stream_with_system

    user = (
        f"【本章设定资料】\n{setting[:2500]}\n\n"
        f"【甲】\n{body_a[:6000]}\n\n"
        f"【乙】\n{body_b[:6000]}\n"
    )
    raw = ""
    async for chunk in stream_with_system(
        [{"role": "user", "content": user}],
        cfg,
        system_prompt=_SYSTEM,
        max_tokens=300,
        disable_reasoning=True,
    ):
        raw += chunk

    def _pick(label: str) -> str:
        m = re.search(label + r"[：:]\s*(甲|乙|持平)", raw)
        return m.group(1) if m else "解析失败"

    return {"consistency": _pick("设定一致性"), "prose": _pick("文本质量"),
            "reason": raw.strip().split("理由")[-1].lstrip("：: ")[:200], "raw": raw[:300]}


async def _judge_pair(cfg, setting: str, mem_body: str, nomem_body: str) -> dict:
    """**两个顺序各判一次**，只有两次都指向同一个臂才算数（同时排除位置偏置）。

    实测动机：单次判定会出现「理由说甲、标签写乙」的自相矛盾；
    换序复判能把这种噪声挡掉（两次不一致就记 unstable，不计入胜负）。
    """
    r1 = await _judge_once(cfg, setting, mem_body, nomem_body)   # 甲=memory
    r2 = await _judge_once(cfg, setting, nomem_body, mem_body)   # 甲=nomemory

    def _arm(ans: str, memory_is_jia: bool) -> str:
        if ans == "持平":
            return "tie"
        if ans not in ("甲", "乙"):
            return "unknown"
        return "memory" if (ans == "甲") == memory_is_jia else "nomemory"

    out = {}
    for key in ("consistency", "prose"):
        a1, a2 = _arm(r1[key], True), _arm(r2[key], False)
        out[key] = a1 if a1 == a2 else "unstable"
    out["reason"] = r1["reason"][:160]
    out["raw1"] = r1["raw"][:160]
    return out


def _load_pairs() -> list[dict]:
    """每个章节取最新一次 A/B 结果。"""
    latest: dict[int, tuple[float, dict]] = {}
    for f in glob.glob(str(RESULTS_DIR / "ab_memory_*.json")):
        d = json.load(open(f, encoding="utf-8"))
        ch = d["chapter"]
        mt = os.path.getmtime(f)
        if ch not in latest or mt > latest[ch][0]:
            latest[ch] = (mt, d)
    return [{"chapter": ch, "data": d, "file": None} for ch, (_, d) in sorted(latest.items())]


async def main() -> int:
    ap = argparse.ArgumentParser(description="记忆层 A/B 盲判（OPT-IN）")
    ap.add_argument("--validate-only", action="store_true")
    ap.add_argument("--seed", type=int, default=20260920)
    ap.add_argument("--judge-model", default="", help="覆盖判官模型名（同一个端点换模型）")
    args = ap.parse_args()

    from app.core.database import SessionLocal
    from app.deps import get_text_config_for_task
    from app.models.task_model import TASK_CHECK
    from shared.models.user import User

    with SessionLocal() as db:
        cfg = get_text_config_for_task(db.get(User, 1), db, TASK_CHECK)
    if args.judge_model:
        import dataclasses
        cfg = dataclasses.replace(cfg, model=args.judge_model)
    print(f"[i] 判官模型：{cfg.model}")

    rng = random.Random(args.seed)

    # ── 第一步：正例检验（硬门槛，不过就拒绝出结论）──
    known = [p for p in _load_pairs() if p["chapter"] == 38]
    if not known:
        print("[x] 找不到已知正例（第 38 章那一对），无法验证判官，拒绝运行。")
        return 2
    kd = known[0]["data"]
    k_setting = kd.get("anchors", "") + "\n上一章结尾：\n" + (kd.get("prev_ending") or "")
    k_mem, k_nomem = kd["arms"]["memory"]["body"], kd["arms"]["nomemory"]["body"]
    # 已知：无记忆臂走题 → 把它放在乙，有记忆臂放甲（固定，便于人工核对）
    k_res = await _judge_pair(cfg, k_setting, k_mem, k_nomem)
    ok = k_res["consistency"] == "memory"
    print(f"[i] 正例检验（两个顺序各判一次）：更符合设定 = {k_res['consistency']}"
          f"（应为 memory＝有记忆臂） → {'通过 ✅' if ok else '未通过 ❌'}")
    print(f"    理由：{k_res['reason']}")
    if not ok:
        print("\n[x] 判官认不出已知走题样本 → **拒绝输出任何关于记忆层的结论**。")
        print("    这说明这把尺子不可信，请先修判官提示词或换模型，而不是采信下面的数字。")
        return 2
    if args.validate_only:
        return 0

    # ── 第二步：盲判全量（随机甲乙位置）──
    wins = {"memory": 0, "nomemory": 0, "tie": 0}
    prose_wins = {"memory": 0, "nomemory": 0, "tie": 0}
    rows: list[dict] = []
    for p in _load_pairs():
        d = p["data"]
        setting = d.get("anchors", "") + "\n上一章结尾：\n" + (d.get("prev_ending") or "")
        mem, nomem = d["arms"]["memory"]["body"], d["arms"]["nomemory"]["body"]
        res = await _judge_pair(cfg, setting, mem, nomem)
        c_arm, p_arm = res["consistency"], res["prose"]
        flip = False
        wins[c_arm] = wins.get(c_arm, 0) + 1
        prose_wins[p_arm] = prose_wins.get(p_arm, 0) + 1
        rows.append({"chapter": p["chapter"], "consistency": c_arm,
                     "prose": p_arm, "reason": res["reason"]})
        print(f"  第{p['chapter']:>3}章 设定一致→{c_arm:<8} 文本质量→{p_arm:<8}｜{res['reason'][:60]}")
        await asyncio.sleep(0.5)

    print(f"\n=== 设定一致性：有记忆 {wins.get('memory',0)} / 无记忆 {wins.get('nomemory',0)} / 持平 {wins.get('tie',0)} ===")
    print(f"=== 文本质量：  有记忆 {prose_wins.get('memory',0)} / 无记忆 {prose_wins.get('nomemory',0)} / 持平 {prose_wins.get('tie',0)} ===")
    out = RESULTS_DIR / f"blind_judge_{int(time.time())}.json"
    out.write_text(json.dumps({"seed": args.seed, "validate": k_res, "rows": rows,
                               "consistency": wins, "prose": prose_wins},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[i] 明细已落盘 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
