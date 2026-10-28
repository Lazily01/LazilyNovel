from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.deps import ensure_local_user
from shared.models.user import User, UserRole


def test_empty_database_gets_one_local_author_without_changing_existing_profile():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        ensure_local_user(db)
        user = db.get(User, 1)
        assert user.role == UserRole.admin
        assert user.password_hash and user.password_hash != 'local'
        user.nickname = '作者自己的昵称'
        db.commit()
        original_hash = user.password_hash
        ensure_local_user(db)
        assert db.query(User).count() == 1
        assert user.nickname == '作者自己的昵称' and user.password_hash == original_hash
