import json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def stopped_attempt(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import run_case,load_dataset,DATA
    from core import storage,budget as B,services
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json');monkeypatch.setattr(storage,'get_api_key',lambda:'synthetic-key');monkeypatch.setattr(B,'BUDGET',B.Budget())
    monkeypatch.setattr(services.requests,'post',lambda *a,**k:pytest.fail('Stopped recovery sends no HTTP'))
    case=next(c for c in load_dataset(DATA)[0]['cases'] if c['id']=='accuracy-valid')
    row=run_case(case,DATA,tmp_path/'results',track='recovery',engine='labs',variant='labs',repeat_id=1,limits={'tokens':100000,'requests':80,'step_seconds':90,'seconds':900},model='nvidia/nemotron-3.5-super-vl:free',live=True,should_stop=lambda:True)
    assert row['execution_status']=='interrupted',row
    return tmp_path/'results'/row['attempt_path']

def test_real_checkpoint_resume_preserves_history_and_budget(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import resume_case
    from benchmarks.research.report import collect_rows
    root=stopped_attempt(tmp_path,monkeypatch);prior=json.loads((root/'row.json').read_text())
    row=resume_case(root,live=True,should_stop=lambda:True)
    assert row['execution_status']=='interrupted' and row['resumed_from_sha256']==prior['sha256']
    assert row['production_usage']['max_tokens']==100000 and row['production_usage']['requests']==0
    rows=collect_rows(tmp_path/'results');assert len(rows)==2 and rows[0]['sha256']==prior['sha256']

def test_generation_drift_rejected_before_credential_access(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import resume_case
    from benchmarks.labs import provenance
    from core import storage
    root=stopped_attempt(tmp_path,monkeypatch)
    monkeypatch.setattr(provenance,'generation_identity',lambda *a,**k:{'changed':'code identity'})
    monkeypatch.setattr(storage,'get_api_key',lambda:pytest.fail('No key access on drift'))
    with pytest.raises(ValueError,match='Generation'):resume_case(root,live=True)

def test_changed_workspace_rejected_before_credential_access(tmp_path,monkeypatch):
    from benchmarks.research.benchmark import resume_case
    from core import storage
    root=stopped_attempt(tmp_path,monkeypatch);(root/'workspace/idea.md').write_text('Changed supplied context')
    monkeypatch.setattr(storage,'get_api_key',lambda:pytest.fail('No key access on changed inputs'))
    with pytest.raises((ValueError,PermissionError)):resume_case(root,live=True)
