"""一次性迁移：清理预建空章（规划与实体分离的存量根治）。

删除所有无正文章节（每书保留章号最小的那章作为写作起点），
并清理外键依赖表中的相关行。运行前自动备份 chapters 表。
"""
from __future__ import annotations

from sqlalchemy import text

from app.core.database import SessionLocal

EMPTY_COND = """(novel_content IS NULL OR btrim(novel_content) = '' OR novel_content = '<p></p>')"""
DEP_TABLES = [
    "chat_messages",
    "manga_images",
    "manga_jobs",
    "usage_logs",
    "chapter_revisions",
    "analysis_results",
]


def main() -> None:
    with SessionLocal() as db:
        db.execute(text("CREATE TABLE IF NOT EXISTS chapters_backup_20260827 AS SELECT * FROM chapters"))
        target_ids = [
            r[0]
            for r in db.execute(text(
                f"""
                SELECT c.id FROM chapters c
                WHERE {EMPTY_COND}
                  AND c.chapter_number > (
                    SELECT min(c2.chapter_number) FROM chapters c2
                    WHERE c2.story_id = c.story_id
                  )
                """
            )).fetchall()
        ]
        print(f"待删空章: {len(target_ids)} 个")

        if not target_ids:
            print("没有需要清理的空章，退出。")
            return

        placeholders = ",".join(str(i) for i in target_ids)
        for table in DEP_TABLES:
            n = db.execute(text(
                f"DELETE FROM {table} WHERE chapter_id IN ({placeholders})"
            )).rowcount
            if n:
                print(f"  清理 {table}: {n} 行")
        deleted = db.execute(text(
            f"DELETE FROM chapters WHERE id IN ({placeholders})"
        )).rowcount
        print(f"删除空章: {deleted} 个")
        db.commit()

    # 每书剩余章数复查
    with SessionLocal() as db:
        rows = db.execute(text(
            "SELECT story_id, count(*) FROM chapters GROUP BY story_id ORDER BY story_id"
        )).fetchall()
        print("清理后各书章数:")
        for r in rows:
            print(f"  story {r[0]}: {r[1]} 章")


if __name__ == "__main__":
    main()
