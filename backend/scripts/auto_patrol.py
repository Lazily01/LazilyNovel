"""自动巡检（2026-09-22）：一条命令跑完产品的全部自动检查，产出报告 + 退出码。

三层（由浅入深，默认只跑前两层，不花钱）：
  ① 代码层：pytest 全量 + 前端构建        —— 验「代码没坏」
  ② 数据层：后端健康 / 记忆链缺口 / 模板库 / 要素生成器 / 锚点组装
                                          —— 验「产品链路通」
  ③ 写作层（--write N，真花钱）：连写 N 章 → 抽取跟上 → 一致性扫描
                                          —— 验「写出来的东西没崩」

用法：
  .venv/bin/python scripts/auto_patrol.py                 # ①+②，约 40s，免费
  .venv/bin/python scripts/auto_patrol.py --write 1       # 加写一章（约 150s）
  .venv/bin/python scripts/auto_patrol.py --skip-tests    # 跑得快一点（跳过 pytest/构建）

报告落 analysis_engine/data/review/patrol/<ts>.json；发现失败时退出码 1，
可直接挂 cron 或 CI，失败会被记进账本供追溯。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "analysis_engine/data/review/patrol"

sys.path.insert(0, str(ROOT))

from scripts.e2e_smoke import BASE, _get  # noqa: E402  复用同一套只读检查

_results: list[dict] = []


def record(layer: str, name: str, ok: bool, detail: str = "") -> bool:
    _results.append({"layer": layer, "name": name, "ok": ok, "detail": detail})
    print(f"{'✅' if ok else '❌'} [{layer}] {name}" + (f" —— {detail}" if detail else ""), flush=True)
    return ok


def run_cmd(args: list[str], cwd: Path, timeout: int = 900) -> tuple[bool, str]:
    try:
        p = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        tail = (p.stdout or p.stderr or "").strip().splitlines()[-1:] or [""]
        return p.returncode == 0, tail[0][:160]
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:160]


def layer_code(skip: bool) -> None:
    if skip:
        return
    ok, tail = run_cmd([".venv/bin/python", "-m", "pytest", "tests/", "-q"], ROOT)
    record("代码", "pytest 全量", ok, tail)
    fe = ROOT.parent / "frontend"
    if fe.exists():
        ok2, tail2 = run_cmd(["npx", "vite", "build"], fe, timeout=600)
        record("代码", "前端构建", ok2, tail2)


def layer_data(story: int) -> dict:
    data: dict = {}
    try:
        record("数据", "后端健康", _get("/healthz").get("ok") is True)
    except Exception as exc:
        record("数据", "后端健康", False, str(exc)[:80])
        return data

    try:
        mc = _get(f"/api/stories/{story}/memory-chain")
        data["memory_chain"] = mc
        # 缺口要么为 0，要么已有补抽任务在跑（自动自愈生效中）
        ok = mc["missing_count"] == 0 or bool(mc.get("active_task"))
        record("数据", "记忆链", ok,
               f"已抽取 {mc['extracted_chapters']}/{mc['written_chapters']}"
               + (f"，缺 {mc['missing_count']}（补抽中）" if mc["missing_count"] else ""))
    except Exception as exc:
        record("数据", "记忆链", False, str(exc)[:80])

    try:
        rows = _get("/api/prompt-templates?scope=public")
        wf = len([r for r in rows if "流程模板" in (r.get("tags") or "")])
        record("数据", "模板库", len(rows) >= 10 and wf >= 10, f"{len(rows)} 个（流程 {wf}）")
    except Exception as exc:
        record("数据", "模板库", False, str(exc)[:80])

    try:
        kinds = _get("/api/ai/gen-element/kinds")["kinds"]
        record("数据", "要素生成器", len(kinds) >= 6, f"{len(kinds)} 类")
    except Exception as exc:
        record("数据", "要素生成器", False, str(exc)[:80])

    try:
        import asyncio

        from scripts.ab_memory_chapter import _ctx, _load_chapter_context

        nxt = max(data.get("memory_chain", {}).get("written_chapters", 1), 1) + 1
        info = asyncio.run(_load_chapter_context(_ctx(story), nxt))
        anchors = info.get("anchors") or ""
        states = [l for l in anchors.splitlines() if "截至第" in l]
        record("数据", "锚点组装", len(anchors) > 300, f"{len(anchors)} 字符")
        record("数据", "状态硬约束", len(states) > 0, f"{len(states)} 条")
    except Exception as exc:
        record("数据", "锚点组装", False, str(exc)[:80])
    return data


def layer_write(story: int, n: int) -> None:
    """写作层：连写 N 章 → 抽取跟上 → 一致性扫描（真花钱，仅在显式要求时跑）。"""
    import requests

    before = _get(f"/api/stories/{story}/memory-chain")
    ch = before["written_chapters"] + 1
    end = ch + n - 1
    print(f"\n--- 写作层：连写第 {ch}~{end} 章 ---", flush=True)
    t0 = time.time()
    try:
        conv = requests.post(f"{BASE}/api/stories/{story}/conversations",
                             json={"title": "自动巡检"}, timeout=30).json()["id"]
        tools: list[str] = []
        msg = f"请写第{ch}章" if n == 1 else f"连写 {n} 章"
        with requests.post(f"{BASE}/api/conversations/{conv}/messages",
                           json={"content": msg}, stream=True, timeout=2400) as resp:
            ev = None
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:") and ev == "tool":
                    try:
                        d = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    if d.get("status") == "start":
                        tools.append(str(d.get("name") or ""))
        dt = time.time() - t0
        per_ch = dt / n
        record("写作", "连写完成", len([t for t in tools if t == "write_chapter"]) >= n,
               f"{dt:.0f}s，{n} 章，工具 {len(tools)} 次")
        record("写作", "单章耗时", per_ch <= 300, f"{per_ch:.0f}s/章")
        record("写作", "工具收敛", len(tools) <= 3 * n + 2, f"{len(tools)} 次")

        # 抽取跟上（给后台一点时间）
        after = before
        for _ in range(18):
            time.sleep(10)
            after = _get(f"/api/stories/{story}/memory-chain")
            if after["extracted_chapters"] >= before["extracted_chapters"] + n or after.get("active_task"):
                break
        record("写作", "写后记忆跟上",
               after["extracted_chapters"] >= before["extracted_chapters"] + n or bool(after.get("active_task")),
               f"已抽取 {after['extracted_chapters']}/{after['written_chapters']}")
    except Exception as exc:
        record("写作", "连写完成", False, str(exc)[:140])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story", type=int, default=101)
    ap.add_argument("--write", type=int, default=0, help="连写几章（真花钱；0=不写）")
    ap.add_argument("--skip-tests", action="store_true", help="跳过 pytest 与前端构建")
    args = ap.parse_args()

    t0 = time.time()
    print(f"=== 自动巡检开始 {time.strftime('%Y-%m-%d %H:%M:%S')} ===", flush=True)
    layer_code(args.skip_tests)
    layer_data(args.story)
    if args.write > 0:
        layer_write(args.story, args.write)

    failed = [r for r in _results if not r["ok"]]
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "ts": int(time.time()), "story": args.story, "seconds": round(time.time() - t0),
        "total": len(_results), "failed": len(failed), "results": _results,
    }
    path = REPORT_DIR / f"{report['ts']}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n=== {len(_results) - len(failed)}/{len(_results)} 通过（{report['seconds']}s）→ {path} ===")
    if failed:
        print("失败：" + "；".join(f"[{r['layer']}]{r['name']} {r['detail']}" for r in failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
