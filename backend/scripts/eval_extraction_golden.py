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
import app.models  # noqa: E402,F401  注册全部 ORM 模型 —— 否则引擎的 chapter_store
# 首次触到 SQLAlchemy 关系时会报 "MangaImage is not defined"（延迟映射需要全量注册）

# 引擎被独立进程启动时必须显式注册主应用提供的能力（decode_api_key 等），
# 否则 get_llm_client() 会抛 LookupError「能力未注册」。
from app.core.analysis_engine import ensure_analysis_engine_importable  # noqa: E402

ensure_analysis_engine_importable()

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


def _alias_map(book: str) -> dict[str, str]:
    """从**人工标注的** alias_groups 建 alias → canonical 映射。

    为什么需要第二个口径（2026-09-19 实测发现）：strict 口径把两件事混在一个数里 ——
    「有没有找到这个**实体**」与「有没有用同一个**名字**」。红楼梦第 4 章实测：
    标注写 `都中`、抽取写 `京城`（同一座城）；标注写 `史老太君`、抽取写 `贾母`（同一人）。
    结果同一实体既算漏抽又算多抽，地点 P/R 被压到 0.45/0.42。
    用**标注里的**别名关系归一后再比对，才能把「检测能力」单独量出来。
    注意：只用人工标注做归一（不引入系统自己的别名表），所以不会用系统的输出给自己加分。
    """
    path = REVIEW_DIR / f"{book}_aliases.json"
    amap: dict[str, str] = {}
    try:
        groups = json.loads(path.read_text(encoding="utf-8")).get("alias_groups") or []
    except (OSError, ValueError):
        return amap
    for g in groups:
        canon = (g.get("canonical_name") or "").strip()
        if not canon:
            continue
        amap[canon] = canon
        for a in (g.get("system_aliases") or []):
            a = (a or "").strip()
            if a:
                amap[a] = canon
    return amap


def _canon(names: set[str], amap: dict[str, str]) -> set[str]:
    return {amap.get(n.strip(), n.strip()) for n in names if n and n.strip()}


def _pr_entity(retrieved: set[str], golden: set[str], amap: dict[str, str]):
    """按标注别名归一后的 P/R —— 度量「实体检测」，与「命名一致性」解耦。"""
    return _pr(_canon(retrieved, amap), _canon(golden, amap), )


def _usage_tokens(usage) -> dict[str, int]:
    """防御式取 token 用量字段（不同 client 返回结构可能不同）。"""
    if usage is None:
        return {"prompt": 0, "completion": 0, "total": 0}
    get = lambda o, k: getattr(o, k, None) or (o.get(k) if isinstance(o, dict) else None) or 0
    p, c, t = get(usage, "prompt_tokens"), get(usage, "completion_tokens"), get(usage, "total_tokens")
    return {"prompt": p, "completion": c, "total": t or (p + c)}


async def evaluate(
    novel_id: int,
    book: str,
    really_run: bool,
    engine_novel: str | None = None,
    only_chapters: list[int] | None = None,
) -> int:
    """评测一本书的抽取质量。

    - 默认（novel_id）：正文取自**主应用** Story（要求该书正文确为对应原著）。
    - `engine_novel`：正文取自**引擎自己**的章节表（`novel_id` 为引擎侧 UUID）。
      用途：原著样例（红楼梦/西游记）只存在于引擎侧（`analyzer_novels`），
      主应用书库里没有 —— 走这条路就不必往作者书库里塞样例书。
    """
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.infra.llm_client import get_llm_client

    if engine_novel:
        from src.db import chapter_store

        async def _load_chapter(num: int) -> dict | None:
            d = await chapter_store.get_chapter_content(engine_novel, num)
            if not d:
                return None
            return {"novel_content": d.get("content") or "", "plain": True}

        _label = f"engine:{engine_novel}"
    else:
        from src.db.main_app_bridge import fetch_chapter, html_to_plain

        async def _load_chapter(num: int) -> dict | None:
            d = await fetch_chapter(novel_id, num)
            if d is None:
                return None
            return {"novel_content": html_to_plain(d.get("novel_content") or ""), "plain": True}

        _label = f"story:{novel_id}"

    data = _load_spot_check(book)
    chapters = data["chapters"]
    if only_chapters:
        chapters = [c for c in chapters if c["chapter"] in only_chapters]
        print(f"[i] 只跑指定章：{[c['chapter'] for c in chapters]}")
    print(f"[i] {data.get('_novel', book)} golden 评测：{len(chapters)} 章，{_label}")
    if not really_run:
        print("[i] dry-run 模式：不调 LLM。验证章节正文可取性与预计规模后退出。")

    amap = _alias_map(book)
    if amap:
        print(f"[i] 别名归一口径已启用（标注 {len(amap)} 个名字 → canonical）")
    extractor = ChapterFactExtractor(get_llm_client()) if really_run else None
    results: list[dict] = []
    total_tokens = 0
    t0 = time.time()

    for entry in chapters:
        num = entry["chapter"]
        golden_chars = set(entry.get("characters", []))
        golden_locs = set(entry.get("locations", []))
        try:
            # 原来这里取了两次同章正文（重复 IO），合并为一次
            ch_dict = await _load_chapter(num)
        except Exception as e:  # noqa: BLE001
            print(f"[!] 第 {num} 章正文获取失败：{e}")
            return 2
        if ch_dict is None:
            print(f"  第 {num:>3} 章：⚠️ 章节不存在 —— 该书须包含标注章节")
            results.append({"chapter": num, "skipped": "missing_chapter"})
            continue
        text = ch_dict.get("novel_content") or ""
        if not text:
            print(f"  第 {num:>3} 章：⚠️ 正文为空（存根章节）")
            results.append({"chapter": num, "skipped": "empty_text"})
            continue
        print(f"  第 {num:>3} 章：正文 {len(text):,} 字，标注人物 {len(golden_chars)} / 地点 {len(golden_locs)}")

        if not really_run:
            continue

        fact, usage, meta = await extractor.extract(
            novel_id=str(engine_novel or novel_id), chapter_id=num, chapter_text=text,
        )
        got_chars = {c.name for c in (fact.characters or [])}
        got_locs = {l.name for l in (fact.locations or [])}
        u = _usage_tokens(usage)
        total_tokens += u["total"]
        p_c, r_c, miss_c, extra_c = _pr(got_chars, golden_chars)
        p_l, r_l, miss_l, extra_l = _pr(got_locs, golden_locs)
        # 归一后口径（只用人工资注的别名关系，不用系统自己的输出）
        e_p_c, e_r_c, e_miss_c, e_extra_c = _pr_entity(got_chars, golden_chars, amap)
        e_p_l, e_r_l, e_miss_l, e_extra_l = _pr_entity(got_locs, golden_locs, amap)
        results.append({
            "chapter": num,
            "characters": {"precision": round(p_c, 3), "recall": round(r_c, 3),
                           "missing": sorted(miss_c)[:15], "extra": sorted(extra_c)[:15],
                           "entity": {"precision": round(e_p_c, 3), "recall": round(e_r_c, 3),
                                      "missing": sorted(e_miss_c), "extra": sorted(e_extra_c)}},
            "locations": {"precision": round(p_l, 3), "recall": round(r_l, 3),
                          "missing": sorted(miss_l)[:15], "extra": sorted(extra_l)[:15],
                          "entity": {"precision": round(e_p_l, 3), "recall": round(e_r_l, 3),
                                     "missing": sorted(e_miss_l), "extra": sorted(e_extra_l)}},
            # 保存完整集合：便于事后用新口径重算，不必重跑 LLM
            "raw": {"characters": sorted(got_chars), "locations": sorted(got_locs)},
            "tokens": u,
        })
        print(f"    人物 strict P={p_c:.2f} R={r_c:.2f} ｜ entity P={e_p_c:.2f} R={e_r_c:.2f}")
        print(f"    地点 strict P={p_l:.2f} R={r_l:.2f} ｜ entity P={e_p_l:.2f} R={e_r_l:.2f} | tokens={u['total']:,}")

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
    ap.add_argument("--novel-id", type=int, help="主应用 Story.id（要求该书正文确为对应原著）")
    ap.add_argument(
        "--engine-novel",
        help="改为从引擎自己的章节表取正文（引擎侧 novel_id，如样例书 红楼梦/西游记）",
    )
    ap.add_argument("--book", choices=["honglou", "xiyouji"], required=True)
    ap.add_argument("--run", action="store_true", help="真实调用 LLM（会花钱）；缺省 dry-run")
    ap.add_argument("--chapters", help="只跑指定章，逗号分隔（例 4,15）；用于先测一章的耗时/成本")
    args = ap.parse_args()
    if not args.novel_id and not args.engine_novel:
        ap.error("需要 --novel-id 或 --engine-novel 之一")
    only = [int(x) for x in args.chapters.split(",")] if args.chapters else None
    return asyncio.run(
        evaluate(
            args.novel_id,
            args.book,
            args.run,
            engine_novel=args.engine_novel,
            only_chapters=only,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
