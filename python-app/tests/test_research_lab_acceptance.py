import sys,json
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_research_lab_fake_runtime_acceptance(tmp_path,monkeypatch):
    """Real import/approval/broker/dispatch/compile/review contracts; fake HTTP/Docker."""
    from core import orchestra_jobs as O,research_sharing as S,services,storage,budget as B
    from core.research_engines import run_engine
    from core.research_project import sha
    from orchestra_fixtures import orchestra_request
    from test_research_export import fake_compile
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json');monkeypatch.setattr(B,'BUDGET',B.Budget())
    r=orchestra_request(tmp_path,execution_consent=True);r['runtime_manifest']={'image_digest':'sha256:'+'0'*64}
    (tmp_path/'research_sharing.json').write_text(json.dumps(r['grants']))
    monkeypatch.setattr(O,'orchestra_runtime_diagnostic',lambda _: {'available':True,'status':'ready'})
    def response(*a,**kw):
        assert 'EVALUATOR_ONLY' not in json.dumps(kw['json'])
        res=services.requests.Response();res.status_code=200;res._content_consumed=True
        res._content=json.dumps({'choices':[{'message':{'content':'A bounded synthetic section with no new experiment. '*8},'finish_reason':'stop'}],'usage':{'prompt_tokens':60,'completion_tokens':40}}).encode();return res
    monkeypatch.setattr(services.requests,'post',response)
    def isolated(spec,*,on_message,should_stop):
        reply=on_message({'type':'request','schema':1,'job_id':r['job_id'],'request_id':'acceptance-1','capability':on_message.capability,'kind':'model','payload':{'role':'orchestra_writer','model':r['models']['writer'],'messages':[{'role':'user','content':'Describe approved observations only.'}],'max_tokens':1024}})
        assert reply['status']=='ok'
        out=Path(spec['output_stage']);tables=O._tex_tables(r)
        tex='% LABS_TABLE_BEGIN results\n'+tables['results']+'\n% LABS_TABLE_END results'
        (out/'main.tex').write_text(tex,newline='');(out/'engine.json').write_text(json.dumps({'success':True,'completed_stages':['outline','literature','sections','reflection','compile']}))
        compiled=fake_compile(spec)
        # Native compile jobs export a final main.log; the adapted worker's
        # allowlist exports only compile.log. Keep the fake boundary identical.
        compiled['artifacts']=[a for a in compiled['artifacts'] if a['path']!='main.log']
        for name in ('main.tex','engine.json'):
            data=(out/name).read_bytes();compiled['artifacts'].append({'path':name,'bytes':len(data),'sha256':sha(data)})
        return compiled
    from core import isolated_jobs as J
    monkeypatch.setattr(J,'run_isolated',isolated)
    result=run_engine(r,api_key='synthetic-key',should_stop=lambda:False,workspace_base=tmp_path,output=tmp_path/'adapted')
    assert result['execution_status']=='complete' and result['production_usage']['requests']==1, result.get('error')
    # A second exact saved draft yields a common PDF packet, never a false match.
    from core import workspace as W
    from core.research_documents import compare_engine_runs
    other=tmp_path/'native';(other/'outputs').mkdir(parents=True)
    import shutil
    for name in ('main.pdf','main.tex'):shutil.copyfile(tmp_path/'adapted/outputs'/name,other/'outputs'/name)
    native={**result,'engine':'labs'};W.atomic_write(other/'engine_result.json',json.dumps(native).encode())
    packet=tmp_path/'paired';comparison=compare_engine_runs(other,tmp_path/'adapted',packet)
    assert not comparison['matched_engine_study_verified'] and not comparison['controlled_ablation_verified']
    from core.research_reviews import append_decision,read_packet,export_review
    event=append_decision(tmp_path/'journal',packet,'pair-1','tie',reviewer='Test operator',notes='Synthetic integration test only',decided_at='2026-11-21T00:00:00Z')
    assert event['packet_sha256']==read_packet(packet)['sha256']
    grants=S.empty_store()
    for name,h in read_packet(packet)['files'].items():grants=S.grant(grants,{'id':name,'kind':'review_asset','sha256':h},'human_review','test-reviewer',reviewer='Test operator',granted_at='2026-11-21T00:00:00Z')
    export_review(packet,tmp_path/'blinded',grants=grants,recipient='test-reviewer')
    assert not (tmp_path/'blinded/private').exists()
