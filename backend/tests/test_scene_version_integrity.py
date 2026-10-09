"""Offline scene-source regressions, staged outside the paid backend watch tree."""
import asyncio
import copy
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from tests.test_context_fact_freshness import fact_storage

@pytest.fixture
def scene_service(monkeypatch):
    from src.services.scene_extractor import api
    from src.models.chapter_fact import ChapterFact, CharacterFact
    from src.services.foreshadowing_service import source_digest
    from src.extraction import scene_llm_extractor
    from src.infra import llm_client
    text='角色甲在房间里看书。'
    fact=ChapterFact(chapter_id=1,novel_id='scene-test',source_digest=source_digest(text),characters=[CharacterFact(name='角色甲')])
    state=SimpleNamespace(text=text,raw=fact.model_dump(),fact=fact,scenes=[{'summary':'读取成功'}],calls=0,writes=[],valid=True,gate=None,started=asyncio.Event(),before_write=None)
    async def load_facts(*args,**kwargs):
        return [ChapterFact.model_validate(state.raw)] if state.valid else []
    async def source(*args,**kwargs):return {1:state.text}
    async def raw(*args,**kwargs):return {'fact':copy.deepcopy(state.raw)}
    async def write(*args,**kwargs):
        if state.before_write:state.before_write()
        state.writes.append(kwargs)
        return kwargs['expected_fact_json']==state.raw and kwargs['expected_content']==state.text
    class Extractor:
        def __init__(self,*args):pass
        async def extract(self,*args):
            state.calls+=1;state.started.set()
            if state.gate:await state.gate.wait()
            return state.scenes
    monkeypatch.setattr(api,'_load_chapter_facts',load_facts)
    monkeypatch.setattr(api,'_load_source_texts',source)
    monkeypatch.setattr(api.chapter_fact_store,'get_chapter_fact',raw)
    monkeypatch.setattr(api.chapter_fact_store,'update_scenes',write)
    monkeypatch.setattr(scene_llm_extractor,'SceneLLMExtractor',Extractor)
    monkeypatch.setattr(llm_client,'get_llm_client',lambda:object())
    api.invalidate_scene_cache('scene-test')
    state.api=api
    return state

async def test_body_changed_while_model_waits_rejects_without_write(scene_service):
    from shared.exceptions import BadRequest
    state=scene_service;state.gate=asyncio.Event()
    task=asyncio.create_task(state.api.extract_scenes_llm('scene-test',701,1,state.text,state.fact))
    await state.started.wait();state.text='作者已改写正文。';state.gate.set()
    with pytest.raises(BadRequest):await task
    assert state.writes==[]

async def test_same_body_fact_changed_while_model_waits_cannot_publish(scene_service):
    from shared.exceptions import BadRequest
    state=scene_service;state.gate=asyncio.Event()
    task=asyncio.create_task(state.api.extract_scenes_llm('scene-test',701,1,state.text,state.fact))
    await state.started.wait();changed=copy.deepcopy(state.raw);changed['characters'][0]['name']='已纠正角色';state.raw=changed;state.gate.set()
    with pytest.raises(BadRequest):await task
    assert state.writes[0]['expected_fact_json']!=state.raw

async def test_body_changed_after_postcheck_still_requires_store_source_cas(scene_service):
    from shared.exceptions import BadRequest
    state=scene_service
    state.before_write=lambda:setattr(state,'text','正文在最后检查之后变了。')
    with pytest.raises(BadRequest):await state.api.extract_scenes_llm('scene-test',701,1,state.text,state.fact)
    assert state.writes[0]['expected_content']!=state.text

async def test_excluded_or_incomplete_fact_stops_before_model(scene_service):
    from shared.exceptions import BadRequest
    state=scene_service;state.valid=False
    with pytest.raises(BadRequest):await state.api.extract_scenes_llm('scene-test',701,1,state.text,state.fact)
    assert state.calls==0 and state.writes==[]

async def test_valid_empty_scene_result_is_written_with_version_checks(scene_service):
    state=scene_service;state.scenes=[]
    assert await state.api.extract_scenes_llm('scene-test',701,1,state.text,state.fact)==[]
    assert len(state.writes)==1 and state.writes[0]['expected_fact_json']==state.raw

async def test_length_budget_rejects_before_any_paid_scene_call(scene_service,monkeypatch):
    from src.infra import context_budget
    from shared.exceptions import BadRequest
    monkeypatch.setattr(context_budget,'get_budget',lambda:SimpleNamespace(scene_max_chapter_len=3))
    state=scene_service
    with pytest.raises(BadRequest,match='预算'):await state.api.extract_scenes_llm('scene-test',701,1,state.text,state.fact)
    assert state.calls==0 and state.writes==[]

async def test_rule_cache_uses_title_and_fact_content(monkeypatch):
    from src.services.scene_extractor import api
    from src.models.chapter_fact import ChapterFact,CharacterFact
    from src.services.foreshadowing_service import source_digest
    state=SimpleNamespace(title='原题',name='原角色',calls=[])
    async def chapter(*args):return {'content':'正文。','title':state.title}
    async def facts(*args,**kwargs):return [ChapterFact(chapter_id=1,novel_id='cache-test',source_digest=source_digest('正文。'),characters=[CharacterFact(name=state.name)])]
    def split(text,title,num,data):state.calls.append((title,data['characters'][0]['name']));return [{'title':title,'characters':[state.name]}]
    monkeypatch.setattr(api.chapter_store,'get_chapter_content',chapter)
    monkeypatch.setattr(api,'_load_chapter_facts',facts)
    monkeypatch.setattr(api,'_split_into_scenes',split)
    api.invalidate_scene_cache('cache-test')
    first=await api.extract_scenes('cache-test',1)
    assert await api.extract_scenes('cache-test',1)==first and len(state.calls)==1
    state.title='改题';assert (await api.extract_scenes('cache-test',1))[0]['title']=='改题'
    state.name='纠正角色';assert (await api.extract_scenes('cache-test',1))[0]['characters']==['纠正角色']
    assert len(state.calls)==3

async def test_rule_read_changed_during_fact_await_is_not_cached_current(monkeypatch):
    from src.services.scene_extractor import api
    from shared.exceptions import BadRequest
    state={'content':'旧正文。'}
    async def chapter(*args):return {'content':state['content'],'title':'章名'}
    async def facts(*args,**kwargs):state['content']='新正文。';return []
    monkeypatch.setattr(api.chapter_store,'get_chapter_content',chapter)
    monkeypatch.setattr(api,'_load_chapter_facts',facts)
    api.invalidate_scene_cache('cache-race')
    with pytest.raises(BadRequest):await api.extract_scenes('cache-race',1)
    assert not api._scene_cache.get('cache-race')

async def test_store_same_body_fact_change_invalidates_scene_and_rejects_old_snapshot(fact_storage):
    from src.db import chapter_fact_store as store
    from src.services.foreshadowing_service import source_digest
    from shared.models.analyzer import AnalyzerChapterFact
    body='有效前章人物正在行动。';snapshot=(await store.get_chapter_fact('context-test',799))['fact']
    assert await store.update_scenes('context-test',799,[{'summary':'旧事实精修'}],expected_source_digest=source_digest(body),expected_fact_json=snapshot,expected_content=body)
    with Session(fact_storage) as db:
        row=db.get(AnalyzerChapterFact,901);changed=copy.deepcopy(row.fact_json);changed['characters'][0]['appearance']='纠正后的状态';row.fact_json=changed;db.commit()
    assert await store.get_chapter_scenes('context-test',799) is None
    assert await store.get_all_scenes('context-test')==[]
    assert not await store.update_scenes('context-test',799,[{'summary':'迟到结果'}],expected_source_digest=source_digest(body),expected_fact_json=snapshot,expected_content=body)
    with Session(fact_storage) as db:assert db.get(AnalyzerChapterFact,901).scenes_json['scenes']==[{'summary':'旧事实精修'}]

async def test_store_body_change_without_fact_sync_rejects_old_request(fact_storage):
    from src.db import chapter_fact_store as store
    from src.services.foreshadowing_service import source_digest
    from shared.models.analyzer import AnalyzerChapter
    body='有效前章人物正在行动。';snapshot=(await store.get_chapter_fact('context-test',799))['fact']
    with Session(fact_storage) as db:db.get(AnalyzerChapter,799).content='正文刚变，事实还旧。';db.commit()
    assert not await store.update_scenes('context-test',799,[{'summary':'旧请求'}],expected_source_digest=source_digest(body),expected_fact_json=snapshot,expected_content=body)

async def test_empty_verified_result_survives_get_without_rule_fallback(fact_storage,monkeypatch):
    from src.db import chapter_fact_store as store,novel_store,chapter_store
    from src.services.foreshadowing_service import source_digest
    from src.api.routes import scenes as route
    body='有效前章人物正在行动。';snapshot=(await store.get_chapter_fact('context-test',799))['fact']
    assert await store.update_scenes('context-test',799,[],expected_source_digest=source_digest(body),expected_fact_json=snapshot,expected_content=body)
    assert await store.get_chapter_scenes('context-test',799)==[]
    async def novel(*args):return {'title':'测试'}
    async def chapter(*args):return {'id':799}
    monkeypatch.setattr(novel_store,'get_novel',novel);monkeypatch.setattr(chapter_store,'get_chapter_content',chapter)
    result=await route.get_chapter_scenes('context-test',1)
    assert result['source']=='llm' and result['verified_empty'] and result['scenes']==[]

@pytest.mark.parametrize('payload',['not JSON','{"scenes": []','[1,2]','[{"title":"无范围"}]','{"scenes":"bad"}'])
def test_bad_scene_output_is_not_converted_to_verified_empty(payload):
    from src.extraction.scene_llm_extractor import SceneLLMExtractor
    extractor=SceneLLMExtractor.__new__(SceneLLMExtractor)
    with pytest.raises(ValueError):extractor._parse_and_validate(payload,1,3)

@pytest.mark.parametrize('payload',['[]','{"scenes": []}','```json\n[]\n```'])
def test_valid_empty_scene_json_is_accepted(payload):
    from src.extraction.scene_llm_extractor import SceneLLMExtractor
    extractor=SceneLLMExtractor.__new__(SceneLLMExtractor)
    assert extractor._parse_and_validate(payload,1,3)==[]

async def test_extractor_over_budget_does_not_send_prefix_to_model(monkeypatch):
    from src.extraction.scene_llm_extractor import SceneLLMExtractor
    from src.extraction import scene_llm_extractor as module
    monkeypatch.setattr(module,'get_budget',lambda:SimpleNamespace(scene_max_chapter_len=3))
    extractor=SceneLLMExtractor.__new__(SceneLLMExtractor)
    class LLM:
        async def generate(self,**kwargs):raise AssertionError('不应付费调用')
    extractor.llm=LLM()
    with pytest.raises(ValueError,match='长度预算'):await extractor.extract('这是完整但超预算的正文',1,None)
