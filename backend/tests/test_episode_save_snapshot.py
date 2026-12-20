"""短剧单集落盘的版本快照回归（2026-09-27）。

_save_episode_body 是短剧集正文的服务端落盘点（后台任务模式）。此前它直接
覆盖 novel_content 且不建快照——重新生成某一集会把旧稿无痕抹掉，违反产品
「正文写入口必有版本快照」的纪律（agent 工具/PUT/导入/替换/恢复全都快照）。
"""
from __future__ import annotations

import pytest

from app.core.constants import SINGLE_USER_ID
from app.core.database import Base, SessionLocal, engine
from app.models.chapter_revision import ChapterRevision
from app.routers.script_writing import _save_episode_body
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User, UserRole, UserStatus
from shared.models.story import Volume


@pytest.fixture()
def db_story():
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.query(ChapterRevision).delete()
        db.query(Chapter).delete()
        db.query(Volume).delete()
        db.query(Story).delete()
        db.query(User).delete()
        db.commit()
        db.add(User(id=SINGLE_USER_ID, username="admin", password_hash="x",
                    role=UserRole.admin, status=UserStatus.active))
        db.commit()
        story = Story(id=900, user_id=SINGLE_USER_ID, title="快照回归短剧")
        db.add(story)
        db.commit()
        vol = Volume(user_id=SINGLE_USER_ID, story_id=900, volume_number=1, title="第一卷")
        db.add(vol)
        db.commit()
        ch = Chapter(user_id=SINGLE_USER_ID, story_id=900, volume_id=vol.id,
                     chapter_number=1, title="第1集", novel_content="<p>上一版正文，不能丢。</p>",
                     content_source="chat", content_version=1)
        db.add(ch)
        db.commit()
        yield {"story_id": 900, "chapter_id": ch.id}
    Base.metadata.drop_all(bind=engine)


def test_episode_overwrite_snapshots_previous_content(db_story):
    """重新生成某一集：旧正文先入快照（throttle=False 语义，必留），再覆盖。"""
    _save_episode_body(db_story["story_id"], 1, "<p>重新生成的第二版。</p>", lambda s: s)

    with SessionLocal() as db:
        ch = db.get(Chapter, db_story["chapter_id"])
        assert ch.novel_content == "<p>重新生成的第二版。</p>"
        assert ch.content_version == 2, "覆盖正文必须递增版本号"

        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == ch.id).all()
        assert len(revs) == 1, f"覆盖前应留 1 条快照，实际 {len(revs)}"
        assert revs[0].novel_content == "<p>上一版正文，不能丢。</p>", "快照必须是覆盖前那一版"


def test_episode_first_write_no_junk_snapshot(db_story):
    """首写（原内容为空）：没有可丢的东西，不必留空快照。"""
    with SessionLocal() as db:
        ch = Chapter(user_id=SINGLE_USER_ID, story_id=900, volume_id=db.query(Volume).first().id,
                     chapter_number=2, title="第2集", novel_content="", content_version=1)
        db.add(ch)
        db.commit()

    _save_episode_body(900, 2, "<p>第一版正文。</p>", lambda s: s)

    with SessionLocal() as db:
        c2 = db.query(Chapter).filter(Chapter.story_id == 900, Chapter.chapter_number == 2).first()
        assert c2.content_version == 2
        revs = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == c2.id).all()
        assert len(revs) == 0, "空 → 正文的首写不该留空快照（没有可恢复的东西）"
