"""章节列表 / 重排的出参契约测试（负载瘦身不能瘦掉编辑器要的东西）。

两条契约：
- 列表默认必须带 novel_content：写作页编辑器从这里取 initialContent
  （WritePageEditor 的 initialContent / useChapterSwitch 的内容比较），
  切章不会单独再拉单章，所以正文一旦从默认口径消失，编辑器就是空的。
- with_content=false 走列投影不回正文，供「只要目录/只要章节数」的调用方。
- reorder 只回顺序投影（id/volume_id/chapter_number），不回整章。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from shared.models.user import User, UserRole, UserStatus


@pytest.fixture()
def client():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    db.query(Chapter).filter(Chapter.story_id == 1).delete()
    db.query(Volume).filter(Volume.story_id == 1).delete()
    db.query(Story).filter(Story.user_id == 1).delete()
    db.query(User).filter(User.id == 1).delete()
    db.commit()

    db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active))
    story = Story(id=1, title="测试作品", user_id=1)
    db.add(story)
    db.commit()

    vol = Volume(story_id=story.id, volume_number=1, title="第1卷")
    db.add(vol)
    db.commit()
    db.refresh(vol)

    chapters = []
    for n in (1, 2):
        ch = Chapter(
            story_id=story.id,
            volume_id=vol.id,
            chapter_number=n,
            title=f"第{n}章",
            novel_content=f"<p>正文{n}</p>",
        )
        db.add(ch)
        chapters.append(ch)
    db.commit()
    ids = [ch.id for ch in chapters]
    db.close()

    with TestClient(app) as c:
        yield c, ids


def test_list_default_keeps_content_for_editor(client):
    """默认口径必须带正文——写作页编辑器靠它加载 initialContent。"""
    c, ids = client

    resp = c.get("/api/stories/1/chapters")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data) == 2
    contents = {row["id"]: row["novel_content"] for row in data}
    assert contents[ids[0]] == "<p>正文1</p>", "默认列表丢了正文，编辑器会开成空章"
    assert contents[ids[1]] == "<p>正文2</p>"


def test_list_slim_omits_content_keeps_metadata(client):
    """slim 口径不回正文，但目录需要的元数据（编号/标题/卷/字数）必须齐。

    word_count 尤其不能少：章节地图、工作流页、章节树的「N 字 / 已写」都改读服务端
    这个字段（前端不许再本地剥标签数字数，否则同一章能显示成两个数）。少了它，
    这些页面会把有正文的章显示成「0 字 / 空章」。
    """
    c, ids = client

    resp = c.get("/api/stories/1/chapters", params={"with_content": "false"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data) == 2
    for row in data:
        assert row["novel_content"] is None, "slim 不该回正文"
        assert row["chapter_number"] in (1, 2)
        assert row["title"].startswith("第")
        assert row["volume_id"] is not None
        assert row["story_id"] == 1
        assert "created_at" in row
    assert [row["chapter_number"] for row in data] == [1, 2]

    # 建章时就带正文（ORM insert 路径）→ word_count 必须已经算好，不是 None
    by_number = {row["chapter_number"]: row for row in data}
    for n in (1, 2):
        assert by_number[n]["word_count"] == len(f"正文{n}"), (
            f"第{n}章 slim 口径的 word_count 不对：{by_number[n]['word_count']!r}"
            "（insert 钩子没写缓存列，或投影漏了这个字段）"
        )

    # 两种口径的字数必须一致——前端两种模式混用（地图读 slim、写作页读 full）
    full = {row["chapter_number"]: row for row in c.get("/api/stories/1/chapters").json()}
    assert [by_number[n]["word_count"] for n in (1, 2)] == [
        full[n]["word_count"] for n in (1, 2)
    ], "slim 与 full 口径的字数不一致，同一个章节会在两个页面显示不同数字"


def test_reorder_returns_order_projection_only(client):
    """重排只回顺序投影：让前端按字段合并，而不是整对象覆盖。"""
    c, ids = client

    resp = c.post(
        "/api/stories/1/chapters/reorder",
        json=[
            {"id": ids[0], "volume_id": 1, "chapter_number": 2},
            {"id": ids[1], "volume_id": 1, "chapter_number": 1},
        ],
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data) == 2
    for row in data:
        assert set(row.keys()) == {"id", "volume_id", "chapter_number"}, (
            f"reorder 只应回顺序投影，实际字段 {sorted(row.keys())}"
        )
    # 按新序号升序返回：原第 2 章变第 1 章
    assert [row["id"] for row in data] == [ids[1], ids[0]]
    assert [row["chapter_number"] for row in data] == [1, 2]

    # 正文没被重排动过
    db = SessionLocal()
    try:
        assert db.get(Chapter, ids[0]).novel_content == "<p>正文1</p>"
    finally:
        db.close()
