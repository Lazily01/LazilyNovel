"""reorder SQLite 兼容路径测试：与 PG DEFERRED 路径语义等价（happy path）。

SQLite 不支持 DEFERRABLE UNIQUE，走两阶段写（100000+ 中间态 + 目标值）。
这里锁定等价行为：重排后编号连续、无残留、幂等、跨卷移动正确；
重复目标编号同样被唯一约束拒绝（IntegrityError）。
PG 专属的 DEFERRED 单事务语义见 tests/test_postgres_integration.py。
"""
from __future__ import annotations

import pytest

from app.core.database import Base, SessionLocal, engine
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from shared.models.user import User, UserRole, UserStatus
from app.services import story_service


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    session.query(Chapter).delete()
    session.query(Volume).delete()
    session.query(Story).delete()
    session.query(User).delete()
    session.commit()
    yield session
    session.rollback()
    session.close()


def _seed(db) -> tuple[Story, list[Volume], list[Chapter]]:
    user = User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active)
    db.add(user)
    db.flush()
    story = Story(title="测试作品", user_id=1)
    db.add(story)
    db.flush()
    vols = [Volume(story_id=story.id, volume_number=i, title=f"第{i}卷") for i in (1, 2, 3)]
    db.add_all(vols)
    db.flush()
    chapters = [
        Chapter(story_id=story.id, volume_id=vols[0].id, chapter_number=i, title=f"第{i}章", novel_content="<p>x</p>")
        for i in (1, 2, 3)
    ] + [
        Chapter(story_id=story.id, volume_id=vols[1].id, chapter_number=i, title=f"第{i}章", novel_content="<p>x</p>")
        for i in (4, 5, 6)
    ]
    db.add_all(chapters)
    db.commit()
    return story, vols, chapters


def test_reorder_volumes_contiguous_no_dirty_numbers(db):
    """乱序重排 → 编号连续 1..N，无 100000+ 残留。"""
    story, vols, _ = _seed(db)

    story_service.reorder_volumes(
        db, story.id,
        [
            {"id": vols[0].id, "volume_number": 3},
            {"id": vols[1].id, "volume_number": 1},
            {"id": vols[2].id, "volume_number": 2},
        ],
    )

    rows = db.query(Volume).filter(Volume.story_id == story.id).all()
    assert sorted(v.volume_number for v in rows) == [1, 2, 3]
    assert all(v.volume_number < 100000 for v in rows), "不允许出现两阶段写的 100000+ 脏编号"


def test_reorder_volumes_idempotent(db):
    """同一目标顺序重排两次 → 结果不变且仍合法。"""
    story, vols, _ = _seed(db)

    items = [
        {"id": vols[0].id, "volume_number": 2},
        {"id": vols[1].id, "volume_number": 3},
        {"id": vols[2].id, "volume_number": 1},
    ]
    story_service.reorder_volumes(db, story.id, items)
    story_service.reorder_volumes(db, story.id, items)

    by_id = {v.id: v.volume_number for v in db.query(Volume).filter(Volume.story_id == story.id).all()}
    assert by_id == {vols[0].id: 2, vols[1].id: 3, vols[2].id: 1}


def test_reorder_chapters_cross_volume(db):
    """章节跨卷移动：编号连续 + volume_id 归属正确。"""
    story, vols, chapters = _seed(db)
    v1, v2, v3 = vols
    c1, c2, c3, c4, c5, c6 = chapters

    story_service.reorder_chapters(
        db, story.id,
        [
            {"id": c1.id, "volume_id": v1.id, "chapter_number": 1},
            {"id": c4.id, "volume_id": v1.id, "chapter_number": 2},
            {"id": c2.id, "volume_id": v2.id, "chapter_number": 3},
            {"id": c5.id, "volume_id": v2.id, "chapter_number": 4},
            {"id": c3.id, "volume_id": v3.id, "chapter_number": 5},
            {"id": c6.id, "volume_id": v3.id, "chapter_number": 6},
        ],
    )

    rows = db.query(Chapter).filter(Chapter.story_id == story.id).all()
    by_id = {c.id: (c.chapter_number, c.volume_id) for c in rows}
    assert by_id == {
        c1.id: (1, v1.id), c4.id: (2, v1.id),
        c2.id: (3, v2.id), c5.id: (4, v2.id),
        c3.id: (5, v3.id), c6.id: (6, v3.id),
    }
    assert sorted(c.chapter_number for c in rows) == [1, 2, 3, 4, 5, 6]


def test_reorder_volumes_duplicate_target_rejected(db):
    """重复目标编号：唯一约束拒绝（SQLite 两阶段写也逃不掉最终校验）。"""
    from sqlalchemy.exc import IntegrityError

    story, vols, _ = _seed(db)

    with pytest.raises(IntegrityError):
        story_service.reorder_volumes(
            db, story.id,
            [
                {"id": vols[0].id, "volume_number": 1},
                {"id": vols[1].id, "volume_number": 1},
                {"id": vols[2].id, "volume_number": 2},
            ],
        )
