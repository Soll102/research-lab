import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research_fixtures import observation, project_fixture
from core.research_project import sha
from core import research_sharing as S

NOW = '2026-11-21T00:00:00Z'


def add(store, value, kind='derived', sid='example', **kwargs):
    return S.grant(store,S.artifact(kind,sid,value),'provider','openrouter',reviewer='Researcher',granted_at=NOW,**kwargs)


def test_approval_includes_adverse_context_without_unselected_numbers():
    from core.research_results import validate_registry, approve_registry
    r=validate_registry([observation(),observation(id='failed',value=None,trial_status='failed',reason='timeout'),
                         observation(id='excluded',value='999',trial_status='excluded',reason='corrupt timer')])
    a=approve_registry(r,['latency-1'],reviewer='Researcher',approved_at=NOW,inventory_sha256='f'*64)
    assert a['trial_context'][0]['failed_ids'] == ['failed']
    assert a['trial_context'][0]['excluded_ids'] == ['excluded']
    assert '999' not in json.dumps(a) and 'timeout' in json.dumps(a)
    bad=validate_registry([observation(value='NaN')])
    with pytest.raises(ValueError): approve_registry(bad,['latency-1'],reviewer='Researcher',approved_at=NOW,inventory_sha256='f'*64)


def test_recipient_scope_hash_and_revocation_are_independent():
    value={'public':'summary'}; store=add(S.empty_store(),value)
    S.require_grant(store,sha(value),'provider','openrouter')
    for h,scope,recipient in [(sha({}),'provider','openrouter'),(sha(value),'human_review','openrouter'),
                               (sha(value),'provider','someone-else')]:
        with pytest.raises(PermissionError): S.require_grant(store,h,scope,recipient)
    revoked=S.revoke(store,store['grants'][0]['id'],revoked_at=NOW)
    with pytest.raises(PermissionError): S.require_grant(revoked,sha(value),'provider','openrouter')
    assert store['revocations'] == []


def test_generated_context_requires_explicit_active_authorized_ancestry():
    raw={'raw':'shared'}; generated={'summary':'new'}
    for allow in (False,True):
        store=add(S.empty_store(),raw,allow_run_derivations=allow)
        gid=store['grants'][0]['id']
        result=S.register_generated(store,S.artifact('generated','g1',generated),[sha(raw)],run_grant_id=gid)
        if allow:
            S.require_grant(result,sha(generated),'provider','openrouter')
            revoked=S.revoke(result,gid,revoked_at=NOW)
            with pytest.raises(PermissionError): S.require_grant(revoked,sha(generated),'provider','openrouter')
        else: assert result == store
        assert S.register_generated(store,S.artifact('generated','g2',generated),[sha(raw),sha('private')],run_grant_id=gid) == store


def test_projection_allows_explicit_derivative_only_and_never_private_raw(tmp_path):
    from core.research_project import validate_project,freeze_materials
    from core.research_results import validate_registry,approve_registry
    p=validate_project(project_fixture(tmp_path)); inv=freeze_materials(p,tmp_path,tmp_path/'runs/r1')
    r=validate_registry([observation()]); a=approve_registry(r,['latency-1'],reviewer='Researcher',approved_at=NOW,inventory_sha256=inv['sha256'])
    inv['contents']={m['sha256']:'PRIVATE_CANARY' for m in inv['materials']}
    store=add(S.empty_store(),p,'project')
    with pytest.raises(PermissionError): S.provider_projection(p,inv,r,a,store,recipient='openrouter')
    for row in r['observations']+a['trial_context']: store=add(store,row)
    view=S.provider_projection(p,inv,r,a,store,recipient='openrouter')
    assert view['has_approved_results'] and view['observations'][0]['value']=='0.125'
    assert 'PRIVATE_CANARY' not in json.dumps(view) and not view['materials']
    stale=copy.deepcopy(a); stale['selected_ids']=[]
    with pytest.raises(ValueError): S.provider_projection(p,inv,r,stale,store,recipient='openrouter')

def test_typed_embedded_csv_stays_local_despite_old_raw_grant(tmp_path):
    from core.research_project import validate_project,freeze_materials
    from core.research_results import validate_registry,approve_registry
    from core.fixed_regression_handoff import KIND
    p=validate_project(project_fixture(tmp_path))
    inv=freeze_materials(p,tmp_path,tmp_path/'runs/r1')
    r=validate_registry([observation()])
    a=approve_registry(r,['latency-1'],reviewer='Researcher',approved_at=NOW,inventory_sha256=inv['sha256'])
    material=inv['materials'][0]
    content=json.dumps({'kind':KIND,'snapshots':{'dataset':'INERT_QA_CSV_MARKER'}})
    inv['contents']={material['sha256']:content}
    store=add(S.empty_store(),p,'project')
    for row in r['observations']+a['trial_context']:
        store=add(store,row)
    projection=S.provider_projection(p,inv,r,a,store,recipient='openrouter')
    assert projection['observations'] and not projection['materials']
    assert 'INERT_QA_CSV_MARKER' not in json.dumps(projection)
    raw={'kind':'raw','id':material['id'],'sha256':material['sha256']}
    grant=S.grant(store,raw,'provider','openrouter',reviewer='Researcher',granted_at=NOW)
    with pytest.raises(PermissionError,match='full source CSV'):
        S.provider_projection(p,inv,r,a,grant,recipient='openrouter')
    revoked=S.revoke(grant,grant['grants'][-1]['id'],revoked_at=NOW)
    assert S.provider_projection(p,inv,r,a,revoked,recipient='openrouter')==projection
