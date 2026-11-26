import json
from pathlib import Path
from core import crew_research as C,research_sharing as S,research_results as R
from core.research_project import sha,validate_project
from core.venue_profiles import resolve_profile
from research_fixtures import project_fixture

MODEL='nvidia/nemotron-3.5-super-vl:free'

def orchestra_request(base,**overrides):
    from core.orchestra_jobs import make_orchestra_request
    p=validate_project(project_fixture(Path(base)));run=Path(base)/'frozen'
    inventory,registry=C.prepare_bundle(p,Path(base),run)
    approval=R.approve_registry(registry,['latency-1'],reviewer='Test operator',approved_at='2026-11-21T00:00:00Z',inventory_sha256=inventory['sha256'])
    grants=S.empty_store()
    for h in [sha(p),*[sha(r) for r in registry['observations']],*[sha(t) for t in approval['trial_context']]]:
        grants=S.grant(grants,{'id':h,'kind':'test','sha256':h},'provider','openrouter',reviewer='Test operator',granted_at='2026-11-21T00:00:00Z',allow_run_derivations=True)
    request=make_orchestra_request(p,inventory,registry,approval,[],resolve_profile('cvpr-2027-review'),model=MODEL,reflection_model=MODEL,limits={'tokens':100000,'requests':80,'step_seconds':90,'seconds':900},grants=grants)
    return {**request,**overrides}

def engine_result(**overrides):
    shared={'materials':'a'*64,'sources':'b'*64,'venue':'c'*64,'models':{'writer':MODEL,'reflection':MODEL},'settings':{'temperature':'fixture-explicit'},'review':'d'*64,'resources':{'tokens':100000,'requests':80,'seconds':900,'step_seconds':90},'host':'e'*64,'representation':'pdf','extractor':'fixture-1','compilation':'fresh_verified'}
    return {'schema':1,'engine':'labs','execution_status':'complete','comparison_conditions':shared,'document':{'format':'latex','path':'main.tex','sha256':'f'*64},'production_usage':{'max_tokens':100000,'max_requests':80,'usage_complete':True,'actual_tokens':1000},'quality':{'manuscript':'needs_review'},**overrides}
