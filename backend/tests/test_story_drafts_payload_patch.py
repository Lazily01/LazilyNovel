"""历史建书快照 PATCH 补充 payload（2026-09-27）。

花过 token 的产物（市场全书规划）不得只存浏览器本地：规划生成完成后前端把
planOutline 补进云端快照（PATCH），换浏览器/清缓存也能恢复——否则作者要为
同一段规划花第二次钱。此前 PATCH 只能改 status/story_id，payload 补不进去。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.constants import SINGLE_USER_ID
from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.user import User, UserRole, UserStatus


@pytest.fixture()
def client():
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.query(User).delete()
        db.commit()
        db.add(User(id=SINGLE_USER_ID, username="admin", password_hash="x",
                    role=UserRole.admin, status=UserStatus.active))
        db.commit()
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def _create(client: TestClient) -> dict:
    r = client.post("/api/story-drafts", json={
        "kind": "market_candidates",
        "title": "候选书",
        "payload": {"book": {"book_id": "b1", "title": "候选书"}, "dissection": {"items": []}, "candidates": [{"title": "清样A"}]},
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_patch_appends_plan_outline_to_cloud_payload(client):
    """规划生成后把 planOutline 补进云端快照：原键保留、新键写入。"""
    d = _create(client)
    plan = {"title": "规划成书", "premise": "前提", "bible": {}, "outline": []}
    r = client.patch(f"/api/story-drafts/{d['id']}", json={
        "status": "pending",
        "payload": {
            "book": {"book_id": "b1", "title": "候选书"},
            "dissection": {"items": []},
            "candidates": [{"title": "清样A"}],
            "selected": 0,
            "planParams": {"chapters": 10},
            "planOutline": plan,
        },
        "title": "候选书（含规划）",
    })
    assert r.status_code == 200, r.text
    got = client.get(f"/api/story-drafts/{d['id']}").json()
    assert got["title"] == "候选书（含规划）"
    assert got["status"] == "pending"
    assert got["payload"]["planOutline"]["title"] == "规划成书"
    # 原有键不能被覆盖丢掉
    assert got["payload"]["candidates"] == [{"title": "清样A"}]


def test_patch_without_payload_keeps_payload_untouched(client):
    """只标记状态/归属时不带 payload：绝不能把云端 payload 清成空。"""
    d = _create(client)
    r = client.patch(f"/api/story-drafts/{d['id']}", json={"status": "created", "story_id": 9})
    assert r.status_code == 200
    got = client.get(f"/api/story-drafts/{d['id']}").json()
    assert got["status"] == "created"
    assert got["story_id"] == 9
    assert got["payload"]["candidates"] == [{"title": "清样A"}]


def test_patch_missing_draft_404(client):
    r = client.patch("/api/story-drafts/999999", json={"status": "created"})
    assert r.status_code == 404
