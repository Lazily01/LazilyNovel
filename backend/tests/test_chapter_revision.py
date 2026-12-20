"""章节版本历史回归测试：保存章节时快照必须存「旧内容」而非新内容。

回归 H1：chapters.py update_chapter_content 曾在第129行先把 ORM 属性赋成新内容，
第139行创建 ChapterRevision 时拿到的已是新内容，导致历史版本无法回滚。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.chapter import Chapter
from app.models.chapter_revision import ChapterRevision


@pytest.fixture()
def client():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus

    db.query(ChapterRevision).delete()
    db.query(Chapter).filter(Chapter.story_id == 1).delete()
    db.query(Story).filter(Story.user_id == 1).delete()
    db.query(User).filter(User.id == 1).delete()
    db.commit()

    db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active))
    story = Story(title="测试作品", user_id=1)
    db.add(story)
    db.commit()
    db.refresh(story)

    chapter = Chapter(story_id=story.id, chapter_number=1, title="第1章", novel_content="<p>旧内容</p>")
    db.add(chapter)
    db.commit()
    db.refresh(chapter)
    chapter_id = chapter.id
    db.close()

    with TestClient(app) as c:
        yield c, chapter_id


def test_revision_stores_old_content_not_new(client):
    """保存新内容后，历史快照应存旧内容，当前章节存新内容。"""
    c, chapter_id = client

    resp = c.put(
        f"/api/chapters/{chapter_id}/content",
        json={"novel_content": "<p>新内容</p>", "force_unversioned": True},
    )
    assert resp.status_code == 200, resp.text

    db = SessionLocal()
    try:
        chapter = db.get(Chapter, chapter_id)
        assert chapter.novel_content == "<p>新内容</p>"  # 当前是新内容

        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
        assert len(revs) == 1, f"应创建 1 条快照，实际 {len(revs)}"
        assert revs[0].novel_content == "<p>旧内容</p>", "快照必须存旧内容（回归 H1）"
    finally:
        db.close()


def test_no_revision_when_content_unchanged(client):
    """内容未变时不创建快照。"""
    c, chapter_id = client

    resp = c.put(
        f"/api/chapters/{chapter_id}/content",
        json={"novel_content": "<p>旧内容</p>", "force_unversioned": True},
    )
    assert resp.status_code == 200, resp.text

    db = SessionLocal()
    try:
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
        assert len(revs) == 0, "内容未变不应创建快照"
    finally:
        db.close()


def test_snapshot_policy_dedup_interval_cap(client):
    """快照策略：与最新快照内容相同跳过；30 秒内限频；每章最多保留 100 条。"""
    import datetime as dt

    from app.services.chapter_text import snapshot_chapter_revision
    from app.utils.helpers import utc_now

    _c, chapter_id = client
    db = SessionLocal()
    try:
        chapter = db.get(Chapter, chapter_id)
        # 第一条正常入快照
        snapshot_chapter_revision(db, chapter, "<p>A</p>")
        db.commit()
        # 与最新快照内容相同 → 去重跳过
        snapshot_chapter_revision(db, chapter, "<p>A</p>")
        db.commit()
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).all()
        assert len(revs) == 1, "相同内容应去重"

        # 把最新快照时间拨回 1 小时 → 新内容可入快照
        revs[0].created_at = utc_now() - dt.timedelta(hours=1)
        db.commit()
        snapshot_chapter_revision(db, chapter, "<p>B</p>")
        db.commit()
        assert db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).count() == 2

        # 立刻再存 C → 30 秒限频跳过
        snapshot_chapter_revision(db, chapter, "<p>C</p>")
        db.commit()
        assert db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).count() == 2

        # 反复拨回时间塞满 → 超出 100 条时裁剪最旧
        for i in range(150):
            snapshot_chapter_revision(db, chapter, f"<p>{i}</p>")
            db.commit()
            latest = (
                db.query(ChapterRevision)
                .filter(ChapterRevision.chapter_id == chapter_id)
                .order_by(ChapterRevision.id.desc())
                .first()
            )
            latest.created_at = utc_now() - dt.timedelta(hours=1)
            db.commit()
        assert (
            db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter_id).count()
            == 100
        ), "每章最多保留 100 条快照"
    finally:
        db.close()


def test_massive_drop_snapshots_even_within_throttle(client):
    """30 秒内全选替换/删到只剩几字：字数骤降 >30% 必须留快照，不能等限频。"""
    c, chapter_id = client
    long_text = "<p>" + "长正文" * 500 + "</p>"
    assert c.put(
        f"/api/chapters/{chapter_id}/content",
        json={"novel_content": long_text, "force_unversioned": True},
    ).status_code == 200
    assert c.put(
        f"/api/chapters/{chapter_id}/content",
        json={"novel_content": "<p>短。</p>", "force_unversioned": True},
    ).status_code == 200

    db = SessionLocal()
    try:
        revisions = (
            db.query(ChapterRevision)
            .filter(ChapterRevision.chapter_id == chapter_id)
            .order_by(ChapterRevision.id.desc())
            .all()
        )
        assert len(revisions) == 2
        assert revisions[0].novel_content == long_text
    finally:
        db.close()
