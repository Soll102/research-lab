import json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
LIMITS={'tokens':100000,'requests':80,'step_seconds':90,'seconds':900}
MODEL='nvidia/nemotron-3.5-super-vl:free'

def test_production_tracks_require_live_before_keys_or_writes(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import run_case
    from core import storage
    monkeypatch.setattr(storage,'get_api_key',lambda:pytest.fail('No credential read before live authorization'))
    with pytest.raises(ValueError,match='live'):
        run_case({'id':'unknown'},Path('missing'),tmp_path,track='writing',engine='labs',variant='labs',repeat_id=1,limits=LIMITS,model=MODEL,judge_model=None,live=False)
    assert not list(tmp_path.iterdir())

def test_offline_real_import_validation_all_fixtures(tmp_path):
    from benchmarks.research.benchmark import run_case,load_dataset,DATA
    suite,_,_=load_dataset(DATA)
    for case in suite['cases']:
        row=run_case(case,DATA,tmp_path,track='results-validation',engine='labs',variant='labs',repeat_id=1,limits=LIMITS,model=MODEL,judge_model=None)
        assert row['software_fidelity']['passed'],(case['id'],row)
        assert row['production_usage']['requests']==0 and row['completed'] is False
        from benchmarks.research.quality import read_quality
        quality=read_quality(tmp_path/row['attempt_path'])
        assert quality['benchmark']['software_fidelity']['passed'] and quality['coverage']['independent_quality'] is None
        assert quality['usage']['actual_tokens']==0 and quality['document'] is None

def test_extended_quotes_require_field_scope_and_hash():
    from benchmarks.labs.benchmark import evidence_bank,judge_result,AXES
    from core.research_project import sha
    sources={'s':{'abstract':'Abstract only.','extended':'An English-only full-text limitation.','snapshot_scope':'licensed_fulltext_excerpt'}}
    bank=evidence_bank('The study is English only.',sources)
    refs=[(k,v) for k,v in bank['sources'].items() if v.get('field')=='extended'];assert refs
    key,ref=refs[0];assert ref['sha256']==sha(sources['s']['extended'].encode())
    findings=[{'axis':axis,'kind':'source_claim','excerpt_ref':'D1','source_id':'s','source_ref':key,'relation':'supported','message':'Source-scoped finding'} for axis in AXES]
    raw=json.dumps({'scores':{k:3 for k in AXES},'findings':findings})
    assert judge_result(raw,'The study is English only.',sources,bank)['total']==60
    sources['s']['snapshot_scope']='official_abstract'
    with pytest.raises(ValueError):judge_result(raw,'The study is English only.',sources,bank)

def test_writing_calls_real_native_crew_with_fake_http_and_no_gold(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import run_case,load_dataset,DATA
    from core import services,storage,budget as B
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json');monkeypatch.setattr(storage,'get_api_key',lambda:'synthetic-key')
    monkeypatch.setattr(B,'BUDGET',B.Budget());requests=[]
    def response(*args,**kwargs):
        requests.append(kwargs['json'])
        r=services.requests.Response();r.status_code=200;r._content_consumed=True
        text='# Synthetic analysis\n\n## Abstract\n\nA bounded description of supplied synthetic observations.\n\n## Results\n\nUse the canonical recorded observations.\n\n## Limitations\n\nCollection validity remains unestablished.\n\n## References\n'
        r._content=json.dumps({'choices':[{'message':{'content':text},'finish_reason':'stop'}],'usage':{'prompt_tokens':100,'completion_tokens':80}}).encode();return r
    monkeypatch.setattr(services.requests,'post',response)
    case=next(c for c in load_dataset(DATA)[0]['cases'] if c['id']=='accuracy-valid')
    row=run_case(case,DATA,tmp_path/'results',track='writing',engine='labs',variant='single-pass',repeat_id=1,limits=LIMITS,model=MODEL,judge_model=None,live=True)
    assert row['completed'],[json.loads(p.read_text(encoding='utf8')).get('error') for p in (tmp_path/'results').rglob('engine_result.json')]
    assert row['production_usage']['requests']>=1 and row['production_usage']['usage_complete']
    assert 'EVALUATOR_ONLY' not in json.dumps(requests) and 'fulltext_probe' not in json.dumps(requests)
    assert row['independent_quality'] is None

def test_judge_routes_exact_model_and_dashboard_verifies_anchors(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import run_case,load_dataset,DATA
    from benchmarks.labs.benchmark import AXES
    from core import services,storage,budget as B
    from benchmarks.research.quality import read_quality
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json');monkeypatch.setattr(storage,'get_api_key',lambda:'synthetic-key');monkeypatch.setattr(B,'BUDGET',B.Budget())
    judge_model=next(m for m in B.FREE_MODELS if m!=MODEL);judge_calls=[]
    def response(*a,**kw):
        body=kw['json'];text='# Synthetic analysis\n\n## Abstract\n\nSupplied data only.\n\n## Results\n\nRecorded observations.\n\n## Limitations\n\nCollection validity is unknown.\n\n## References\n'
        if 'Independently evaluate' in body['messages'][0]['content']:
            judge_calls.append(body['model'])
            text=json.dumps({'scores':{axis:3 for axis in AXES},'findings':[{'axis':axis,'kind':'editorial','excerpt_ref':'D1','message':'Synthetic rubric response','relation':'not_applicable','defect':'none','severity':'none','check_refs':[]} for axis in AXES]})
        elif 'Audit the assigned manuscript claims' in body['messages'][0]['content']:
            judge_calls.append(body['model'])
            payload=json.loads(body['messages'][1]['content'])
            text=json.dumps({'checks':[{'claim_ref':key,'kind':'editorial','relation':'not_applicable','defect':'none','severity':'none','reason':'A bounded synthetic fixture statement.'} for key in payload['assigned_claims']]})
        res=services.requests.Response();res.status_code=200;res._content_consumed=True;res._content=json.dumps({'choices':[{'message':{'content':text},'finish_reason':'stop'}],'usage':{'prompt_tokens':60,'completion_tokens':40}}).encode();return res
    monkeypatch.setattr(services.requests,'post',response)
    case=next(c for c in load_dataset(DATA)[0]['cases'] if c['id']=='accuracy-valid')
    row=run_case(case,DATA,tmp_path/'results',track='writing',engine='labs',variant='single-pass',repeat_id=1,limits=LIMITS,model=MODEL,judge_model=judge_model,live=True)
    assert row['completed'] and row['independent_quality'] is not None,row.get('judge_error')
    assert judge_calls==[judge_model,judge_model] and row['judge_uses_distinct_model'] is True
    assert row['independent_quality']['claim_audit']['coverage_complete'] is True
    assert row['grading_limits']['requests']==30 and row['grading_limits']['tokens']==250000
    root=tmp_path/'results'/row['attempt_path'];quality=read_quality(root)
    assert (quality['coverage']['independent_quality'] or {}).get('total')==60,quality['errors']
    bank=root/row['grading_evidence_bank'];original=bank.read_bytes()
    changed=json.loads(original);changed['workflow_context_sha256']='changed'
    bank.write_text(json.dumps(changed),encoding='utf8')
    assert read_quality(root)['coverage']['independent_quality'] is None
    bank.write_bytes(original)
    report=root/'engine-run/08_report.md';report.write_bytes(report.read_bytes()+b'\nChanged after assessment')
    assert read_quality(root)['coverage']['independent_quality'] is None

def test_import_io_failure_is_a_preserved_failed_attempt(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import run_case,load_dataset,DATA
    from benchmarks.research.report import collect_rows
    from core import crew_research,storage
    monkeypatch.setattr(storage,'get_api_key',lambda:pytest.fail('No provider credential for failed import'))
    def fail(*a,**k):raise PermissionError('Synthetic filesystem failure')
    monkeypatch.setattr(crew_research,'prepare_bundle',fail)
    row=run_case(load_dataset(DATA)[0]['cases'][0],DATA,tmp_path,track='ingestion',engine='labs',variant='labs',repeat_id=1,limits=LIMITS,model=MODEL)
    assert row['execution_status']=='failed' and row['software_fidelity'] is None and row['production_usage']['requests']==0
    assert collect_rows(tmp_path)==[row]


def test_pipeline_uses_only_declared_model_and_preserves_engine_error(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import run_case,load_dataset,DATA
    from core import services,storage,budget as B
    from core.crew import Crew
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json')
    monkeypatch.setattr(storage,'get_api_key',lambda:'synthetic-secret')
    monkeypatch.setattr(B,'BUDGET',B.Budget())
    # A different model in the global manager pool must never enter this run.
    other=next(m for m in B.FREE_MODELS if m!=MODEL)
    monkeypatch.setitem(B.ROLE_MODELS,'manager',[other])
    requested=[]
    def response(*args,**kwargs):
        requested.append(kwargs['json']['model'])
        r=services.requests.Response();r.status_code=400;r._content_consumed=True
        r._content=b'{"error":{"message":"Synthetic transport failure"}}'
        return r
    monkeypatch.setattr(services.requests,'post',response)
    def pipeline(crew,**kwargs):
        assert set(B.ROLE_MODELS)<=set(crew.role_models)
        assert all(pool==[MODEL] for pool in crew.role_models.values())
        crew.ask('manager','benchmark',[{'role':'user','content':'Fixture only'}],want_tokens=100,
                 include_run_memory=False,include_workspace_context=False)
        pytest.fail('The synthetic transport must fail')
    monkeypatch.setattr(Crew,'run',pipeline)
    case=next(c for c in load_dataset(DATA)[0]['cases'] if c['id']=='accuracy-valid')
    row=run_case(case,DATA,tmp_path/'results',track='pipeline',engine='labs',variant='labs',
                 repeat_id=1,limits=LIMITS,model=MODEL,live=True)
    assert requested and set(requested)=={MODEL}
    assert row['execution_status']=='failed' and not row['completed']
    assert 'Synthetic transport failure' in row['error']
    assert 'synthetic-secret' not in json.dumps(row)
    assert B.ROLE_MODELS['manager']==[other]


@pytest.mark.parametrize('track,completed,fidelity,expected',[
    ('writing',False,True,1),('pipeline',False,True,1),
    ('writing',True,True,0),('results-validation',False,True,0),
    ('results-validation',False,False,1),
])
def test_cli_exit_matches_current_attempt_not_report_creation(tmp_path,monkeypatch,capsys,track,completed,fidelity,expected):
    from benchmarks.research import benchmark as bench,report
    row={'completed':completed,'software_fidelity':{'passed':fidelity}}
    monkeypatch.setattr(bench,'run_case',lambda *a,**k:dict(row))
    # Historical failures remain in the report; exit describes this invocation.
    monkeypatch.setattr(report,'collect_rows',lambda *a:[{'completed':False},row])
    monkeypatch.setattr(report,'summarize',lambda *a,**k:{'history_retained':True})
    monkeypatch.setattr(report,'write_report',lambda *a:None)
    args=['run','--output',str(tmp_path),'--case','accuracy-valid','--track',track]
    if track in ('writing','pipeline'):args.append('--live')
    assert bench.main(args)==expected
    assert json.loads(capsys.readouterr().out)['history_retained']
