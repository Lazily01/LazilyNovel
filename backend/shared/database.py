"""
SQLAlchemy 引擎 + Session 工厂（shared 层：主应用与分析引擎共用的数据底座）。

归属说明：本模块原先在 app/core/database.py。分析引擎（analysis_engine/src）
需要同一份 engine / SessionLocal / Base，而引擎不允许反向 import app.*（见
docs/adr/ADR-0001-decouple-analysis-engine.md），因此数据底座物理下沉到
shared/。app/core/database.py 通过 sys.modules 别名指向本模块，行为完全一致。

- 多人并发：连接池调优（pool_size / overflow / pre_ping / recycle）
- 不再做手写迁移（_migrate）—— 用 Alembic
- 不再做数据清洗（_cleanup_*）—— 应该在迁移脚本里做一次性处理
"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from shared.config import settings

# shared 层不依赖 app.core.logging（那是应用侧设施），用标准 logging。
# 日志行为（格式/handler）由应用侧 logging 配置统一接管。
import logging

logger = logging.getLogger("shared.database")


def _build_engine_kwargs() -> dict:
    kwargs: dict = {
        "echo": False,
        "pool_pre_ping": settings.db_pool_pre_ping,
        "pool_recycle": settings.db_pool_recycle,
    }
    if settings.is_sqlite:
        # SQLite 不支持池的并发：connect_args + 简单池
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_size"] = settings.db_pool_size
        kwargs["max_overflow"] = settings.db_max_overflow
    return kwargs


engine = create_engine(settings.database_url, **_build_engine_kwargs())

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """所有 ORM 模型的基类（主应用业务模型与分析引擎模型共用）。"""

    pass


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：每请求一个 Session，结束自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
