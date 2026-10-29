import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.analyzer import (
    AnalyzerChapterEmbedding,
    AnalyzerEntityEmbedding,
    AnalyzerNovel,
)
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User, UserRole


@pytest.fixture
def client():
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.get(User, 1) is None:
            db.add(User(id=1, username='delete-admin', password_hash='x', role=UserRole.admin))
            db.commit()
    return TestClient(app, raise_server_exceptions=False)


def test_delete_story_moves_to_trash_then_purge_cleans_vectors(client):
    with SessionLocal() as db:
        story = Story(user_id=1, title='删书向量清理样本')
        db.add(story)
        db.flush()
        db.add(Chapter(user_id=1, story_id=story.id, chapter_number=1, title='第一章'))
        db.add(AnalyzerNovel(id=str(story.id), story_id=story.id, title=story.title))
        db.flush()
        db.add(AnalyzerChapterEmbedding(novel_id=str(story.id), chapter_num=1, doc='正文'))
        db.add(AnalyzerEntityEmbedding(
            novel_id=str(story.id), eid='p1', name='林凡', type='character', doc='主角'))
        db.commit()
        story_id = story.id

    # 第一次删除只进回收站：库行/记忆都保留，作品不再出现在书架。
    response = client.delete(f'/api/stories/{story_id}')
    assert response.status_code == 200, response.text
    assert response.json().get('trashed') is True
    with SessionLocal() as db:
        assert db.get(Story, story_id).deleted_at is not None
        assert db.get(AnalyzerNovel, str(story_id)) is not None
    assert client.get(f'/api/stories/{story_id}').status_code == 404
    assert all(item['id'] != story_id for item in client.get('/api/stories').json())
    assert any(item['id'] == story_id for item in client.get('/api/stories/trash').json())

    # 恢复：重新出现在书架。
    assert client.post(f'/api/stories/{story_id}/restore').status_code == 200
    assert client.get(f'/api/stories/{story_id}').status_code == 200

    # 回收站里再次删除后彻底清除，向量表也要清掉（它们没有外键 CASCADE）。
    assert client.delete(f'/api/stories/{story_id}').status_code == 200
    response = client.delete(f'/api/stories/{story_id}/purge')
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        novel_id = str(story_id)
        assert db.get(Story, story_id) is None
        assert db.get(AnalyzerNovel, novel_id) is None
        assert db.query(AnalyzerChapterEmbedding).filter_by(novel_id=novel_id).count() == 0
        assert db.query(AnalyzerEntityEmbedding).filter_by(novel_id=novel_id).count() == 0
