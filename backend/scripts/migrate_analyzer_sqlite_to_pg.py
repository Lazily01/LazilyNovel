"""analyzer 数据一次性迁移:SQLite → Postgres。

把 ~/.ai-reader-v2/data.db 的全部数据迁入主应用 Postgres 的 analyzer_* 表
(表结构由 alembic 迁移 a9e8f7c6b5d4 创建)。

特性:
- 幂等:每次运行先 TRUNCATE 目标表再插入,可安全重跑;
- 保留原 id 值(chapters.id 被 chapter_facts.chapter_id 引用),
  插入后重置序列;
- JSON 列从 TEXT 转为 JSONB(json.loads 后以对象写入);
- novels.story_id 回填:novel_id 为纯数字且存在于主应用 stories 表的,
  关联 story_id,legacy uuid 保持 NULL;
- 结束输出逐表行数对比(SQLite vs Postgres),不一致非零退出。

用法:
  cd backend && .venv/bin/python scripts/migrate_analyzer_sqlite_to_pg.py \
      [--sqlite ~/.ai-reader-v2/data.db] [--check-only]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sqlalchemy as sa
from sqlalchemy import text

# SQLite 表名 → (PG 表名, JSON 列集合, 布尔列集合, 自增主键列)
_TABLES: dict[str, tuple[str, set[str], set[str], str | None]] = {
    "novels": ("analyzer_novels", set(), {"is_sample"}, None),
    "chapters": ("analyzer_chapters", set(), {"is_excluded"}, "id"),
    "chapter_facts": (
        "analyzer_chapter_facts",
        {"fact_json", "scenes_json"},
        {"is_truncated"},
        "id",
    ),
    "conversations": ("analyzer_conversations", set(), set(), None),
    "messages": ("analyzer_messages", {"sources_json"}, set(), "id"),
    "user_state": ("analyzer_user_state", set(), set(), None),
    "bookmarks": ("analyzer_bookmarks", set(), set(), "id"),
    "analysis_tasks": ("analyzer_analysis_tasks", {"timing_summary"}, set(), None),
    "map_layouts": (
        "analyzer_map_layouts",
        {"layout_json", "satisfaction_json"},
        set(),
        None,
    ),
    "map_user_overrides": ("analyzer_map_user_overrides", set(), set(), None),
    "world_structures": (
        "analyzer_world_structures",
        {"structure_json", "source_chapters"},
        set(),
        None,
    ),
    "layer_layouts": ("analyzer_layer_layouts", {"layout_json"}, set(), None),
    "world_structure_overrides": (
        "analyzer_world_structure_overrides",
        {"override_json"},
        set(),
        "id",
    ),
    "entity_overrides": (
        "analyzer_entity_overrides",
        {"override_json"},
        set(),
        "id",
    ),
    "entity_dictionary": ("analyzer_entity_dictionary", {"aliases"}, set(), "id"),
    "app_settings": ("analyzer_app_settings", set(), set(), None),
    "usage_events": ("analyzer_usage_events", {"metadata"}, set(), "id"),
    "benchmark_records": (
        "analyzer_benchmark_records",
        {"quality_detail"},
        set(),
        "id",
    ),
    "hierarchy_snapshots": (
        "analyzer_hierarchy_snapshots",
        {"snapshot_json", "metrics_json"},
        set(),
        None,
    ),
}

# 迁移顺序:novels 最先(被外键引用),chapters 先于 chapter_facts
_ORDER = [
    "novels",
    "chapters",
    "chapter_facts",
    "conversations",
    "messages",
    "user_state",
    "bookmarks",
    "analysis_tasks",
    "map_layouts",
    "map_user_overrides",
    "world_structures",
    "layer_layouts",
    "world_structure_overrides",
    "entity_overrides",
    "entity_dictionary",
    "app_settings",
    "usage_events",
    "benchmark_records",
    "hierarchy_snapshots",
]


def _convert_row(table: str, row: tuple, columns: list[str]) -> dict:
    """按列定义把 SQLite 行转换为 PG 可接受的 dict。

    JSON 列保持字符串原样,由 INSERT 语句里的 ::jsonb cast 完成转换
    (psycopg2 无法直接适配 dict);布尔列 INTEGER 0/1 → bool。
    """
    _, json_cols, bool_cols, _ = _TABLES[table]
    result = dict(zip(columns, row))
    for col in json_cols:
        if col in result and result[col] is not None:
            # 仅校验 JSON 合法性,内容仍以字符串传递
            json.loads(result[col])
    for col in bool_cols:
        if col in result and result[col] is not None:
            result[col] = bool(result[col])
    return result


def _sqlite_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def migrate(sqlite_path: Path, check_only: bool = False) -> int:
    from app.core.database import engine

    if not sqlite_path.exists():
        print(f"[error] SQLite 文件不存在: {sqlite_path}")
        return 2

    sqlite = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    sqlite.execute("PRAGMA query_only = ON")

    report: dict[str, tuple[int, int, int]] = {}
    try:
        with engine.begin() as pg:
            if check_only:
                print("[check] 只读校验模式:仅对比行数,不写数据")
            else:
                # 幂等:先清空全部目标表(显式列出,无 FK 的表
                # 如 app_settings 不在 novels 的级联链上)
                all_pg_tables = [t[0] for _, t in sorted(_TABLES.items())]
                pg.execute(
                    text(f"TRUNCATE {', '.join(all_pg_tables)} CASCADE")
                )

            valid_novel_ids: set[str] = set()
            valid_conversation_ids: set[str] = set()

            for table in _ORDER:
                pg_table, json_cols, _, id_col = _TABLES[table]
                columns = _sqlite_columns(sqlite, table)
                sqlite_count = sqlite.execute(
                    f"SELECT COUNT(*) FROM {table}"
                ).fetchone()[0]

                pg_count = 0
                if not check_only:
                    rows = sqlite.execute(
                        f"SELECT {', '.join(columns)} FROM {table}"
                    ).fetchall()
                    # 孤儿清洗:SQLite 时代 FK 未全程强制,存在引用已删除
                    # 小说的残留行(如 hierarchy_snapshots)。跳过并计数。
                    skipped = 0
                    if "novel_id" in columns and table != "novels":
                        idx = columns.index("novel_id")
                        kept = [r for r in rows if r[idx] in valid_novel_ids]
                        skipped = len(rows) - len(kept)
                        rows = kept
                    if table == "messages" and "conversation_id" in columns:
                        idx = columns.index("conversation_id")
                        kept = [r for r in rows if r[idx] in valid_conversation_ids]
                        skipped += len(rows) - len(kept)
                        rows = kept
                    if skipped:
                        print(
                            f"[skip] {table}: 跳过 {skipped} 行孤儿数据 "
                            f"(引用不存在的小说/对话)"
                        )

                    if rows:
                        value_sql = ", ".join(
                            f"CAST(:{c} AS jsonb)" if c in json_cols else f":{c}"
                            for c in columns
                        )
                        stmt = sa.text(
                            f"INSERT INTO {pg_table} "
                            f"({', '.join(columns)}) VALUES ({value_sql})"
                        )
                        pg.execute(
                            stmt,
                            [_convert_row(table, r, columns) for r in rows],
                        )
                    # 重置序列,避免显式 id 插入后自增冲突
                    if id_col:
                        pg.execute(
                            text(
                                "SELECT setval(pg_get_serial_sequence(:t, :c), "
                                "COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) "
                                f"FROM {pg_table}"
                            ),
                            {"t": pg_table, "c": id_col},
                        )
                    pg_count = pg.execute(
                        text(f"SELECT COUNT(*) FROM {pg_table}")
                    ).scalar()
                else:
                    pg_count = pg.execute(
                        text(f"SELECT COUNT(*) FROM {pg_table}")
                    ).scalar()

                if table == "novels":
                    valid_novel_ids = set(
                        pg.execute(text("SELECT id FROM analyzer_novels")).scalars()
                    )
                elif table == "conversations":
                    valid_conversation_ids = set(
                        pg.execute(
                            text("SELECT id FROM analyzer_conversations")
                        ).scalars()
                    )

                report[table] = (sqlite_count, pg_count, skipped if not check_only else 0)

            if not check_only:
                _backfill_story_ids(pg)

        print(f"{'SQLite表':<28} {'SQLite':>8} {'Postgres':>8} {'状态'}")
        all_ok = True
        for table in _ORDER:
            src, dst, skipped = report[table]
            if src == dst:
                status = "OK"
            elif src - dst == skipped and skipped:
                status = f"OK(-{skipped}孤儿)"
            else:
                status = "MISMATCH"
                all_ok = False
            print(f"{table:<28} {src:>8} {dst:>8} {status}")
        return 0 if all_ok else 1
    finally:
        sqlite.close()


def _backfill_story_ids(pg: sa.engine.Connection) -> None:
    """novel_id 为纯数字(主应用 Story.id 镜像)的行,回填 story_id 外键。"""
    numeric_ids = pg.execute(
        text(
            "SELECT id FROM analyzer_novels "
            "WHERE id ~ '^[0-9]+$'"
        )
    ).scalars().all()
    for novel_id in numeric_ids:
        story_id = int(novel_id)
        exists = pg.execute(
            text("SELECT 1 FROM stories WHERE id = :sid"), {"sid": story_id}
        ).scalar()
        if exists:
            pg.execute(
                text(
                    "UPDATE analyzer_novels SET story_id = :sid WHERE id = :nid"
                ),
                {"sid": story_id, "nid": novel_id},
            )
            print(f"[backfill] analyzer_novels.id={novel_id} -> stories.id={story_id}")
        else:
            print(f"[warn] analyzer_novels.id={novel_id} 是数字但 stories 无对应行,story_id 留 NULL")


def main() -> int:
    parser = argparse.ArgumentParser(description="analyzer SQLite → Postgres 迁移")
    parser.add_argument("--sqlite", default=str(Path.home() / ".ai-reader-v2" / "data.db"))
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    return migrate(Path(args.sqlite), args.check_only)


if __name__ == "__main__":
    sys.exit(main())
