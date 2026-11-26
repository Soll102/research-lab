import io,json,sys,threading,time
from pathlib import Path
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def make(tmp_path,**kw):
    from orchestra_fixtures import orchestra_request
    from core.orchestra_broker import OrchestraBroker
    request=orchestra_request(tmp_path);request['execution_consent']=True
    calls=[]
    crew=SimpleNamespace(ask=lambda *a,**k:calls.append((a,k)) or 'Response body',production_budget=SimpleNamespace(snapshot=lambda:{'actual_tokens':None,'usage_complete':False}),role_models={})
    broker=OrchestraBroker(request,crew,'ephemeral',**kw)
    return broker,crew,calls,request

def message(request,**kw):
    return {'type':'request','schema':1,'job_id':request['job_id'],'request_id':'r1','capability':'ephemeral','kind':'model','payload':{'role':'orchestra_writer','model':request['models']['writer'],'messages':[{'role':'user','content':'A bounded request'}],'max_tokens':1024},**kw}

def test_job_role_capability_replay_denied_without_quota(tmp_path):
    broker,crew,calls,r=make(tmp_path)
    for kw in [{'job_id':'wrong'},{'capability':'wrong'},{'payload':{'role':'writer'}}]:assert broker.handle(message(r,**kw))['status']=='denied'
    assert not calls
    assert broker.handle(message(r))['status']=='ok'
    assert broker.handle(message(r))['status']=='denied' and len(calls)==1
    assert calls[0][1]['include_run_memory'] is False and calls[0][1]['include_workspace_context'] is False

def test_revocation_between_http_retries_and_cancel(tmp_path):
    from core import research_sharing as S
    current={};broker,crew,calls,r=make(tmp_path,current_grants=lambda:current['grants']);current['grants']=r['grants']
    crew.before_provider_dispatch()
    current['grants']=S.revoke(current['grants'],current['grants']['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')
    with pytest.raises(PermissionError):crew.before_provider_dispatch()
    broker.close();assert broker.handle(message(r))['status']=='denied'
    assert 'ephemeral' not in broker.redact('ephemeral')

def test_role_pools_are_instance_local(tmp_path):
    from core import budget,storage
    from core.crew import Crew
    before=dict(budget.ROLE_MODELS)
    from orchestra_fixtures import MODEL
    a=Crew('test','key',out_dir=tmp_path/'a',workspace_base=tmp_path,role_models={'orchestra_writer':[MODEL]})
    b=Crew('test','key',out_dir=tmp_path/'b',workspace_base=tmp_path)
    assert a.role_models and not b.role_models and before==budget.ROLE_MODELS

def test_pipe_demultiplexes_reverse_order_responses():
    from tools.orchestra_worker.protocol import BrokerClient
    import queue
    class In:
        def __init__(self):self.q=queue.Queue()
        def readline(self):return self.q.get(timeout=3)
    class Out:
        def __init__(self):self.rows=[];self.lock=threading.Lock()
        def write(self,text):
            with self.lock:self.rows.append(json.loads(text))
        def flush(self):pass
    inp,out=In(),Out();client=BrokerClient('job','cap',reader=inp,writer=out,timeout=3)
    values={}
    threads=[threading.Thread(target=lambda n=n:values.update({n:client.exchange('sources',{'query':n})})) for n in ('first','second')]
    for t in threads:t.start()
    deadline=time.monotonic()+2
    while len(out.rows)<2 and time.monotonic()<deadline:time.sleep(.01)
    for m in reversed(out.rows):inp.q.put(json.dumps({'schema':1,'job_id':'job','request_id':m['request_id'],'status':'ok','result':m['payload']['query']})+'\n')
    for t in threads:t.join(3)
    inp.q.put('');assert values=={'first':'first','second':'second'}

def test_real_crew_transport_blocks_revoked_mandatory_retry(tmp_path,monkeypatch):
    from core import services,storage,budget as B,research_sharing as S
    from core.crew import Crew
    from core.run_budget import RunBudget
    from core.orchestra_broker import OrchestraBroker
    from orchestra_fixtures import orchestra_request
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json')
    monkeypatch.setattr(B,'BUDGET',B.Budget());monkeypatch.setattr(services,'_NO_DISABLE_REASONING',set())
    r=orchestra_request(tmp_path,execution_consent=True);current={'grants':r['grants']};calls=[]
    crew=Crew('Test existing observations','fake-key',out_dir=tmp_path/'run',workspace_base=tmp_path,production_budget=RunBudget())
    broker=OrchestraBroker(r,crew,'ephemeral',current_grants=lambda:current['grants'])
    def post(*a,**kw):
        calls.append(kw)
        current['grants']=S.revoke(current['grants'],current['grants']['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')
        response=services.requests.Response();response.status_code=400;response._content=b'{"error":{"message":"Reasoning is mandatory"}}';response._content_consumed=True;return response
    monkeypatch.setattr(services.requests,'post',post)
    result=broker.handle(message(r))
    assert result['status']=='denied' and len(calls)==1 and crew.production_budget.snapshot()['requests']==1
