"""AI 对话会话（ai_conversations）路由测试。

覆盖：会话 CRUD（列表/新建/详情/删除）。发消息依赖真实 LLM 端点，
不在单测中触发（LLM 失败路径由异常体系兜底）。

conftest 已将内存库替换为 StaticPool（共享单连接），
因此 TestClient 集成测试与 fixture 建表在同一数据库上。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.user import User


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


@pytest.fixture()
def story_id(client) -> int:
    r = client.post("/api/stories", json={"title": "对话测试小说"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_conversation_crud(client, story_id):
    # 新建
    r = client.post(f"/api/stories/{story_id}/conversations", json={})
    assert r.status_code == 200, r.text
    conv_id = r.json()["id"]
    assert r.json()["title"] == "新对话"

    # 列表
    r = client.get(f"/api/stories/{story_id}/conversations")
    assert r.status_code == 200
    assert any(c["id"] == conv_id for c in r.json())

    # 详情（空消息）
    r = client.get(f"/api/conversations/{conv_id}")
    assert r.status_code == 200
    assert r.json()["messages"] == []

    # 删除
    r = client.delete(f"/api/conversations/{conv_id}")
    assert r.status_code == 200
    r = client.get(f"/api/conversations/{conv_id}")
    assert r.status_code == 404


def test_conversation_not_found(client):
    """不存在的会话 → 404。"""
    r = client.get("/api/conversations/99999")
    assert r.status_code == 404


def test_send_message_requires_conv(client, story_id):
    """给不存在的会话发消息 → 404（LLM 不会触发）。"""
    r = client.post("/api/conversations/99999/messages", json={"content": "hi"})
    assert r.status_code == 404


def test_legacy_direct_send_cannot_bypass_turn_ledger(client, story_id):
    conv = client.post(f"/api/stories/{story_id}/conversations", json={}).json()
    response = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "写第1章"},
    )
    assert response.status_code == 409
    assert "轮次" in response.text
    detail = client.get(f"/api/conversations/{conv['id']}").json()
    assert detail["messages"] == []


def test_conversation_summary_format():
    """format_summary_for_prompt：有摘要注入 prompt，无摘要返回空。"""
    from app.services.conversation_summary import format_summary_for_prompt

    assert format_summary_for_prompt(None) == ""
    assert format_summary_for_prompt("") == ""
    out = format_summary_for_prompt("主角性格：隐忍型")
    assert "主角性格：隐忍型" in out
    assert "已敲定的设定" in out
