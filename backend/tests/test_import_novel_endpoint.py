"""拆书导入接口的承重回归（第7步事件循环治理）。

建库那一段被搬进了线程池（`_build_story_tree`，见 app/routers/stories/import_novel.py）：
搬家的代价是「请求级 session 被跨线程使用」+「返回结构被重新拼装」，这两处一旦写错，
表现就是用户导入小说直接 500 或导入出零章空书 —— 而它没有任何接口级用例兜着。
所以这里必须打真接口，只断言用户能看见的结果：故事建了、章节数对、卷有了、正文非空。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from shared.models.chapter import Chapter  # noqa: E402
from shared.models.story import Story  # noqa: E402
from shared.models.user import User  # noqa: E402

NOVEL = """第一章 雪夜归人

雪下了一夜，城门开时，守卒看见一个背着长刀的人走了进来。
他叫沈砚，离开这座城十年。

第二章 故人旧账

沈砚在茶楼坐下，对面的人递来一封泛黄的信。
信上只有四个字：债，该还了。

第三章 刀出鞘

雨落了三天，第四天清晨，沈砚拔刀。
"""


@pytest.fixture(autouse=True)
def _fresh_db():
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture()
def client():
    db = SessionLocal()
    try:
        if not db.query(User).first():
            db.add(User(id=1, username="admin", nickname="admin", password_hash="x"))
            db.commit()
    finally:
        db.close()
    with TestClient(app) as c:
        yield c


def test_import_novel_creates_story_tree(client):
    r = client.post("/api/stories/import-novel", json={"text": NOVEL, "title": "雪夜行"})
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["title"] == "雪夜行"
    assert body["chapter_count"] == 3
    assert body["volume_count"] == 1
    assert body["graph_building"] is False

    db = SessionLocal()
    try:
        story = db.get(Story, body["id"])
        assert story is not None, "导入后应能在库里按 id 读到故事"
        chapters = (
            db.query(Chapter)
            .filter(Chapter.story_id == story.id)
            .order_by(Chapter.chapter_number)
            .all()
        )
        assert [c.chapter_number for c in chapters] == [1, 2, 3]
        # 正文必须真的落进去了（搬家时最容易丢掉的就是逐章内容）
        assert all((c.novel_content or "").strip() for c in chapters)
        assert "沈砚" in chapters[0].novel_content
        # 带正题的标题原样保留（纯章号才会被清洗成空，见 test_import_title）
        assert chapters[0].title == "第一章 雪夜归人"
    finally:
        db.close()


def test_import_bare_arabic_markers_creates_exactly_three_source_chapters(client):
    bodies = ["甲正文开头。\n甲正文尾句。", "乙正文必须独立。", "丙正文最后一字。"]
    text = "\n\n".join(f"第{number}章\n{body}" for number, body in enumerate(bodies, 1))
    response = client.post("/api/stories/import-novel", json={
        "text": text, "title": "QA纯章号导入", "build_graph": False,
    })
    assert response.status_code == 200, response.text
    payload = response.json()
    chapters = client.get(f"/api/stories/{payload['id']}/chapters").json()
    assert payload["chapter_count"] == len(chapters) == 3
    assert [chapter["chapter_number"] for chapter in chapters] == [1, 2, 3]
    assert all(chapter["title"] == "" for chapter in chapters)
    for chapter, expected in zip(chapters, bodies):
        assert chapter["content_source"] == "import"
        assert expected.replace("\n", "") in chapter["novel_content"].replace("</p><p>", "")


def test_import_marker_without_body_does_not_create_a_fake_book(client):
    before = client.get("/api/stories").json()
    response = client.post("/api/stories/import-novel", json={
        "text": "第1章", "title": "没有正文的章节标签", "build_graph": False,
    })
    assert response.status_code == 400
    assert client.get("/api/stories").json() == before
