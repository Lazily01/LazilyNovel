"""Evaluation dashboard for EMNLP paper — computes all quality metrics across dimensions.

Usage:
    uv run python -m src.utils.eval_dashboard [novel_name]

Dimensions:
    1. Entity (character) precision/recall
    2. Relationship type accuracy
    3. Location hierarchy (topology metrics)
    4. Alias resolution precision/recall
    5. Processing efficiency (time/tokens/cost)
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import json
import os
from pathlib import Path

import asyncpg
from dotenv import load_dotenv

from src.utils.topology_metrics import compute_topology_metrics

FIXTURES_DIR = Path(__file__).parent.parent.parent / "tests" / "fixtures"
ANNOTATION_DIR = FIXTURES_DIR / "annotation_templates"

# 独立运行时复用主应用 DATABASE_URL(backend/.env);作为挂载子应用运行时继承环境变量
_BACKEND_ENV = Path(__file__).resolve().parents[3] / ".env"
if _BACKEND_ENV.exists():
    load_dotenv(_BACKEND_ENV)


def _query(sql: str, *params):
    """对主应用 Postgres 执行只读查询(同步包装,仅供本 CLI 使用)。"""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL 未配置(请设置环境变量或 backend/.env)")

    async def _run():
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetch(sql, *params)
        finally:
            await conn.close()

    return asyncio.run(_run())


def _load_annotation(filename: str) -> dict | None:
    """Load an annotation file (with human labels filled in)."""
    path = ANNOTATION_DIR / filename
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def eval_characters(novel_name: str) -> dict | None:
    """Evaluate character extraction precision/recall."""
    data = _load_annotation(f"annotate_characters_{novel_name}.json")
    if not data:
        return None

    chars = data.get("characters", [])
    annotated = [c for c in chars if c.get("is_valid_character") is not None]
    if not annotated:
        return {"status": "not_annotated", "total": len(chars)}

    tp = sum(1 for c in annotated if c["is_valid_character"] is True)
    fp = sum(1 for c in annotated if c["is_valid_character"] is False)
    total_annotated = len(annotated)

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    # Recall requires knowing total true characters (from annotation)
    # For top-50, recall is approximate
    return {
        "precision": round(precision, 4),
        "true_positives": tp,
        "false_positives": fp,
        "annotated": total_annotated,
        "total_extracted": len(chars),
    }


def eval_relations(novel_name: str) -> dict | None:
    """Evaluate relationship type classification accuracy."""
    data = _load_annotation(f"annotate_relations_{novel_name}.json")
    if not data:
        return None

    rels = data.get("relations", [])
    annotated = [r for r in rels if r.get("correct_type") is not None]
    if not annotated:
        return {"status": "not_annotated", "total": len(rels)}

    # Type accuracy: system_type matches correct_type
    type_correct = sum(
        1 for r in annotated
        if r["system_type"] == r["correct_type"]
    )
    # Category accuracy: system category matches correct_category
    from src.services.relation_utils import normalize_relation_type, classify_relation_category
    cat_correct = 0
    cat_annotated = 0
    for r in annotated:
        if r.get("correct_category"):
            cat_annotated += 1
            sys_cat = classify_relation_category(normalize_relation_type(r["system_type"]))
            if sys_cat == r["correct_category"]:
                cat_correct += 1

    return {
        "type_accuracy": round(type_correct / len(annotated), 4) if annotated else 0.0,
        "category_accuracy": round(cat_correct / cat_annotated, 4) if cat_annotated else 0.0,
        "type_correct": type_correct,
        "category_correct": cat_correct,
        "annotated": len(annotated),
    }


def eval_aliases(novel_name: str) -> dict | None:
    """Evaluate alias resolution quality."""
    data = _load_annotation(f"annotate_aliases_{novel_name}.json")
    if not data:
        return None

    groups = data.get("alias_groups", [])
    annotated = [g for g in groups if g.get("is_correct_grouping") is not None]
    if not annotated:
        return {"status": "not_annotated", "total": len(groups)}

    correct = sum(1 for g in annotated if g["is_correct_grouping"] is True)
    wrong_aliases_total = sum(len(g.get("wrong_aliases", [])) for g in annotated)
    missing_aliases_total = sum(len(g.get("missing_aliases", [])) for g in annotated)

    return {
        "group_accuracy": round(correct / len(annotated), 4) if annotated else 0.0,
        "correct_groups": correct,
        "annotated_groups": len(annotated),
        "wrong_aliases_found": wrong_aliases_total,
        "missing_aliases_found": missing_aliases_total,
    }


def eval_topology(novel_id: str, novel_name: str) -> dict | None:
    """Evaluate location hierarchy using golden standard."""
    # Map novel names to golden standard files
    golden_map = {
        "journey_to_west": "golden_standard_journey_to_west.json",
        "dream_of_red_chamber": "golden_standard_dream_of_red_chamber.json",
        "water_margin": "golden_standard_water_margin.json",
    }
    golden_file = golden_map.get(novel_name)
    if not golden_file:
        return None

    golden_path = FIXTURES_DIR / golden_file
    if not golden_path.exists():
        return None

    with open(golden_path, encoding="utf-8") as f:
        golden_data = json.load(f)

    rows = _query(
        "SELECT structure_json FROM analyzer_world_structures WHERE novel_id = $1",
        novel_id,
    )
    if not rows:
        return None

    ws = rows[0]["structure_json"]
    predicted = ws.get("location_parents", {})

    return compute_topology_metrics(predicted, golden_data["locations"])


def eval_efficiency(novel_id: str) -> dict | None:
    """Collect processing efficiency metrics from DB."""
    task_rows = _query(
        "SELECT timing_summary FROM analyzer_analysis_tasks "
        "WHERE novel_id = $1 ORDER BY updated_at DESC LIMIT 1",
        novel_id,
    )
    task_row = task_rows[0] if task_rows else None

    # 成本数据已并入 analyzer_chapter_facts(迁移后无独立 cost_tracking 表)
    cost_rows = _query(
        "SELECT SUM(input_tokens), SUM(output_tokens), SUM(cost_usd), COUNT(*) "
        "FROM analyzer_chapter_facts WHERE novel_id = $1",
        novel_id,
    )[0]

    ch_count = _query(
        "SELECT COUNT(*) FROM analyzer_chapter_facts WHERE novel_id = $1",
        novel_id,
    )[0][0]

    result = {"chapters_analyzed": ch_count}

    if task_row and task_row["timing_summary"]:
        timing = task_row["timing_summary"]
        if isinstance(timing, dict):
            total_ms = timing.get("total_ms") or timing.get("elapsed_ms", 0)
            if total_ms:
                result["total_time_s"] = round(total_ms / 1000, 1)
                result["avg_chapter_time_s"] = round(total_ms / 1000 / ch_count, 1) if ch_count else 0

    if cost_rows and cost_rows[0]:
        result["total_input_tokens"] = cost_rows[0]
        result["total_output_tokens"] = cost_rows[1]
        result["total_cost_usd"] = round(cost_rows[2], 4) if cost_rows[2] else None
        result["avg_tokens_per_chapter"] = round(
            (cost_rows[0] + cost_rows[1]) / ch_count
        ) if ch_count else 0

    return result


def run_dashboard(novel_id: str, novel_name: str) -> dict:
    """Run full evaluation dashboard for a novel."""
    results = {
        "novel": novel_name,
        "novel_id": novel_id,
        "characters": eval_characters(novel_name),
        "relations": eval_relations(novel_name),
        "aliases": eval_aliases(novel_name),
        "topology": eval_topology(novel_id, novel_name),
        "efficiency": eval_efficiency(novel_id),
    }
    return results


def print_dashboard(results: dict) -> None:
    """Pretty-print dashboard results."""
    print(f"\n{'='*60}")
    print(f"  EVALUATION DASHBOARD: {results['novel']}")
    print(f"{'='*60}")

    for dim_name, dim_data in results.items():
        if dim_name in ("novel", "novel_id"):
            continue
        print(f"\n--- {dim_name.upper()} ---")
        if dim_data is None:
            print("  (no data / no golden standard)")
        elif isinstance(dim_data, dict):
            for k, v in dim_data.items():
                if k.startswith("_"):
                    continue
                print(f"  {k}: {v}")
        else:
            print(f"  {dim_data}")


if __name__ == "__main__":
    import sys

    # 按书名从 analyzer_novels 解析 id(不再硬编码 UUID)
    title_map = {
        "journey_to_west": "西游记",
        "dream_of_red_chamber": "红楼梦",
        "water_margin": "水浒传",
    }
    novels = {}
    for name, title in title_map.items():
        rows = _query("SELECT id FROM analyzer_novels WHERE title = $1 LIMIT 1", title)
        if rows:
            novels[name] = rows[0][0]

    if len(sys.argv) > 1:
        target = sys.argv[1]
        if target in novels:
            r = run_dashboard(novels[target], target)
            print_dashboard(r)
        else:
            print(f"Unknown novel. Available: {list(novels.keys())}")
    else:
        for name, nid in novels.items():
            r = run_dashboard(nid, name)
            print_dashboard(r)
