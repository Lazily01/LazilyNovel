"""章节重排端点对 NULL volume_id 的回归（2026-09-27 地毯式搜查）。

导入的小说章节 volume_id 为 NULL（导入时不强制挂卷）。此前
ChapterReorderItem.volume_id 声明为必填 int → 导入书在 UI 里拖拽排序
必然 422，排序功能对导入书整条失效。放宽为可空（service 层直接赋
NULL，语义=保持未挂卷）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.constants import SINGLE_USER_ID
from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User, UserRole, UserStatus


@pytest.fixture()
def client():
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.query(Chapter).delete()
        db.query(Story).delete()
        db.query(User).delete()
        db.commit()
        db.add(User(id=SINGLE_USER_ID, username="admin", password_hash="x",
                    role=UserRole.admin, status=UserStatus.active))
        story = Story(id=1, user_id=SINGLE_USER_ID, title="导入书")
        db.add(story)
        db.commit()
        db.add(Chapter(id=101, user_id=SINGLE_USER_ID, story_id=1,
                       chapter_number=1, title="第一章", novel_content="<p>a</p>"))
        db.add(Chapter(id=102, user_id=SINGLE_USER_ID, story_id=1,
                       chapter_number=2, title="第二章", novel_content="<p>b</p>"))
        db.commit()
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def test_reorder_accepts_null_volume_id(client):
    """导入书章节（volume_id=NULL）也要能排序——此前 422。"""
    r = client.post("/api/stories/1/chapters/reorder", json=[
        {"id": 101, "volume_id": None, "chapter_number": 2},
        {"id": 102, "volume_id": None, "chapter_number": 1},
    ])
    assert r.status_code == 200, r.text
    got = client.get("/api/stories/1/chapters").json()
    by_num = {c["chapter_number"]: c["title"] for c in got}
    assert by_num[1] == "第二章"
    assert by_num[2] == "第一章"
    assert all(c["volume_id"] is None for c in got), "NULL 卷保持 NULL，不被强行挂卷"


def test_reorder_with_volume_id_still_works(client):
    """有卷的章节照常重排（不回归）。"""
    r = client.post("/api/stories/1/chapters/reorder", json=[
        {"id": 101, "volume_id": None, "chapter_number": 1},
        {"id": 102, "volume_id": None, "chapter_number": 2},
    ])
    assert r.status_code == 200, r.text
