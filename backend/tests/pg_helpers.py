"""PG 集成测试共享工具：幂等 upgrade head + async_session 重绑。

引擎各 store 模块在导入期 `from src.db.database import async_session`，
模块级绑定不会被 database 模块的 monkeypatch 影响——测试必须逐个模块
重绑 async_session 到指向 TEST_POSTGRES_URL 的引擎。
"""
from __future__ import annotations

import types

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def async_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://"):]
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql+asyncpg://" + url[len("postgresql+psycopg2://"):]
    return url


def bind_test_sessions(monkeypatch, pg_url: str, modules: list[types.ModuleType]) -> None:
    """重绑 modules（含 database 模块本身）的 async_session 到测试库引擎。

    NullPool：pytest-asyncio 每个用例一个事件循环，跨循环复用 asyncpg
    连接会报 attached to a different loop，禁用连接池规避。
    """
    from sqlalchemy.pool import NullPool

    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.db import database as db_mod

    engine = create_async_engine(async_url(pg_url), pool_pre_ping=True, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    for mod in modules + [db_mod]:
        # raising=False：部分模块没有模块级 async_session 名字（函数内导入），
        # 注入后它们的函数内 `from src.db.database import async_session`
        # 仍走 database 模块——db_mod 已重绑，两条路径都覆盖。
        monkeypatch.setattr(mod, "async_session", factory, raising=False)


def upgrade_head(monkeypatch, pg_url: str) -> None:
    """幂等 upgrade head（已升级时空操作）。"""
    from alembic import command
    from alembic.config import Config

    from app.core.config import settings

    monkeypatch.setattr(settings, "database_url", pg_url)
    cfg = Config()
    cfg.set_main_option("script_location", "alembic")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
