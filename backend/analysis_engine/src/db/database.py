"""analyzer 数据库连接层：主应用 Postgres（异步 ORM）。

引擎与主应用共享 Postgres：
- 表结构由 Alembic 管理（analyzer_* 前缀，见迁移 a9e8f7c6b5d4）；
- ORM 模型在 app.models.analyzer（与主应用共享 Base.metadata，
  迁移冒烟测试把引擎表也纳入零漂移保障）；
- 引擎统一经 async_session 读写 analyzer_* 表，不再有裸 SQL 层；
- 正文唯一来源仍是主应用 chapters 表（见 main_app_bridge）。

连接 URL 复用主应用 settings.database_url，把 postgresql:// 前缀换成
postgresql+asyncpg:// 以走 asyncpg 驱动。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from shared.config import settings


def _async_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://"):]
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql+asyncpg://" + url[len("postgresql+psycopg2://"):]
    return url


_engine_options = (
    {"poolclass": NullPool}
    if settings.app_env == "test"
    else {"pool_pre_ping": True}
)
engine = create_async_engine(_async_url(settings.database_url), **_engine_options)

# ORM 会话工厂：引擎统一经 async_session 读写 analyzer_* 表。
async_session = async_sessionmaker(engine, expire_on_commit=False)


def model_to_dict(obj, *, exclude: tuple[str, ...] = ()) -> dict:
    """ORM 实例 → dict（按模型列名；Row 也兼容）。

    保持 store 对外返回 dict 的契约，字段名与裸 SQL 时代一致。
    """
    if obj is None:
        return {}
    if hasattr(obj, "_mapping"):
        return {k: v for k, v in obj._mapping.items() if k not in exclude}
    table = getattr(type(obj), "__table__", None)
    keys = table.columns.keys() if table is not None else obj.__dict__.keys()
    return {k: getattr(obj, k) for k in keys if k not in exclude}
