import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_existing_results_pipeline import approved_crew


def test_legacy_checkpoint_has_no_inferred_imported_approval(tmp_path):
    from core.research_project import validate_project_resume
    assert validate_project_resume(tmp_path,{'schema':1,'options':{},'state':{}}) is None


@pytest.mark.parametrize('target', ['research/materials/measurements.jsonl','research/registry.json',
                                  'research/approval.json','research_approval.json','revoke','state'])
def test_changed_research_state_fails_resume_without_writes(tmp_path,target):
    from core import crew_state as CS,research_sharing as S
    crew=approved_crew(tmp_path); CS.checkpoint(crew,{},phase='layers')
    if target=='revoke':
        path=tmp_path/'research_sharing.json'; store=json.loads(path.read_text())
        path.write_text(json.dumps(S.revoke(store,store['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')))
    elif target=='state':
        path=crew.dir/'context/checkpoint.json'; record=json.loads(path.read_text(encoding='utf8'))
        record['state']['analysis']='changed unbound analysis'; path.write_text(json.dumps(record),encoding='utf8')
    else:
        path=(tmp_path if target=='research_approval.json' else crew.dir)/target
        path.write_text('{}',encoding='utf8')
    before={p.relative_to(tmp_path).as_posix():p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    with pytest.raises((ValueError,PermissionError)): CS.resume(crew.dir,'offline')
    assert before=={p.relative_to(tmp_path).as_posix():p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


def test_imported_resume_never_restores_execution_permission(tmp_path):
    from core import crew_state as CS,crew_graph as G
    crew=approved_crew(tmp_path); G.node_imported_analysis(crew,{})
    CS.checkpoint(crew,{},phase='layers')
    resumed=CS.resume(crew.dir,'offline',allow_run=True)
    assert not resumed.allow_run and not resumed.run_experiments and not resumed.results['ran']
    assert resumed.has_approved_results and resumed.results_registry==crew.results_registry
