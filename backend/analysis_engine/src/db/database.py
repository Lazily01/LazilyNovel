"""analyzer 数据库连接层:主应用 Postgres(异步)。

analyzer 原自带 SQLite(~/.ai-reader-v2/data.db,aiosqlite),现已统一到
主应用 Postgres:
- 表结构由 Alembic 管理(analyzer_* 前缀,见迁移 a9e8f7c6b5d4);
- 本模块提供异步 engine 与 get_connection();
- 正文唯一来源仍是主应用 chapters 表(见 main_app_bridge)。

连接 URL 复用主应用 settings.database_url,把 postgresql:// 前缀换成
postgresql+asyncpg:// 以走 asyncpg 驱动。
"""
from __future__ import annotations

from sqlalchemy import bindparam, text  # noqa: F401  (供 store 统一从此导入)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.core.config import settings


def _async_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://"):]
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql+asyncpg://" + url[len("postgresql+psycopg2://"):]
    return url


engine = create_async_engine(
    _async_url(settings.database_url),
    pool_pre_ping=True,
)


async def get_connection() -> AsyncConnection:
    """获取一个异步连接。调用方负责 close()。"""
    return await engine.connect()


def row_to_dict(row) -> dict | None:
    """SQLAlchemy Row → dict;None 透传。"""
    return dict(row._mapping) if row is not None else None


def jsonb_bind(sql: str, *json_names: str):
    """构造 text() 语句,并给指定参数绑定 JSONB 类型。

    通过 text() 执行时 SQLAlchemy 无法从 SQL 推断参数类型,直接传
    dict/list 会被 asyncpg 拒绝。为 JSONB 列参数显式绑定类型后,
    dict/list 自动序列化。用法:
        stmt = jsonb_bind("INSERT INTO t (a, payload) VALUES (:a, :payload)", "payload")
        await conn.execute(stmt, {"a": 1, "payload": {...}})
    """
    stmt = text(sql)
    for name in json_names:
        stmt = stmt.bindparams(bindparam(name, type_=JSONB()))
    return stmt
