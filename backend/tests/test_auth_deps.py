"""
鉴权依赖测试 —— 当前是单用户硬编码模式（_SINGLE_USER_ID = 1）。

这里测试的是"行为契约"：
- 用户 id=1 存在 → 返回 User
- 用户 id=1 不存在 → 抛 Unauthorized

未来恢复多用户时，这些测试应该改成"测 JWT 解析 / cookie 读取 / 不存在用户被拒"。

注：直接 `from app.deps import get_current_user` 会拉 PIL 等运行时依赖，因此用 importlib
旁路加载 deps.py 源码。后续把 deps.py 与 image_model 解耦后这段 stub 可以删掉。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

_BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_get_current_user():
    if str(_BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(_BACKEND_DIR))
    # 仅当真实包不可用时打 stub
    for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
        if stub_name in sys.modules:
            continue
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = type(sys)("stub")  # type: ignore[arg-type]
    spec = importlib.util.spec_from_file_location(
        "deps_under_test", _BACKEND_DIR / "app" / "deps.py"
    )
    if spec is None or spec.loader is None:
        pytest.skip("Cannot load deps.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except (ImportError, AttributeError) as exc:
        pytest.skip(f"deps.py import chain still missing dep: {exc}")
    return mod


from app.exceptions import Unauthorized
from shared.models.user import User
from app.models import Base


@pytest.fixture()
def session() -> Session:
    """每个测试一个独立 SQLite in-memory DB。"""
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="module")
def get_current_user():
    return _load_get_current_user().get_current_user


class TestGetCurrentUser:
    def test_returns_user_when_id_1_exists(self, session: Session, get_current_user):
        user = User(id=1, username="admin", email="admin@example.com", password_hash="x")
        session.add(user)
        session.commit()
        result = get_current_user(db=session)
        assert result.id == 1
        assert result.username == "admin"

    def test_raises_unauthorized_when_id_1_missing(self, session: Session, get_current_user):
        # session 是空的，没有 id=1 的用户
        with pytest.raises(Unauthorized):
            get_current_user(db=session)

    def test_other_users_present_does_not_help(self, session: Session, get_current_user):
        """即使有 id=2 的用户，get_current_user 仍要找 id=1。"""
        session.add(User(id=2, username="other", email="other@example.com", password_hash="x"))
        session.commit()
        with pytest.raises(Unauthorized):
            get_current_user(db=session)
