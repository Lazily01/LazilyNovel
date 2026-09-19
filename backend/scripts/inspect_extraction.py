#!/usr/bin/env python
"""在**真实作品**上取一章跑抽取，人工检视输出（OPT-IN —— 会真实调用 LLM）。

和 `eval_extraction_golden.py` 的分工：
- 那个脚本量分数，但只对**有标注的**红楼梦/西游记有效；
- 这个脚本不评分，只把抽取结果整体摊开给人看，用来回答
  「引擎在作者自己的现代网文上到底抽出什么」——因为引擎的上游是
  古典文学项目（AI-Reader-V2），词表/提示词可能自带古典偏置。

用法::

    cd backend
    .venv/bin/python scripts/inspect_extraction.py --novel-id 69 --chapters 1,2 --run

不传 `--run` 只做 dry-run（取正文、报字数、估成本，不调 LLM）。

输出：逐章的字段计数 + 人物/地点/事件/伏笔清单 + token 与耗时；
完整 ChapterFact 落盘 `analysis_engine/data/review/eval_results/`（已 gitignore）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# 复用基线脚本的环境准备（引擎 import 路径 + 主应用能力注册 + asyncpg URL 守卫）
from eval_extraction_golden import (  # noqa: E402
    BACKEND_DIR,
    ENGINE_DIR,
    REVIEW_DIR,
    _usage_tokens,
    ensure_analysis_engine_importable,
)

from src.db import chapter_store  # noqa: E402
from src.extraction.chapter_fact_extractor import ChapterFactExtractor  # noqa: E402
from src.infra.llm_client import build_llm_client  # noqa: E402


async def _load_text(novel_id: str, num: int) -> str | None:
    d = await chapter_store.get_chapter_content(novel_id, num)
    if not d:
        return None
    return d.get("novel_content") or d.get("content") or ""


def _print_chapter(num: int, fact, u: dict[str, int], elapsed: float) -> None:
    chars = [c.name for c in (fact.characters or [])]
    locs = [l.name for l in (fact.locations or [])]
    print(f"\n  第 {num} 章  人物 {len(chars)} 地点 {len(locs)} 关系 {len(fact.relationships or [])} "
          f"事件 {len(fact.events or [])} 伏笔 {len(fact.foreshadowing or [])} "
          f"新概念 {len(fact.new_concepts or [])} 空间 {len(fact.spatial_relationships or [])}")
    print(f"    耗时 {elapsed:.0f}s ｜ tokens in={u['prompt']:,} out={u['completion']:,} 合计={u['total']:,}")
    print(f"    人物：{'、'.join(chars)}")
    print(f"    地点：{'、'.join(locs)}")
    for e in (fact.events or [])[:6]:
        loc = getattr(e, "location", "") or ""
        print(f"    事件：{getattr(e, 'summary', '') or getattr(e, 'description', '')}（{loc}）")
    for f in (fact.foreshadowing or [])[:5]:
        print(f"    伏笔[{getattr(f, 'status', '')}]：{getattr(f, 'content', '')}")


async def main() -> int:
    ap = argparse.ArgumentParser(description="真实作品抽取检视（OPT-IN）")
    ap.add_argument("--novel-id", required=True, help="引擎侧 novel_id（主应用 Story.id 亦可）")
    ap.add_argument("--chapters", default="1", help="逗号分隔的章号，默认 1")
    ap.add_argument("--run", action="store_true", help="真实调用 LLM（缺省 dry-run）")
    ap.add_argument("--thinking-budget", type=int, default=None,
                    help="覆盖思考预算：0 = 完全不发 thinking 块（用于 A/B 同一模型）")
    args = ap.parse_args()

    ensure_analysis_engine_importable()
    nums = [int(x) for x in args.chapters.split(",") if x.strip()]
    texts: dict[int, str] = {}
    for n in nums:
        t = await _load_text(args.novel_id, n)
        if not t:
            print(f"[!] 第 {n} 章取不到正文（可能走主应用章节表且为空）")
            continue
        texts[n] = t
    if not texts:
        return 2
    for n, t in texts.items():
        print(f"[i] 第 {n} 章正文 {len(t):,} 字")
    if not args.run:
        print(f"[i] dry-run：{len(texts)} 章，真实调用预计 ≈{len(texts) * 4000:,}+ tokens。加 --run 执行。")
        return 0

    extractor = ChapterFactExtractor(build_llm_client(args.thinking_budget))
    print(f"[i] 客户端：{type(extractor.llm).__name__} "
          f"thinking_budget={getattr(extractor.llm, 'thinking_budget', 'n/a')}")
    out: list[dict] = []
    total = 0
    t0 = time.time()
    for n, t in texts.items():
        start = time.time()
        fact, usage, meta = await extractor.extract(novel_id=args.novel_id, chapter_id=n, chapter_text=t)
        u = _usage_tokens(usage)
        total += u["total"]
        _print_chapter(n, fact, u, time.time() - start)
        out.append({
            "chapter": n,
            "text_len": len(t),
            "tokens": u,
            "meta": {"is_truncated": meta.is_truncated, "segment_count": meta.segment_count},
            "fact": json.loads(fact.model_dump_json()),
        })

    out_dir = REVIEW_DIR / "eval_results"
    out_dir.mkdir(exist_ok=True)
    tag = "nothink" if args.thinking_budget == 0 else "default"
    path = out_dir / f"inspect_{args.novel_id}_{tag}_{int(time.time())}.json"
    path.write_text(json.dumps({"novel_id": args.novel_id, "results": out}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    print(f"\n[i] 累计 {total:,} tokens，耗时 {time.time() - t0:.0f}s，明细已落盘 {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
