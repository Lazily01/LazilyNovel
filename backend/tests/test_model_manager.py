from types import SimpleNamespace
from uuid import uuid4
import pytest
from app.routers import llm_endpoints as route
from tests.test_ai_conversations import client, story_id, _fresh_db

@pytest.mark.asyncio
async def test_inline_test_keeps_secret_at_saved_destination(monkeypatch):
    monkeypatch.setattr(route.llm_endpoint_service, 'get_owned', lambda *a: SimpleNamespace(base_url='https://saved.example/v1', protocol='openai'))
    monkeypatch.setattr(route.llm_endpoint_service, 'decode_api_key', lambda *a: pytest.fail('secret must not be decoded'))
    result = await route.test_connection(route.TestConnectionRequest(kind='text',base_url='https://other.example/v1',model='m',endpoint_id=1),object(),SimpleNamespace(id=1))
    assert result['ok'] is False

@pytest.mark.asyncio
async def test_image_test_uses_generation_and_does_not_accept_404(monkeypatch):
    requests=[]
    class Client:
        def __init__(self, **kw):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
        async def post(self,url,**kw):
            requests.append((url,kw['json']))
            return SimpleNamespace(status_code=404)
    monkeypatch.setattr(route.httpx,'AsyncClient',Client)
    assert (await route._test_image('https://images.example/v1/','fake','image-id'))['ok'] is False
    assert requests[0][0]=='https://images.example/v1/images/generations'
    assert requests[0][1]['model']=='image-id'

def test_turn_persists_selected_model_and_rejects_wrong_type(client,story_id,monkeypatch):
    from app.services import conversation_turns
    from app.core.database import SessionLocal
    from app.models.conversation_turn import ConversationTurn
    monkeypatch.setattr(conversation_turns,'launch_turn',lambda *a:None)
    def endpoint(kind):
        response=client.post('/api/users/me/llm-endpoints',json={'kind':kind,'name':kind,'base_url':'https://example.com/v1','model':'test','api_key':'fake'})
        assert response.status_code==200
        return response.json()['id']
    text_id=endpoint('text');image_id=endpoint('image')
    conv=client.post(f'/api/stories/{story_id}/conversations',json={}).json()['id']
    body={'request_id':str(uuid4()),'content':'test','endpoint_id':text_id}
    result=client.post(f'/api/conversations/{conv}/turns',json=body)
    assert result.status_code==200,result.text
    with SessionLocal() as db:assert db.get(ConversationTurn,result.json()['id']).endpoint_id==text_id
    body['endpoint_id']=image_id
    assert client.post(f'/api/conversations/{conv}/turns',json=body).status_code==400
    body['endpoint_id']=999999
    assert client.post(f'/api/conversations/{conv}/turns',json=body).status_code==404

def test_analysis_slot_is_independent_and_can_be_cleared(client):
    from app.core.database import SessionLocal
    from src.db.main_app_bridge import _active_endpoint_sync
    endpoints=[]
    for name in ['default-text','analysis-text']:
        e=client.post('/api/users/me/llm-endpoints',json={'kind':'text','name':name,'base_url':'https://example.com/v1','model':name,'api_key':'fake'}).json()
        endpoints.append(e)
    result=client.put('/api/users/me/task-models',json={'task':'analysis','endpoint_id':endpoints[1]['id']})
    assert result.status_code==200
    with SessionLocal() as db:assert _active_endpoint_sync(db,'text')['model']=='analysis-text'
    client.put('/api/users/me/task-models',json={'task':'analysis','endpoint_id':None})
    with SessionLocal() as db:assert _active_endpoint_sync(db,'text')['model']=='default-text'

def test_add_same_service_model_reuses_key_without_exposing_it(client):
    data={'kind':'text','name':'first','base_url':'https://example.com/v1','model':'first','api_key':'fake-key'}
    original=client.post('/api/users/me/llm-endpoints',json=data).json()
    payload={k:v for k,v in data.items() if k!='api_key'}
    payload.update(name='second',model='second',source_endpoint_id=original['id'])
    result=client.post('/api/users/me/llm-endpoints',json=payload)
    assert result.status_code==200
    assert 'api_key' not in result.json()
    payload['base_url']='https://other.example/v1'
    assert client.post('/api/users/me/llm-endpoints',json=payload).status_code==400
