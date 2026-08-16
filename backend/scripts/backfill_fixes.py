"""把确定性修复回灌到已抽取的存量数据（不需要重抽）。

对指定 novel 的所有 ChapterFact 跑 apply_deterministic_fixes 并写回 DB。
用于：修复规则上线后，让旧数据立即获得修复效果（别名清洗/组织过滤等）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

import argparse
import json

from sqlalchemy import text

from app.core.database import SessionLocal
from src.extraction.post_validate import apply_deterministic_fixes
from src.models.chapter_fact import ChapterFact


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("novel_id", help="analyzer novel_id 或主应用 story_id")
    args = parser.parse_args()

    nid = args.novel_id
    with SessionLocal() as db:
        rows = db.execute(text(
            "SELECT chapter_id, fact_json FROM analyzer_chapter_facts WHERE novel_id=:n"
        ), {"n": nid}).fetchall()
        if not rows:
            print(f"novel {nid} 无数据")
            return

        # 全书级组织名集合（跨章过滤：组织在任何章都不该是人物）
        novel_orgs: set[str] = set()
        for _cid, fact_json in rows:
            for o in fact_json.get("org_events", []):
                if o.get("org_name"):
                    novel_orgs.add(o["org_name"])

        updated = 0
        for chapter_id, fact_json in rows:
            fact = ChapterFact.model_validate(fact_json)
            if novel_orgs:
                before = len(fact.characters)
                fact.characters = [
                    c for c in fact.characters if c.name not in novel_orgs
                ]
                if len(fact.characters) != before:
                    print(f"  chapter {fact.chapter_id}: 移除组织名人物 {before - len(fact.characters)} 个")
            fixed = apply_deterministic_fixes(fact)
            db.execute(
                text(
                    "UPDATE analyzer_chapter_facts SET fact_json=CAST(:f AS jsonb) "
                    "WHERE novel_id=:n AND chapter_id=:c"
                ),
                {"f": json.dumps(fixed.model_dump(), ensure_ascii=False), "n": nid, "c": chapter_id},
            )
            updated += 1
        db.commit()
        print(f"已回灌 {updated} 章确定性修复（含全书级组织过滤）")


if __name__ == "__main__":
    main()
