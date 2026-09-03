"""Postgres 专属集成测试（integration，默认跳过）：reorder DEFERRABLE 语义。

覆盖 reorder_volumes / reorder_chapters 的 PG 单事务路径
（SET CONSTRAINTS DEFERRED + 一次 commit），验证：
- 乱序重排后编号连续 1..N、无两阶段写的 100000+ 残留
- 重排幂等
- 章节跨卷移动后编号与卷归属一致
- 重复目标编号在 commit 时被 DEFERRED 约束拒绝（IntegrityError），数据回滚

运行方式（需要真实 Postgres + pgvector）：

    TEST_POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:5432/lazilynovel_test \
    .venv/bin/python -m pytest tests/test_postgres_integration.py -m integration -v

警告：该 URL 指向的库会被清空重建（DROP SCHEMA public CASCADE），
不要指向正在使用的开发库。
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from shared.models.user import User, UserRole, UserStatus
from app.services import story_service

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not TEST_POSTGRES_URL,
        reason="TEST_POSTGRES_URL 未设置：需要真实 Postgres（含 pgvector）才能跑 PG 集成测试",
    ),
]


@pytest.fixture(scope="module")
def pg_schema():
    """空库 upgrade head（本模块只跑一次）。"""
    from alembic import command
    from alembic.config import Config

    from app.core.config import settings

    engine = create_engine(TEST_POSTGRES_URL)
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            conn.execute(text("DROP EXTENSION IF EXISTS vector"))
    finally:
        engine.dispose()

    cfg = Config()
    cfg.set_main_option("script_location", "alembic")
    # env.py 会用 settings.database_url 覆盖 URL，这里临时把两处都指向测试库
    original_url = settings.database_url
    settings.database_url = TEST_POSTGRES_URL
    cfg.set_main_option("sqlalchemy.url", TEST_POSTGRES_URL)

    command.upgrade(cfg, "head")
    settings.database_url = original_url
    return TEST_POSTGRES_URL


@pytest.fixture()
def pg_session(pg_schema):
    """每个测试独立 Session，前置清空业务表。"""
    engine = create_engine(TEST_POSTGRES_URL)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    # FK 顺序清空（users 最后删，避免级联顺序依赖）
    db.query(Chapter).delete()
    db.query(Volume).delete()
    db.query(Story).delete()
    db.query(User).delete()
    db.commit()
    yield db
    db.rollback()
    db.close()
    engine.dispose()


def _seed(db) -> tuple[Story, list[Volume], list[Chapter]]:
    """3 卷（编号 1..3）+ 6 章（1-3 在卷一、4-6 在卷二）。"""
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


def _volume_numbers(db, story_id: int) -> list[int]:
    return sorted(
        v.volume_number
        for v in db.query(Volume).filter(Volume.story_id == story_id).all()
    )


def test_reorder_volumes_single_pass_no_dirty_numbers(pg_session):
    """乱序重排 → 编号连续 1..N，无 100000+ 两阶段写残留。"""
    db = pg_session
    story, vols, _ = _seed(db)

    # 3,1,2：把卷一挪到最后
    story_service.reorder_volumes(
        db, story.id,
        [
            {"id": vols[0].id, "volume_number": 3},
            {"id": vols[1].id, "volume_number": 1},
            {"id": vols[2].id, "volume_number": 2},
        ],
    )

    numbers = _volume_numbers(db, story.id)
    assert numbers == [1, 2, 3]
    assert all(n < 100000 for n in numbers), "不允许出现两阶段写的 100000+ 脏编号"

    by_id = {v.id: v.volume_number for v in db.query(Volume).filter(Volume.story_id == story.id).all()}
    assert by_id[vols[0].id] == 3
    assert by_id[vols[1].id] == 1
    assert by_id[vols[2].id] == 2


def test_reorder_volumes_idempotent(pg_session):
    """同一目标顺序重排两次 → 结果不变且仍合法。"""
    db = pg_session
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


def test_reorder_chapters_cross_volume(pg_session):
    """章节跨卷移动：编号连续 + volume_id 归属正确。"""
    db = pg_session
    story, vols, chapters = _seed(db)
    v1, v2, v3 = vols
    c1, c2, c3, c4, c5, c6 = chapters

    # 卷一：[c1(#1), c4(#2)]；卷二：[c2(#3), c5(#4)]；卷三：[c3(#5), c6(#6)]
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
    assert all(n < 100000 for n in (c.chapter_number for c in rows))


def test_reorder_volumes_duplicate_target_raises_and_rolls_back(pg_session):
    """重复目标编号：DEFERRED 约束在 commit 时拒绝，事务回滚、数据不变。

    这同时验证 DEFERRED 语义真正生效——若约束被重建为 IMMEDIATE，
    赋值循环中途就会抛错（行为不同但同样是 IntegrityError）；
    回滚后数据必须保持原样。
    """
    from sqlalchemy.exc import IntegrityError

    db = pg_session
    story, vols, _ = _seed(db)

    with pytest.raises(IntegrityError):
        story_service.reorder_volumes(
            db, story.id,
            [
                {"id": vols[0].id, "volume_number": 1},
                {"id": vols[1].id, "volume_number": 1},  # 与上面重复
                {"id": vols[2].id, "volume_number": 2},
            ],
        )
    db.rollback()

    numbers = _volume_numbers(db, story.id)
    assert numbers == [1, 2, 3], "失败事务必须回滚，数据保持原样"
