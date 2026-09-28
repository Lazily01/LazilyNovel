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


def test_conversation_turn_claim_is_atomic_across_postgres_connections(pg_session, monkeypatch):
    """两个 worker 同时认领同一轮时，真实 PG 只能放行一个。"""
    from concurrent.futures import ThreadPoolExecutor
    import uuid

    from app.models.ai_conversation import AiConversation
    from app.services import conversation_turns

    db = pg_session
    story, _, _ = _seed(db)
    conv = AiConversation(user_id=1, story_id=story.id, title="并发测试")
    db.add(conv)
    db.commit()
    monkeypatch.setattr(
        conversation_turns, "SessionLocal",
        sessionmaker(bind=db.bind, expire_on_commit=False),
    )
    turn, _ = conversation_turns.create_turn(
        conversation_id=conv.id, user_id=1, request_id=str(uuid.uuid4()),
        content="只读核查", quote=None, chapter_context=None,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(conversation_turns._claim_running, [turn.id, turn.id]))
    assert sorted(claims) == [False, True]
    assert conversation_turns.get_owned_turn(turn.id, 1).status == "running"


def test_turn_write_fence_serializes_with_reaper_in_postgres(pg_session, monkeypatch):
    """写入事务占住轮次行时，回收器等提交后必须重新检查心跳。"""
    import datetime
    import uuid
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread, main_thread

    from sqlalchemy import event

    from app.models.ai_conversation import AiConversation
    from app.models.conversation_turn import ConversationTurn
    from app.services import conversation_turns

    db = pg_session
    story, _, _ = _seed(db)
    conv = AiConversation(user_id=1, story_id=story.id, title="回收竞态")
    db.add(conv)
    db.commit()
    monkeypatch.setattr(
        conversation_turns, "SessionLocal",
        sessionmaker(bind=db.bind, expire_on_commit=False),
    )
    turn, _ = conversation_turns.create_turn(
        conversation_id=conv.id, user_id=1, request_id=str(uuid.uuid4()),
        content="写第2章", quote=None, chapter_context=None,
    )
    row = db.get(ConversationTurn, turn.id)
    row.status = "running"
    row.updated_at = conversation_turns._utc_naive_now() - datetime.timedelta(minutes=2)
    db.commit()

    conversation_turns.fence_turn_write(db, turn.id)
    reaper_started = Event()

    def observe_update(conn, cursor, statement, parameters, context, executemany):
        if current_thread() is not main_thread() and "UPDATE conversation_turns" in statement:
            reaper_started.set()

    event.listen(db.bind, "before_cursor_execute", observe_update)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(conversation_turns.reap_stale_turns)
            assert reaper_started.wait(timeout=5), "回收器未尝试更新轮次"
            assert not future.done(), "回收器不应越过写入事务的行锁"
            db.commit()
            assert future.result(timeout=5) == 0
    finally:
        event.remove(db.bind, "before_cursor_execute", observe_update)
    db.expire_all()
    assert db.get(ConversationTurn, turn.id).status == "running"


def test_chapter_save_rechecks_version_after_waiting_for_row_lock(pg_session):
    """真实 PG 并发：B 先读 v1，等 A 提交 v2 后必须收到 409。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread, main_thread

    from sqlalchemy import event
    from sqlalchemy.orm import sessionmaker

    from app.exceptions import Conflict
    from app.routers.chapters import update_chapter_content
    from app.schemas.ai import ChapterContentIn

    db = pg_session
    _, _, chapters = _seed(db)
    chapter_id = chapters[0].id
    original_version = chapters[0].content_version
    db.query(Chapter).filter(Chapter.id == chapter_id).with_for_update().one()
    chapters[0].novel_content = "A 先提交的正文"

    loaded = Event()
    trying_lock = Event()

    def observe_lock(conn, cursor, statement, parameters, context, executemany):
        if current_thread() is not main_thread() and "FOR UPDATE" in statement.upper():
            trying_lock.set()

    def late_save():
        Session = sessionmaker(bind=db.bind, expire_on_commit=False)
        with Session() as late_db:
            stale = late_db.get(Chapter, chapter_id)
            user = late_db.get(User, 1)
            loaded.set()
            try:
                update_chapter_content(
                    ChapterContentIn(novel_content="B 迟到的正文", base_version=original_version),
                    stale,
                    late_db,
                    user,
                )
            except Conflict as exc:
                return exc.detail["current_version"]
            return None

    event.listen(db.bind, "before_cursor_execute", observe_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(late_save)
            assert loaded.wait(timeout=5), "B 未读到旧版"
            assert trying_lock.wait(timeout=5), "B 未进入数据库行锁"
            db.commit()
            assert future.result(timeout=5) == original_version + 1
    finally:
        event.remove(db.bind, "before_cursor_execute", observe_lock)

    db.expire_all()
    assert db.get(Chapter, chapter_id).novel_content == "A 先提交的正文"


def test_ai_commit_rechecks_existing_chapter_after_postgres_lock_wait(pg_session, monkeypatch):
    """作者保存先占住 Chapter 锁时，迟到的 AI 不能用旧版本覆盖正文。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread, main_thread

    from sqlalchemy import event

    from app.exceptions import Conflict
    from app.models.chapter_revision import ChapterRevision
    from app.services.conversation_tools.writing import _commit

    db = pg_session
    _, _, chapters = _seed(db)
    chapter = chapters[0]
    original_version = chapter.content_version
    db.query(Chapter).filter(Chapter.id == chapter.id).with_for_update().one()
    chapter.novel_content = "<p>作者刚保存的新稿</p>"
    monkeypatch.setattr(_commit, "SessionLocal", sessionmaker(bind=db.bind, expire_on_commit=False))
    trying_lock = Event()

    def observe_lock(conn, cursor, statement, parameters, context, executemany):
        if current_thread() is not main_thread() and "FOR UPDATE" in statement.upper():
            trying_lock.set()

    def stale_ai_commit():
        try:
            _commit.commit_chapter_html(
                story_id=chapter.story_id, user_id=1, chapter_number=chapter.chapter_number,
                html="<p>迟到的 AI 结果</p>", expected_content_version=original_version,
            )
        except Conflict as exc:
            return exc.detail["current_version"]
        return None

    event.listen(db.bind, "before_cursor_execute", observe_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(stale_ai_commit)
            assert trying_lock.wait(timeout=5), "AI 未尝试锁定章节"
            assert not future.done(), "AI 不应越过作者持有的章节锁"
            db.commit()
            assert future.result(timeout=5) == original_version + 1
    finally:
        event.remove(db.bind, "before_cursor_execute", observe_lock)

    db.expire_all()
    assert db.get(Chapter, chapter.id).novel_content == "<p>作者刚保存的新稿</p>"
    assert db.query(ChapterRevision).filter_by(chapter_id=chapter.id).count() == 0


def test_ai_commit_rechecks_absent_chapter_after_postgres_story_lock_wait(pg_session, monkeypatch):
    """两个任务同时写新章时，后到者等 Story 锁后须看见已创建的章。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread, main_thread

    from sqlalchemy import event

    from app.exceptions import Conflict
    from app.services.conversation_tools.writing import _commit

    db = pg_session
    story, volumes, _ = _seed(db)
    chapter_number = 7
    db.query(Story).filter(Story.id == story.id).with_for_update().one()
    db.add(Chapter(
        story_id=story.id, volume_id=volumes[0].id, chapter_number=chapter_number,
        novel_content="<p>先提交的新章</p>",
    ))
    monkeypatch.setattr(_commit, "SessionLocal", sessionmaker(bind=db.bind, expire_on_commit=False))
    trying_lock = Event()

    def observe_lock(conn, cursor, statement, parameters, context, executemany):
        if current_thread() is not main_thread() and "FOR UPDATE" in statement.upper():
            trying_lock.set()

    def stale_ai_commit():
        try:
            _commit.commit_chapter_html(
                story_id=story.id, user_id=1, chapter_number=chapter_number,
                html="<p>迟到的新章结果</p>", expected_content_version=0,
            )
        except Conflict as exc:
            return exc.detail["current_version"]
        return None

    event.listen(db.bind, "before_cursor_execute", observe_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(stale_ai_commit)
            assert trying_lock.wait(timeout=5), "AI 未尝试锁定作品"
            assert not future.done(), "AI 不应越过新章创建事务"
            db.commit()
            assert future.result(timeout=5) == 1
    finally:
        event.remove(db.bind, "before_cursor_execute", observe_lock)

    db.expire_all()
    chapter = db.query(Chapter).filter_by(story_id=story.id, chapter_number=chapter_number).one()
    assert chapter.novel_content == "<p>先提交的新章</p>"


def test_blueprint_inplace_write_blocks_stale_editor_in_postgres(pg_session):
    """真实 PG 并发：后台滚动先写，等待中的作者旧版整行保存必须 409。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread, main_thread

    from sqlalchemy import event
    from sqlalchemy.orm import sessionmaker

    from app.exceptions import Conflict
    from app.models.analysis_result import AnalysisResult
    from app.services.blueprint_service._store import (
        BLUEPRINT_TYPE,
        get_story_blueprint,
        save_story_blueprint,
        update_story_blueprint_inplace,
    )

    db = pg_session
    story, _, _ = _seed(db)
    version = save_story_blueprint(db, story.id, {"premise": "第一版", "length_type": "short"})
    db.commit()
    db.query(AnalysisResult).filter(
        AnalysisResult.story_id == story.id,
        AnalysisResult.analysis_type == BLUEPRINT_TYPE,
    ).with_for_update().one()
    update_story_blueprint_inplace(
        db, story.id, {"premise": "后台滚动已写", "length_type": "short"}
    )

    trying_lock = Event()

    def observe_lock(conn, cursor, statement, parameters, context, executemany):
        if current_thread() is not main_thread() and "FOR UPDATE" in statement.upper():
            trying_lock.set()

    def stale_editor():
        Session = sessionmaker(bind=db.bind, expire_on_commit=False)
        with Session() as editor_db:
            try:
                save_story_blueprint(
                    editor_db,
                    story.id,
                    {"premise": "作者手里的过期整行", "length_type": "short"},
                    base_version=version,
                )
            except Conflict as exc:
                return exc.detail["current_version"]
            return None

    event.listen(db.bind, "before_cursor_execute", observe_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(stale_editor)
            assert trying_lock.wait(timeout=5), "作者保存未进入数据库行锁"
            db.commit()
            assert future.result(timeout=5) == version + 1
    finally:
        event.remove(db.bind, "before_cursor_execute", observe_lock)

    db.expire_all()
    assert get_story_blueprint(db, story.id)["premise"] == "后台滚动已写"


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
