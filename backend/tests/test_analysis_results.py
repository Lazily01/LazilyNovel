"""分析结果持久化 API 测试：保存 / 列表。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app


@pytest.fixture()
def client():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus
    # 内存库跨测试文件共享（StaticPool），先清理可能存在的 id=1 数据避免主键冲突
    db.query(Story).filter(Story.user_id == 1).delete()
    db.query(User).filter(User.id == 1).delete()
    db.commit()
    user = User(
        id=1,
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        status=UserStatus.active,
    )
    db.add(user)
    story = Story(title="测试作品", user_id=1)
    db.add(story)
    db.commit()
    db.refresh(story)
    db.close()
    with TestClient(app) as c:
        yield c, story.id


def test_save_and_list_analysis_results(client):
    c, story_id = client

    resp = c.post(
        f"/api/stories/{story_id}/analysis-results",
        json={
            "analysis_type": "consistency",
            "summary": "发现 2 处冲突，严重 1",
            "payload": [{"sentence": "xx", "issue": "yy", "severity": "high"}],
            "findings_count": 2,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["analysis_type"] == "consistency"
    assert body["findings_count"] == 2

    resp2 = c.get(f"/api/stories/{story_id}/analysis-results")
    assert resp2.status_code == 200
    results = resp2.json()["results"]
    assert len(results) == 1
    assert results[0]["summary"] == "发现 2 处冲突，严重 1"
