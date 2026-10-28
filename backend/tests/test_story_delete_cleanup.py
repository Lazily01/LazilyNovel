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


def test_delete_story_removes_vectors_without_foreign_keys(client):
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

    response = client.delete(f'/api/stories/{story_id}')
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        novel_id = str(story_id)
        assert db.get(Story, story_id) is None
        assert db.get(AnalyzerNovel, novel_id) is None
        assert db.query(AnalyzerChapterEmbedding).filter_by(novel_id=novel_id).count() == 0
        assert db.query(AnalyzerEntityEmbedding).filter_by(novel_id=novel_id).count() == 0
