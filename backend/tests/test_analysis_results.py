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


def test_extraction_diagnostics_obey_chapter_ownership_and_source_version(client, monkeypatch):
    import hashlib
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from shared.models.user import User, UserRole
    from src.db import chapter_fact_store
    c, story_id = client
    with SessionLocal() as db:
        db.get(User, 1).role = UserRole.user
        own = Chapter(story_id=story_id, user_id=1, chapter_number=1, title="原句", novel_content="<p>原文。</p>")
        db.add(User(id=88770, username="diagnostic-other", password_hash="x"))
        other_story = Story(title="别人作品", user_id=88770)
        db.add(other_story)
        db.flush()
        other = Chapter(story_id=other_story.id, user_id=88770, chapter_number=1, title="不可读", novel_content="<p>别人的原文。</p>")
        db.add_all([own, other])
        db.commit()
        own_id, other_id = own.id, other.id
    calls = []
    digest = hashlib.sha256("原文。".encode()).hexdigest()
    async def trace(novel_id, number):
        calls.append((novel_id, number))
        return {"source_digest": digest, "trace": {"source_sha256": digest, "stages": []}}
    monkeypatch.setattr(chapter_fact_store, "get_extraction_trace", trace)
    assert c.get(f"/api/chapters/{own_id}/extraction-diagnostics").json()["status"] == "current"
    assert c.get(f"/api/chapters/{other_id}/extraction-diagnostics").status_code in (403, 404)
    assert calls == [(str(story_id), 1)]
    with SessionLocal() as db:
        db.get(Chapter, own_id).novel_content = "<p>正文已修改。</p>"
        db.commit()
    assert c.get(f"/api/chapters/{own_id}/extraction-diagnostics").json()["status"] == "source_changed"


def test_memory_upgrade_history_and_corrections_authorize_before_store_access(client, monkeypatch):
    from shared.models.story import Story
    from shared.models.chapter import Chapter
    from shared.models.user import User, UserRole
    from app.services import memory_upgrade, memory_facts
    from src.db import fact_revision_store
    c, story_id = client
    with SessionLocal() as db:
        db.get(User, 1).role = UserRole.user
        other_user = User(username="memory-trust-other", password_hash="x")
        db.add(other_user); db.flush()
        other = Story(title="非当前用户作品", user_id=other_user.id)
        db.add(other); db.flush()
        other_id = other.id
        chapter = Chapter(story_id=other_id, user_id=other_user.id, chapter_number=1,
            title="他人正文", novel_content="<p>他人正文。</p>")
        db.add(chapter); db.commit()
        other_chapter_id = chapter.id
    calls = []

    async def plan(sid):
        calls.append(("plan", sid))
        return {"chapters": [], "upgrade_count": 0, "active_task": None}

    async def revision(nid, rid):
        calls.append(("revision", nid, rid))
        return None

    monkeypatch.setattr(memory_upgrade, "upgrade_plan", plan)
    monkeypatch.setattr(fact_revision_store, "get_revision", revision)
    assert c.get(f"/api/stories/{other_id}/memory-upgrade").status_code in (403, 404)
    assert c.post(f"/api/stories/{other_id}/memory-upgrade", json={}).status_code in (403, 404)
    assert c.get(f"/api/stories/{other_id}/memory-revisions?chapter=1").status_code in (403, 404)
    assert c.get(f"/api/stories/{other_id}/memory-revisions/77").status_code in (403, 404)
    assert c.post(f"/api/stories/{other_id}/memory-revisions/77/restore").status_code in (403, 404)
    assert calls == []
    assert c.get(f"/api/stories/{story_id}/memory-upgrade").status_code == 200
    assert c.get(f"/api/stories/{story_id}/memory-revisions/77").status_code == 404
    assert calls == [("plan", story_id), ("revision", str(story_id), 77)]
    # An owned book route still cannot bind a chapter belonging to another book.
    response = c.put(f"/api/stories/{story_id}/memory-corrections", json={
        "kind": "character", "key": "人物甲", "corrected_text": "平静", "scope": "chapter", "field": "emotion",
        "chapter_id": other_chapter_id, "expected_source_digest": "a" * 64,
    })
    assert response.status_code == 400
    assert "尚无正文" in response.text
