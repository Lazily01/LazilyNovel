"""Alembic 迁移冒烟测试（integration，默认跳过）。

验证两件事：
1. 空库 `alembic upgrade head` 一路成功（迁移链无断裂 / 依赖错误）
2. 迁移产物与 Base.metadata 无漂移（模型改了却漏写迁移，在这里暴露）

运行方式（需要真实 Postgres + pgvector 扩展）：

    TEST_POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:5432/lazilynovel_migtest \
    .venv/bin/python -m pytest tests/test_alembic_smoke.py -m integration -v

警告：该 URL 指向的库会被清空重建（DROP SCHEMA public CASCADE），
不要指向正在使用的开发库。
"""
from __future__ import annotations

import os

import pytest

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not TEST_POSTGRES_URL,
        reason="TEST_POSTGRES_URL 未设置：需要真实 Postgres（含 pgvector）才能跑迁移冒烟",
    ),
]


def _reset_database(url: str) -> None:
    """清空目标库：重建 public schema + 卸载 vector 扩展，等价于空库。"""
    from sqlalchemy import create_engine, text

    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            conn.execute(text("DROP EXTENSION IF EXISTS vector"))
    finally:
        engine.dispose()


def _op_table(op) -> str:
    """提取 op 涉及的表名（op 可能是类实例 / tuple / 嵌套 list）。

    - remove_table / add_table：op[1] 是 Table → .name
    - remove_index / add_index：op[1] 是 Index → .table.name
    - 嵌套列表（如 modify_comment）：首元素 tuple 的第 3 位是表名
    """
    if isinstance(op, tuple) and len(op) >= 2:
        target = op[1]
        if hasattr(target, "table"):
            return getattr(target.table, "name", "") or ""
        return getattr(target, "name", "") or ""
    if isinstance(op, list) and op:
        inner = op[0]
        if isinstance(inner, tuple) and len(inner) > 2:
            return inner[2] or ""
        return ""
    return getattr(op, "table_name", "") or ""


def test_upgrade_head_matches_models(monkeypatch):
    """空库 upgrade head → 产物与 ORM 元数据逐项比对，零漂移。

    analyzer_* 表由迁移管理、分析引擎用 asyncpg 裸 SQL 访问（不走 ORM），
    不在 Base.metadata 中，比对时排除。
    """
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    import app.models  # noqa: F401  注册全部模型到 Base.metadata
    from app.core.config import settings
    from app.core.database import Base

    _reset_database(TEST_POSTGRES_URL)

    cfg = Config()
    cfg.set_main_option("script_location", "alembic")
    # env.py 会用 settings.database_url 覆盖 URL，这里把两处都指向测试库
    monkeypatch.setattr(settings, "database_url", TEST_POSTGRES_URL)
    cfg.set_main_option("sqlalchemy.url", TEST_POSTGRES_URL)

    command.upgrade(cfg, "head")

    engine = create_engine(TEST_POSTGRES_URL)
    try:
        with engine.connect() as conn:
            migration_ctx = MigrationContext.configure(conn)
            diff = [op for op in compare_metadata(migration_ctx, Base.metadata)
                    if not _op_table(op).startswith("analyzer_")]
        assert diff == [], (
            "迁移产物与 Base.metadata 漂移："
            + "; ".join(f"{repr(op)[:120]}" for op in diff)
        )
    finally:
        engine.dispose()
