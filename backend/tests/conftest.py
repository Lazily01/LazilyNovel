"""
pytest 全局 fixture。

设计原则：
- 测试默认走 SQLite in-memory（不依赖外部服务）
- 内存库用 StaticPool 共享单一连接：TestClient 请求与 fixture 建表
  在同一连接上，集成测试（TestClient）才能工作
"""
from __future__ import annotations

import os

# 必须在 import app 之前设置 env，让 settings 加载到测试用配置。
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
# Fernet 密钥：测试用固定值，便于断言加密结果可解密
os.environ.setdefault("SECRET_KEY", "test-secret-key-do-not-use-in-real-deployments")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
# 隔离开发者本地 .env，确保默认测试套系始终按 legacy 默认口径稳定运行
os.environ.setdefault("LAZILY_OUTLINE_ENGINE", "legacy")
os.environ.setdefault("LAZILY_PROSE_ENGINE", "legacy")

from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core import database  # noqa: E402
from app.core.analysis_engine import ensure_analysis_engine_importable  # noqa: E402

# Tests must work in a clean requirements-dev environment, without an unrelated
# editable installation of analysis_engine left over on a developer's machine.
ensure_analysis_engine_importable()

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

    # analysis_engine 的 async engine 在 import 时创建（懒连接，不真连库）。
    # sqlite 测试环境下把 settings.database_url 指向 asyncpg 测试 URL，
    # 让 consistency_service 等模块可正常 import；测试内会自行
    # monkeypatch 其函数（见 test_conversation_tools.py / test_extraction_quality.py）。
    from app.core.config import settings as _settings

    _settings.database_url = "postgresql+asyncpg://test:test@localhost:5432/test"


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_task_ledger(tmp_path, request):
    """Application lifespan tests must never recover real development tasks."""
    if request.module.__name__.endswith('test_config_paths'):
        # These read-only tests deliberately inspect the configured path.
        yield
        return
    from app.services import task_manager

    # Use a separate patch context so tests which inject database failures keep
    # their original fixture teardown order.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(task_manager, "TASKS_DIR", tmp_path / "tasks")
        patch.setenv("TASKS_LOCAL_ROOT", str(tmp_path / "tasks"))
        yield


@pytest.fixture(autouse=True)
def _isolate_usage_scope():
    """每个用例结束后清掉用量归属，别让它漏给下一个用例。

    写作链路（tool_write/modes/chapter_repair）就是靠 contextvar 声明「这笔钱记在
    哪一章」的，而它的生命周期是**整个任务**，没有人为它退出——同一进程里跑整套测试
    时，上一个用例留下的归属会串到下一个用例的账上（表现为「无归属」断言莫名拿到
    第 3 章的 scope）。这里替它兜底：用例边界即清空。
    """
    yield
    from app.services.usage_tracker import usage_scope_ctx

    usage_scope_ctx.set(None)
