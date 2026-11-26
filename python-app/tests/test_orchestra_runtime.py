from pathlib import Path
from types import SimpleNamespace
import sys,shutil,json
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_runtime_absent_never_falls_back(monkeypatch):
    from core.orchestra_jobs import orchestra_runtime_diagnostic,adaptation_identity
    from core.research_engines import PIN
    monkeypatch.setattr(shutil,'which',lambda _:None)
    assert orchestra_runtime_diagnostic({'upstream_pin':PIN,'adaptation_sha256':adaptation_identity(),'image_digest':'sha256:'+'0'*64})['status']=='unavailable'

def test_orchestra_job_mount_and_output_allowlist(tmp_path):
    from core.isolated_jobs import docker_argv,validate_job_spec
    root=tmp_path/'job';(root/'inputs').mkdir(parents=True);(root/'outputs').mkdir()
    s={'schema':1,'kind':'orchestra','job_id':'job-a','job_root':str(root),'input_stage':str(root/'inputs'),'output_stage':str(root/'outputs'),'image_digest':'sha256:'+'0'*64,'timeout_seconds':900}
    argv=docker_argv(s)
    assert '--network=none' in argv and '--read-only' in argv
    (root/'inputs/.env').write_text('secret')
    with pytest.raises(ValueError):validate_job_spec(s)

def test_unprepared_build_never_invokes_docker(tmp_path):
    from tools.orchestra_worker.build_runtime import build
    lock=tmp_path/'lock.json';lock.write_text('{"schema":1,"status":"not_prepared"}')
    calls=[]
    with pytest.raises(ValueError):build(lock,tmp_path/'runtime.json',run=lambda *a,**k:calls.append(a))
    assert calls==[]

def test_unavailable_engine_persists_inspectable_result_without_native(tmp_path,monkeypatch):
    from core import orchestra_jobs as O
    from orchestra_fixtures import orchestra_request
    from core.run_budget import RunBudget
    r=orchestra_request(tmp_path,execution_consent=True)
    crew=SimpleNamespace(dir=tmp_path/'attempt',workspace_base=tmp_path,production_budget=RunBudget(),role_models={})
    monkeypatch.setattr(O,'orchestra_runtime_diagnostic',lambda _: {'available':False,'status':'unavailable'})
    result=O.run_orchestra(r,crew=crew,should_stop=lambda:False,runner=lambda *a,**k:pytest.fail('No worker on missing runtime'))
    assert result['engine']=='paper_orchestra_adapted' and result['execution_status']=='unavailable'
    assert (crew.dir/'engine_result.json').is_file() and not (crew.dir/'inputs').exists()
