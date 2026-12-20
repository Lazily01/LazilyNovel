import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.core.storage import LocalStorage
from app.main import app
from app.models.analysis_result import AnalysisResult
from app.models.chapter_revision import ChapterRevision
from app.models.craft_doc import CraftDoc
from app.models.prompt_template import PromptTemplate
from app.routers import import_export
from shared.models.chapter import Chapter
from shared.models.story import Story, Volume
from shared.models.user import User, UserRole


def package(manifest):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False))
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    Base.metadata.create_all(engine)
    monkeypatch.setattr(import_export, 'storage', LocalStorage(tmp_path))
    with SessionLocal() as db:
        if db.get(User, 1) is None:
            db.add(User(id=1, username='backup-admin', password_hash='x', role=UserRole.admin))
            db.commit()
    return TestClient(app, raise_server_exceptions=False)


def test_backup_preserves_authoring_state_and_remaps_relationships(client):
    with SessionLocal() as db:
        template = PromptTemplate(name='私有文风', content='克制的叙述', creator_id=1)
        db.add(template); db.flush()
        story = Story(user_id=1, title='备份往返样本', length_type='short', perspective='first',
                      audience='female', genre='悬疑', era='现代', style_constraint='{"tone":"quiet"}',
                      style_template_id=template.id, plots=[{'id':'one','text':'调查'}])
        db.add(story); db.flush()
        ids = []
        for number in (1, 2):
            volume = Volume(user_id=1, story_id=story.id, volume_number=number, title=f'卷{number}')
            db.add(volume); db.flush()
            chapter = Chapter(user_id=1, story_id=story.id, volume_id=volume.id, chapter_number=number,
                              title=f'章{number}', novel_content=f'<p>正文{number}</p>', content_version=8)
            db.add(chapter); db.flush(); ids.append(chapter.id)
            db.add(ChapterRevision(chapter_id=chapter.id, novel_content=f'<p>旧稿{number}</p>', word_count=3))
        bible = {'word_count':1234, 'world_rules':['只有收信人能拆信'], 'protagonist':{'name':'林凡'}}
        db.add(AnalysisResult(story_id=story.id, analysis_type='story_bible', payload=json.dumps(bible)))
        db.add(AnalysisResult(story_id=story.id, chapter_id=ids[0], analysis_type='consistency', payload='{"ok":true}'))
        db.add(CraftDoc(user_id=1, story_id=story.id, kind='progress', title='连续性账本', content='保留线索来源。'))
        db.commit(); original_id = story.id
        original_created = story.created_at

    exported = client.get(f'/api/stories/{original_id}/export')
    assert exported.status_code == 200
    restored = client.post('/api/stories/import', content=exported.content)
    assert restored.status_code == 200, restored.text
    with SessionLocal() as db:
        copy = db.get(Story, restored.json()['id'])
        assert copy.id != original_id
        assert (copy.length_type, copy.perspective, copy.audience, copy.genre, copy.era) == ('short','first','female','悬疑','现代')
        assert copy.plots == [{'id':'one','text':'调查'}]
        assert copy.style_constraint == '{"tone":"quiet"}'
        assert copy.created_at == original_created
        assert db.get(PromptTemplate, copy.style_template_id).content == '克制的叙述'
        assert [v.title for v in copy.volumes] == ['卷1','卷2']
        assert [c.volume_id for c in copy.chapters] == [v.id for v in copy.volumes]
        assert [c.novel_content for c in copy.chapters] == ['<p>正文1</p>','<p>正文2</p>']
        assert [c.content_version for c in copy.chapters] == [8,8]
        assert [c.revisions[0].novel_content for c in copy.chapters] == ['<p>旧稿1</p>','<p>旧稿2</p>']
        assert json.loads(db.query(AnalysisResult).filter_by(story_id=copy.id,analysis_type='story_bible').one().payload) == bible
        check = db.query(AnalysisResult).filter_by(story_id=copy.id,analysis_type='consistency').one()
        assert check.chapter_id == copy.chapters[0].id
        assert db.query(CraftDoc).filter_by(story_id=copy.id).one().content == '保留线索来源。'
        assert db.get(Chapter, ids[0]).novel_content == '<p>正文1</p>'


@pytest.mark.parametrize('manifest', [
    [], {'format':'lazilynovel.story.export','version':'oops','story':{}},
    {'format':'lazilynovel.story.export','version':2,'story':{'chapters':['bad']}},
    {'format':'lazilynovel.story.export','version':2,'story':{'chapters':[{'chapter_number':1},{'chapter_number':1}]}},
])
def test_invalid_manifest_is_a_client_error_without_partial_story(client, manifest):
    with SessionLocal() as db:
        count = db.query(Story).count()
    response = client.post('/api/stories/import', content=package(manifest))
    assert response.status_code == 400, response.text
    with SessionLocal() as db:
        assert db.query(Story).count() == count


def test_legacy_v2_package_remains_importable(client):
    response = client.post('/api/stories/import', content=package({
        'format':'lorevista.story.export','version':2,
        'story':{'title':'旧备份','chapters':[{'chapter_number':1,'title':'旧章','novel_content':'<p>保留旧稿</p>'}]},
    }))
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        story = db.get(Story, response.json()['id'])
        assert story.chapters[0].title == '旧章'
        assert story.chapters[0].novel_content == '<p>保留旧稿</p>'


def test_failed_asset_import_rolls_back_new_files_and_database_rows(client):
    manifest = {'format':'lazilynovel.story.export','version':2,'story':{
        'title':'应完整回滚','cover_image':'assets/cover.png',
        'chapters':[{'chapter_number':1,'images':[{'image_number':1,'image_path':'assets/missing.png'}]}],
    }}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,'w') as zf:
        zf.writestr('manifest.json',json.dumps(manifest))
        zf.writestr('assets/cover.png',b'test-image-bytes')
    with SessionLocal() as db:
        count = db.query(Story).count()
    response = client.post('/api/stories/import',content=buf.getvalue())
    assert response.status_code == 400
    with SessionLocal() as db:
        assert db.query(Story).count() == count
    assert not [p for p in import_export.storage.root.rglob('*') if p.is_file()]


def test_v3_rejects_missing_sections_and_cross_book_references(client):
    with SessionLocal() as db:
        original = Story(user_id=1,title='引用边界')
        db.add(original); db.flush()
        db.add(Chapter(user_id=1,story_id=original.id,chapter_number=1,novel_content='<p>原文</p>'))
        db.add(AnalysisResult(story_id=original.id,analysis_type='story_bible',payload='{}'))
        db.commit(); original_id = original.id
    archive = client.get(f'/api/stories/{original_id}/export').content
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(archive)).read('manifest.json'))
    missing = {**manifest,'related':{}}
    assert client.post('/api/stories/import',content=package(missing)).status_code == 400
    manifest['related']['analysis_results'][0]['story_id'] = 2147483647
    response = client.post('/api/stories/import',content=package(manifest))
    assert response.status_code == 400
    with SessionLocal() as db:
        assert db.get(Story,original_id).chapters[0].novel_content == '<p>原文</p>'


@pytest.mark.parametrize('valid', [True, False])
def test_restored_memory_rebinds_valid_signatures_without_certifying_invalid_ones(valid):
    from app.services.story_package import _remap_fact
    from src.models.chapter_fact import ChapterFact
    from src.extraction.chapter_grounding import _source_stage_signature
    from src.db.chapter_fact_store import _scene_fact_signature
    fact = ChapterFact(novel_id='12', chapter_id=3, source_digest='a'*64,
                       source_review_complete=True, semantic_reviews=[])
    fact.source_review_signature = _source_stage_signature(fact) if valid else 'invalid-source-signature'
    snapshot = {'fact_json':fact.model_dump(), 'scenes_json':{
        'fact_signature':_scene_fact_signature(fact) if valid else 'invalid-scene-signature', 'scenes':[],
    }}
    _remap_fact(snapshot, 99)
    restored = ChapterFact.model_validate(snapshot['fact_json'])
    assert restored.novel_id == '99' and restored.chapter_id == 3
    if valid:
        assert restored.source_review_signature == _source_stage_signature(restored)
        assert snapshot['scenes_json']['fact_signature'] == _scene_fact_signature(restored)
    else:
        assert restored.source_review_signature == 'invalid-source-signature'
        assert snapshot['scenes_json']['fact_signature'] == 'invalid-scene-signature'
