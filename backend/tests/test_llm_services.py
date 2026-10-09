from tests.test_ai_conversations import client, _fresh_db
from app.core.database import SessionLocal
from shared.models.llm_endpoint import LLMEndpoint, LLMService
from app.services.llm_endpoint_service import decode_api_key


def payload():
    return dict(name='Service A',kind='text',base_url='https://example.com/v1',api_key='secret-a',revision=0,
                models=[dict(name='A',model='model-a'),dict(name='B',model='model-b')])


def test_one_service_many_models_and_stable_ids(client):
    r=client.post('/api/users/me/llm-services',json=payload())
    assert r.status_code==200,r.text
    s=r.json();ids=[m['id'] for m in s['models']]
    assert len(client.get('/api/users/me/llm-services').json())==1
    assert 'secret-a' not in r.text
    assert client.put('/api/users/me/task-models',json={'task':'analysis','endpoint_id':ids[1]}).status_code==200
    body=payload();body.update(revision=s['revision'],api_key='secret-b',models=[{'id':m['id'],'name':m['name'],'model':m['model']} for m in s['models']]+[dict(name='C',model='model-c')])
    result=client.put(f"/api/users/me/llm-services/{s['id']}",json=body)
    assert result.status_code==200,result.text
    assert [m['id'] for m in result.json()['models']][:2]==ids
    with SessionLocal() as db:
        assert db.query(LLMService).count()==1
        for e in db.query(LLMEndpoint):
            assert decode_api_key(e)=='secret-b'
            assert e.legacy_api_key_enc==b''
    rows=client.get('/api/users/me/task-models').json()
    assert next(t for t in rows if t['task']=='analysis')['endpoint_id']==ids[1]
    assert client.put(f"/api/users/me/llm-services/{s['id']}",json=body).status_code==409


def test_foreign_model_and_duplicate_ids_cannot_be_reparented(client):
    a=client.post('/api/users/me/llm-services',json=payload()).json()
    b=client.post('/api/users/me/llm-services',json=payload()).json()
    body=payload();body.update(revision=a['revision'],models=[dict(id=b['models'][0]['id'],name='bad',model='bad')])
    assert client.put(f"/api/users/me/llm-services/{a['id']}",json=body).status_code==400
    body['models']=[dict(name='one',model='duplicate'),dict(name='two',model='duplicate')]
    assert client.put(f"/api/users/me/llm-services/{a['id']}",json=body).status_code==400
    assert len(client.get('/api/users/me/llm-services').json()[0]['models'])==2


def test_shared_secret_not_sent_to_changed_destination(client):
    s=client.post('/api/users/me/llm-services',json=payload()).json()
    r=client.post('/api/users/me/llm-endpoints/test-connection',json=dict(kind='text',base_url='https://other.example/v1',model='a',service_id=s['id']))
    assert r.status_code==200 and r.json()['ok'] is False
    body=payload();body.pop('api_key');body.update(revision=s['revision'],base_url='https://other.example/v1')
    assert client.put(f"/api/users/me/llm-services/{s['id']}",json=body).status_code==400


def test_delete_model_preserves_service_and_clears_task_binding(client):
    s=client.post('/api/users/me/llm-services',json=payload()).json()
    client.put('/api/users/me/task-models',json={'task':'analysis','endpoint_id':s['models'][1]['id']})
    body=payload();body.update(revision=s['revision'],models=[dict(id=s['models'][0]['id'],name='A',model='model-a')])
    r=client.put(f"/api/users/me/llm-services/{s['id']}",json=body)
    assert r.status_code==200,r.text
    assert len(client.get('/api/users/me/llm-services').json())==1
    assert next(t for t in client.get('/api/users/me/task-models').json() if t['task']=='analysis')['endpoint_id'] is None


def test_first_model_matches_grouped_menu_after_removal(client):
    a=client.post('/api/users/me/llm-services',json=payload()).json()
    b=client.post('/api/users/me/llm-services',json=payload()).json()
    body=payload();body.update(revision=a['revision'],models=[dict(name='new',model='new')])
    result=client.put(f"/api/users/me/llm-services/{a['id']}",json=body)
    assert result.status_code==200,result.text
    rows=client.get('/api/users/me/llm-endpoints').json()
    assert rows[0]['model']=='new'
    assert rows[0]['is_active'] is True
    assert len([r for r in rows if r['is_active']])==1


def test_get_service_api_key(client):
    s = client.post('/api/users/me/llm-services', json=payload()).json()
    r = client.get(f"/api/users/me/llm-services/{s['id']}/api-key")
    assert r.status_code == 200
    assert r.json() == {'api_key': 'secret-a'}
