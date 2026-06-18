"""
pytest 全局 fixture。

设计原则：
- 测试默认走 SQLite in-memory（不依赖外部 DB / Neo4j）
- 关闭 graphiti（避免 Neo4j 连不上时所有 import 都炸）
- 每个测试独立 client，可被并发跑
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

import pytest  # noqa: E402
