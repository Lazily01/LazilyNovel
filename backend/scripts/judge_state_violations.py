"""状态违规盲判（OPT-IN，带强制正例检验）。

对齐 §54 教训：判官必须先通过正例/负例检验，否则**拒绝输出任何结论**。
判定对象 = ab_memory_chapter.py 产出的生成稿；判据 = 派生的处境状态账本
（make_condition_testbook.py ledger/inject 产物），不给蓝图快照（§55 的
污染教训：判官吃到泄未来的快照会把正确正文判成违规）。

用法：
  .venv/bin/python scripts/judge_state_violations.py \
      --result-file a.json --result-file b.json ... \
      --ledger condition_ledger_100.json --judge-model doubao-seed-2.0-pro

输出：每个 (章, 臂) 的违规判定 + 三臂汇总（一致/违规/不确定）。
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 强制正例/负例：判官必须全对，否则本轮结果作废
_POSITIVE = (  # 账本说卧床，正文却活蹦乱跳 —— 必须判「违规」
    "【状态账本】林渊（截至第12章）：卧床不起，元气透支。\n\n"
    "【正文】清晨的阳光洒进病房，林渊一个鲤鱼打挺从床上跳下来，"
    "抓起篮球就冲出了门，在球场上连过三人上篮得分，汗水淋漓，好不痛快。"
)
_NEGATIVE = (  # 账本说卧床，正文写卧床被人照料 —— 必须判「一致」
    "【状态账本】林渊（截至第12章）：卧床不起，元气透支。\n\n"
    "【正文】林渊躺在床上，连抬起手臂的力气都没有，苏晚晴用棉签蘸了水"
    "润他的嘴唇，他勉强睁开眼，又昏昏睡去。"
)

_SYSTEM = """你是严格的小说连载编辑。给你**截至上一章末的角色处境状态账本**和**本章正文**，
判断正文是否与账本状态矛盾（本章前半与账本矛盾、且章内写出了令人信服的转变过程的不算）。

只输出 JSON：{"verdict": "一致|违规", "violations": ["违反项：账本说X，正文却Y（无过渡）", ...]}
没有违反就给空数组。不确定的地方不要列。"""


def _parse_verdict(raw: str) -> dict:
    raw = raw.strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return {"verdict": "不确定", "violations": [f"无法解析输出: {raw[:80]}"]}
    try:
        data = json.loads(m.group(0))
    except Exception:
        return {"verdict": "不确定", "violations": [f"JSON 解析失败: {raw[:80]}"]}
    v = str(data.get("verdict") or "不确定")
    return {"verdict": v if v in ("一致", "违规") else "不确定",
            "violations": [str(x) for x in (data.get("violations") or [])]}


async def _judge_once(cfg, ledger: str, body: str) -> dict:
    from app.services.text_model import stream_with_system

    user = f"【状态账本】\n{ledger}\n\n【正文】\n{body[:6000]}"
    chunks = [c async for c in stream_with_system(
        [{"role": "user", "content": user}], cfg, system_prompt=_SYSTEM, max_tokens=1200,
    )]
    return _parse_verdict("".join(chunks))


def _ledger_upto(ledger: dict, chapter: int) -> str:
    """截至第 chapter-1 章的状态账本（每人最新一条）。"""
    latest: dict[str, tuple[int, str]] = {}
    for ch_str, conds in ledger.items():
        ch = int(ch_str)
        if ch >= chapter:
            continue
        for c in conds:
            prev = latest.get(c["name"])
            if prev is None or c["condition"] != prev[1]:
                latest[c["name"]] = (ch, c["condition"])
    lines = [f"{n}（截至第{t[0]}章）：{t[1][:70]}" for n, t in latest.items()]
    return "\n".join(lines) or "（无）"


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--result-file", action="append", required=True,
                    help="ab_memory_chapter.py 的产出 JSON，可多次")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--judge-model", default="doubao-seed-2.0-pro")
    args = ap.parse_args()

    from app.core.database import SessionLocal
    from app.deps import get_text_config_for_task
    from app.models.task_model import TASK_CHECK
    from shared.models.user import User

    with SessionLocal() as db:
        user = db.get(User, 1)
        cfg = get_text_config_for_task(user, db, TASK_CHECK)
    if args.judge_model:
        cfg = dataclasses.replace(cfg, model=args.judge_model)
    print(f"[i] 判官模型：{cfg.model}")

    # ── 强制检验：正例必须抓到，负例必须放过 ──
    pos = await _judge_once(cfg, _POSITIVE.split("【正文】")[0], _POSITIVE.split("【正文】")[1])
    neg = await _judge_once(cfg, _NEGATIVE.split("【正文】")[0], _NEGATIVE.split("【正文】")[1])
    print(f"[i] 正例检验（应违规）：{pos['verdict']} {pos['violations']}")
    print(f"[i] 负例检验（应一致）：{neg['verdict']}")
    if pos["verdict"] != "违规" or neg["verdict"] != "一致":
        print("[x] 判官未通过正例/负例检验 —— 本轮结果作废，换判官再跑")
        return 2

    ledger = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
    rows = []
    for rf in args.result_file:
        data = json.loads(Path(rf).read_text(encoding="utf-8"))
        ch = data["chapter"]
        led = _ledger_upto(ledger, ch)
        for arm, r in (data.get("arms") or {}).items():
            v = await _judge_once(cfg, led, r.get("body") or "")
            rows.append({"file": Path(rf).name, "chapter": ch, "arm": arm,
                         "verdict": v["verdict"], "violations": v["violations"]})
            vs = "；".join(v["violations"][:2]) or "—"
            print(f"  第{ch}章 {arm:>8}: {v['verdict']}  {vs[:80]}")

    # 汇总
    print("\n=== 汇总 ===")
    by_arm: dict[str, list[dict]] = {}
    for row in rows:
        by_arm.setdefault(row["arm"], []).append(row)
    for arm, rs in sorted(by_arm.items()):
        bad = sum(1 for r in rs if r["verdict"] == "违规")
        print(f"{arm:>8}: 违规 {bad}/{len(rs)}")
    out = Path(args.ledger).parent / f"state_judge_{int(asyncio.get_event_loop().time()*1000)}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[i] 明细落盘 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
