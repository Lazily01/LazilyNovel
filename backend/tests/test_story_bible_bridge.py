"""建书访谈 → 故事圣经 的桥（2026-11-04，UI 链路排查）。

症状：向导建书时右栏聊了六轮访谈，settled 落在 stories.bible 字段里，
可规划链（spawn_post_bootstrap → get_story_bible → 蓝图/写章 canon）
只读 analysis_results 里那行 story_bible。于是「聊过的」与「AI 认的」
是两份数据：实测同一本书访谈定了「陈默/夜班急诊科医生」，规划仍按
「用作品自身信息生成策划案」从零现编 —— 聊的话在规划上等于没聊。

修法：POST /api/stories 带 bible 时，先 save_story_bible 落一行
analysis_results(story_bible)，再排规划。这里的测试锁住这条桥。

另注意：spawn_post_bootstrap 的 bible 参数链路内部不读（已改为读 DB），
所以只测「落库」，不测参数。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.services.story_service import get_story_bible
from shared.models.user import User

INTERVIEW = {
    "protagonist": "夜班急诊科医生",
    "protagonist_name": "陈默",
    "motivation": "想证明自己还能救人",
    "core_conflict": "救过的人本不该活",
    "opening_hook": "值班表上名字被划掉",
}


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


def test_interview_lands_in_story_bible(client):
    """访谈四件事必须变成规划/写章能读到的那行圣经。"""
    r = client.post("/api/stories", json={"title": "访谈落库", "bible": INTERVIEW})
    assert r.status_code == 200, r.text
    story_id = r.json()["id"]

    db = SessionLocal()
    try:
        bible = get_story_bible(db, story_id)
    finally:
        db.close()

    assert bible is not None, "访谈没有落成 story_bible 记录，规划链读不到"
    # 主角：name 是蓝图人物名单的钥匙，缺了整条人物都会被丢掉
    assert bible["protagonist"]["name"] == "陈默"
    assert bible["protagonist"]["identity"] == "夜班急诊科医生"
    assert bible["protagonist"]["role"] == "主角"
    # core_conflict / premise 是 blueprint_from_materials 直接读的字段
    assert bible["core_conflict"] == "救过的人本不该活"
    assert bible["premise"] == "值班表上名字被划掉"
    # 作者原话单独留档，别被结构化映射吃掉
    assert bible["interview"]["motivation"] == "想证明自己还能救人"


def test_protagonist_name_falls_back_to_identity(client):
    """作者只答身份不答名字时，用身份顶 name —— 否则蓝图里没有主角。"""
    r = client.post(
        "/api/stories",
        json={
            "title": "无名字",
            "bible": {"protagonist": "夜班急诊科医生", "core_conflict": "救人反被追责"},
        },
    )
    assert r.status_code == 200, r.text
    story_id = r.json()["id"]

    db = SessionLocal()
    try:
        bible = get_story_bible(db, story_id)
    finally:
        db.close()
    assert bible["protagonist"]["name"] == "夜班急诊科医生"


def test_no_interview_leaves_no_bible(client):
    """没聊访谈（直接建书）不该冒出一行空圣经，让规划照旧走「现编」分支。"""
    r = client.post("/api/stories", json={"title": "不能空圣经"})
    assert r.status_code == 200, r.text
    story_id = r.json()["id"]

    db = SessionLocal()
    try:
        assert get_story_bible(db, story_id) is None
    finally:
        db.close()


def test_bible_survives_word_count_write(client):
    """每章字数与设定共用一行 story_bible，访谈写的字段不能被字数覆盖掉。"""
    r = client.post("/api/stories", json={"title": "共存", "bible": INTERVIEW})
    story_id = r.json()["id"]

    from app.services.story_service import set_bible_word_count

    db = SessionLocal()
    try:
        set_bible_word_count(db, story_id, 2600)
        db.commit()
        bible = get_story_bible(db, story_id)
    finally:
        db.close()
    assert bible["word_count"] == 2600
    assert bible["protagonist"]["name"] == "陈默"
