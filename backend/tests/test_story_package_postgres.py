import hashlib
import json
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url

from tests.pg_helpers import upgrade_head

PG_URL = os.environ.get('TEST_POSTGRES_URL', '')
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not PG_URL, reason='isolated PostgreSQL required')]


@pytest.fixture
def pg_client(monkeypatch, tmp_path):
    assert make_url(PG_URL).database.startswith('lazilynovel_codex_audit_')
    upgrade_head(monkeypatch, PG_URL)
    from app.core.database import SessionLocal
    from app.core.storage import LocalStorage
    from app.main import app
    from app.routers import import_export
    pg_engine = create_engine(PG_URL)
    previous = SessionLocal.kw['bind']
    SessionLocal.configure(bind=pg_engine)
    monkeypatch.setattr(import_export, 'storage', LocalStorage(tmp_path))
    try:
        yield TestClient(app), SessionLocal
    finally:
        SessionLocal.configure(bind=previous)
        pg_engine.dispose()


def test_memory_vectors_and_scoped_corrections_restore_to_the_new_book(pg_client):
    client, sessions = pg_client
    from shared.models.story import Story, Volume
    from shared.models.chapter import Chapter
    from shared.models.analyzer import (
        AnalyzerNovel, AnalyzerChapter, AnalyzerChapterFact, AnalyzerEntityOverride,
        AnalyzerChapterFactRevision, AnalyzerChapterEmbedding,
    )
    from app.services.scoped_memory_corrections import correction_key
    with sessions() as db:
        original = Story(user_id=1, title='PG backup source')
        db.add(original); db.flush()
        volume = Volume(user_id=1, story_id=original.id, volume_number=1, title='原卷')
        db.add(volume); db.flush()
        chapter = Chapter(user_id=1, story_id=original.id, volume_id=volume.id, chapter_number=1,
                          title='原章', novel_content='<p>林凡收起信件。</p>', content_version=5)
        db.add(chapter); db.flush()
        source_id, main_chapter_id = original.id, chapter.id
        novel_id = str(source_id)
        db.add(AnalyzerNovel(id=novel_id, story_id=source_id, title=original.title, total_chapters=1))
        db.flush()
        ac = AnalyzerChapter(novel_id=novel_id, chapter_num=1, title='原章', analysis_status='completed')
        db.add(ac); db.flush()
        digest = hashlib.sha256('林凡收起信件。'.encode()).hexdigest()
        chapter.facts_content_hash = digest
        chapter.facts_task_id = 'finished-source-task'
        fact = {'novel_id':novel_id,'chapter_id':1,'source_digest':digest,'characters':[]}
        db.add(AnalyzerChapterFact(novel_id=novel_id, chapter_id=ac.id, fact_json=fact, llm_model='saved-model'))
        db.add(AnalyzerChapterFactRevision(novel_id=novel_id, chapter_id=ac.id, kind='backup',
                    source_digest=digest, fingerprint='old-fingerprint', snapshot_json={'fact_json':fact}, origin_task_id='old-task'))
        payload = {'scope':'chapter','kind':'character','field':'emotion','entity_key':'林凡','target':'',
                   'operation':'replace','corrected_text':'警觉','chapter_id':main_chapter_id,
                   'chapter_number':1,'source_digest':digest}
        correction = AnalyzerEntityOverride(novel_id=novel_id, override_type='fact_correction',
                    override_key=correction_key('character','林凡','chapter','emotion',main_chapter_id), override_json=payload)
        db.add(correction)
        db.add(AnalyzerChapterEmbedding(novel_id=novel_id, chapter_num=1, doc='原文记忆', source_digest=digest,
                    embedding_space_id='existing-space', embedding=[0.1]*1024))
        db.commit()

    response = client.get(f'/api/stories/{source_id}/export')
    assert response.status_code == 200, response.text
    restored = client.post('/api/stories/import',content=response.content)
    assert restored.status_code == 200, restored.text
    target_id = restored.json()['id']
    with sessions() as db:
        target_chapter = db.scalar(select(Chapter).where(Chapter.story_id==target_id))
        target_fact = db.scalar(select(AnalyzerChapterFact).where(AnalyzerChapterFact.novel_id==str(target_id)))
        target_ac = db.get(AnalyzerChapter,target_fact.chapter_id)
        assert target_chapter.facts_content_hash == digest
        assert target_chapter.facts_task_id is None
        assert target_ac.novel_id == str(target_id) and target_ac.chapter_num == 1
        assert target_fact.fact_json == {**fact,'novel_id':str(target_id)}
        override = db.scalar(select(AnalyzerEntityOverride).where(AnalyzerEntityOverride.novel_id==str(target_id)))
        assert override.override_json['chapter_id'] == target_chapter.id != main_chapter_id
        assert override.override_key == correction_key('character','林凡','chapter','emotion',target_chapter.id)
        revision = db.scalar(select(AnalyzerChapterFactRevision).where(AnalyzerChapterFactRevision.novel_id==str(target_id)))
        assert revision.chapter_id == target_ac.id and revision.origin_task_id is None
        assert revision.snapshot_json['fact_json']['novel_id'] == str(target_id)
        assert revision.fingerprint == hashlib.sha256(json.dumps(revision.snapshot_json,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        vector = db.scalar(select(AnalyzerChapterEmbedding).where(AnalyzerChapterEmbedding.novel_id==str(target_id)))
        assert len(vector.embedding) == 1024 and vector.source_digest == digest
        assert vector.embedding_space_id == 'existing-space'
        assert db.get(Chapter,main_chapter_id).novel_content == '<p>林凡收起信件。</p>'
