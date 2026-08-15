"""Replay deterministic fixes over existing extraction data to verify effect."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from collections import Counter
from sqlalchemy import text

from app.core.database import SessionLocal
from src.extraction.post_validate import apply_deterministic_fixes
from src.models.chapter_fact import ChapterFact

NOVEL_ID = "19"


def main() -> None:
    with SessionLocal() as db:
        rows = db.execute(text(
            "SELECT chapter_id, fact_json FROM analyzer_chapter_facts WHERE novel_id=:n"
        ), {"n": NOVEL_ID}).fetchall()

    before_types = Counter()
    after_types = Counter()
    before_locs = after_locs = 0
    contains_before = contains_after = 0
    for _cid, fact_json in rows:
        fact = ChapterFact.model_validate(fact_json)
        before_types.update(r.relation_type for r in fact.relationships)
        contains_before += sum(1 for s in fact.spatial_relationships if s.relation_type == "contains")
        before_locs += len(fact.locations)
        apply_deterministic_fixes(fact)
        after_types.update(r.relation_type for r in fact.relationships)
        contains_after += sum(1 for s in fact.spatial_relationships if s.relation_type == "contains")
        after_locs += len(fact.locations)

    print(f"【回放 {len(rows)} 章真实数据】")
    print(f"\n地点数: {before_locs} → {after_locs}（过滤 {before_locs - after_locs} 个描述性短语）")
    print(f"contains 数: {contains_before}（方向交换的在日志中）")
    print(f"\n关系类型种类: {len(before_types)} → {len(after_types)}")
    print("\n【归一化对照】（ad-hoc → 标准）")
    for t, c in sorted(before_types.items(), key=lambda x: -x[1]):
        if t not in after_types and c > 0:
            print(f"  {t}({c}) → 已映射/丢弃")


if __name__ == "__main__":
    main()
