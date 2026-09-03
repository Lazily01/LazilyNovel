#!/usr/bin/env python
"""抽取质量 golden 评测（OPT-IN —— 真实调用 LLM，会花钱，默认 dry-run）。

背景：
    analysis_engine/data/review/{honglou,xiyouji}_spot_check.json 是人工逐章
    标注的正确实体清单（characters / locations / events + extraction_quality），
    此前从未被自动化评测引用。本脚本把它接上，量化当前抽取管线的
    precision / recall，为 ADR-0001 的重构和提示词迭代提供基线。

用法：
    cd backend
    # 1) 先 dry-run：只验证数据/端点/章节可取，不调 LLM、不花钱
    .venv/bin/python scripts/eval_extraction_golden.py --novel-id 89 --book xiyouji
    # 2) 确认无误后真实评测（每章一次真实 LLM 调用）
    .venv/bin/python scripts/eval_extraction_golden.py --novel-id 89 --book xiyouji --run

前提：
    - novel_id 是主应用 Story.id，且该书正文确为对应原著（--book 决定标注文件）
    - 已在「设置 → LLM 端点」配置可用的文本端点（与生产分析同一条链路）
    - spot_check 每本书 5 章 → 一次评测 ≈ 5 次 LLM 调用（+可能的长章分段）

输出：
    逐章 {precision, recall, 缺失实体, 多余实体} + 全书均值 + 累计 token 用量。
    结果同时落盘 analysis_engine/data/review/eval_results/<book>_<ts>.json。

退出码：全部章节 recall ≥ 0.6 → 0，否则 1（可用于 CI 门禁，需 --run）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ENGINE_DIR = BACKEND_DIR / "analysis_engine"
sys.path.insert(0, str(ENGINE_DIR))
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings as _settings  # noqa: E402

# 引擎 import 期建 async engine；评测走真库，URL 由 backend/.env 决定，
# 这里仅确保非 sqlite（asyncpg 不支持 sqlite URL）。
if _settings.database_url.startswith("sqlite"):
    _settings.database_url = "postgresql+asyncpg://invalid:invalid@localhost/invalid"

REVIEW_DIR = ENGINE_DIR / "data" / "review"


def _load_spot_check(book: str) -> dict:
    path = REVIEW_DIR / f"{book}_spot_check.json"
    if not path.exists():
        raise SystemExit(f"[x] 标注文件不存在: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _pr(retrieved: set[str], golden: set[str]) -> tuple[float, float, set[str], set[str]]:
    """朴素精确匹配的 precision / recall。别名消歧是系统自身职责，
    评测层只做 strip 归一，不做模糊匹配（避免评测器自作主张抬高分数）。"""
    norm = lambda s: {x.strip() for x in s if x and x.strip()}
    r, g = norm(retrieved), norm(golden)
    tp = r & g
    precision = len(tp) / len(r) if r else 0.0
    recall = len(tp) / len(g) if g else 0.0
    return precision, recall, (g - r), (r - g)


def _usage_tokens(usage) -> dict[str, int]:
    """防御式取 token 用量字段（不同 client 返回结构可能不同）。"""
    if usage is None:
        return {"prompt": 0, "completion": 0, "total": 0}
    get = lambda o, k: getattr(o, k, None) or (o.get(k) if isinstance(o, dict) else None) or 0
    p, c, t = get(usage, "prompt_tokens"), get(usage, "completion_tokens"), get(usage, "total_tokens")
    return {"prompt": p, "completion": c, "total": t or (p + c)}


async def evaluate(novel_id: int, book: str, really_run: bool) -> int:
    from src.db.main_app_bridge import fetch_chapter, html_to_plain
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.infra.llm_client import get_llm_client

    data = _load_spot_check(book)
    chapters = data["chapters"]
    print(f"[i] {data.get('_novel', book)} golden 评测：{len(chapters)} 章，novel_id={novel_id}")
    if not really_run:
        print("[i] dry-run 模式：不调 LLM。验证章节正文可取性与预计规模后退出。")

    extractor = ChapterFactExtractor(get_llm_client()) if really_run else None
    results: list[dict] = []
    total_tokens = 0
    t0 = time.time()

    for entry in chapters:
        num = entry["chapter"]
        golden_chars = set(entry.get("characters", []))
        golden_locs = set(entry.get("locations", []))
        try:
            ch = await fetch_chapter(novel_id, num)
        except Exception as e:  # noqa: BLE001
            print(f"[!] 第 {num} 章正文获取失败：{e}")
            return 2
        ch_dict = await fetch_chapter(novel_id, num)
        if ch_dict is None:
            print(f"  第 {num:>3} 章：⚠️ 章节不存在 —— 导入的原著须包含标注章节")
            results.append({"chapter": num, "skipped": "missing_chapter"})
            continue
        text = html_to_plain(ch_dict.get("novel_content") or "")
        if not text:
            print(f"  第 {num:>3} 章：⚠️ 正文为空（存根章节）")
            results.append({"chapter": num, "skipped": "empty_text"})
            continue
        print(f"  第 {num:>3} 章：正文 {len(text):,} 字，标注人物 {len(golden_chars)} / 地点 {len(golden_locs)}")

        if not really_run:
            continue

        fact, usage, meta = await extractor.extract(
            novel_id=str(novel_id), chapter_id=num, chapter_text=text,
        )
        got_chars = {c.name for c in (fact.characters or [])}
        got_locs = {l.name for l in (fact.locations or [])}
        u = _usage_tokens(usage)
        total_tokens += u["total"]
        p_c, r_c, miss_c, extra_c = _pr(got_chars, golden_chars)
        p_l, r_l, miss_l, extra_l = _pr(got_locs, golden_locs)
        results.append({
            "chapter": num,
            "characters": {"precision": round(p_c, 3), "recall": round(r_c, 3),
                           "missing": sorted(miss_c)[:15], "extra": sorted(extra_c)[:15]},
            "locations": {"precision": round(p_l, 3), "recall": round(r_l, 3),
                          "missing": sorted(miss_l)[:15], "extra": sorted(extra_l)[:15]},
            "tokens": u,
        })
        print(f"    人物 P={p_c:.2f} R={r_c:.2f} | 地点 P={p_l:.2f} R={r_l:.2f} | tokens={u['total']:,}")

    if not really_run:
        est = sum(1 for _ in chapters) * 4000  # 粗估：4k tokens/章
        print(f"\n[i] dry-run 通过。真实评测预计 ≈{est:,}+ tokens（长章分段会更高）。加 --run 执行。")
        return 0

    avg_r_c = sum(r["characters"]["recall"] for r in results) / len(results)
    avg_p_c = sum(r["characters"]["precision"] for r in results) / len(results)
    avg_r_l = sum(r["locations"]["recall"] for r in results) / len(results)
    avg_p_l = sum(r["locations"]["precision"] for r in results) / len(results)
    print(f"\n===== 均值（{len(results)} 章）=====")
    print(f"人物：P={avg_p_c:.3f} R={avg_r_c:.3f}")
    print(f"地点：P={avg_p_l:.3f} R={avg_r_l:.3f}")
    print(f"累计 tokens：{total_tokens:,}  耗时 {time.time() - t0:.0f}s")

    out_dir = REVIEW_DIR / "eval_results"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"{book}_{novel_id}_{int(time.time())}.json"
    out.write_text(json.dumps({
        "book": book, "novel_id": novel_id, "results": results,
        "avg": {"char_p": avg_p_c, "char_r": avg_r_c, "loc_p": avg_p_l, "loc_r": avg_r_l},
        "total_tokens": total_tokens,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[i] 结果已落盘 {out}")

    return 0 if min(avg_r_c, avg_r_l) >= 0.6 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="抽取质量 golden 评测（OPT-IN）")
    ap.add_argument("--novel-id", type=int, required=True, help="主应用 Story.id")
    ap.add_argument("--book", choices=["honglou", "xiyouji"], required=True)
    ap.add_argument("--run", action="store_true", help="真实调用 LLM（会花钱）；缺省 dry-run")
    args = ap.parse_args()
    return asyncio.run(evaluate(args.novel_id, args.book, args.run))


if __name__ == "__main__":
    raise SystemExit(main())
