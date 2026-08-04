"""
pytest 全局 fixture。

设计原则：
- 测试默认走 SQLite in-memory（不依赖外部 DB / Neo4j）
- 关闭 graphiti（避免 Neo4j 连不上时所有 import 都炸）
- 内存库用 StaticPool 共享单一连接：TestClient 请求与 fixture 建表
  在同一连接上，集成测试（TestClient）才能工作
"""
from __future__ import annotations

import os

# 必须在 import app 之前设置 env，让 settings 加载到测试用配置。
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("GRAPHITI_ENABLED", "false")
# Fernet 密钥：测试用固定值，便于断言加密结果可解密
os.environ.setdefault("SECRET_KEY", "test-secret-key-do-not-use-in-real-deployments")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core import database  # noqa: E402

# 内存库共享单一连接：TestClient（独立线程）与 fixture 建表必须在同一库。
# 在 conftest 阶段替换 engine（早于任何测试模块 import app），
# 后续 `from app.core.database import engine` 拿到的都是这个 StaticPool 引擎。
if os.environ.get("DATABASE_URL", "").startswith("sqlite:///:memory:"):
    database.engine = database.create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    database.SessionLocal.configure(bind=database.engine)
