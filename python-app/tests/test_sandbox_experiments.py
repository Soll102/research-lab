"""Policy and protocol checks only: no hostile code, exploit, or network runs."""
import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def prepared(tmp_path):
    from core import sandbox_experiments as E
    source=tmp_path/'numbers.csv';source.write_text('value\n3\n4\n')
    req=E.prepare_experiment('print(3 + 4)',{'numbers.csv':source},tmp_path/'jobs',
                            image_digest='sha256:'+'1'*64)
    spec=json.loads((Path(req['job_root'])/'spec.json').read_text())
    return req,spec


def test_authoring_only_copies_selected_data(tmp_path):
    req,spec=prepared(tmp_path)
    assert req['status']=='awaiting_user_approval'
    root=Path(spec['input_stage'])
    assert {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}=={'experiment.py','job.json','data/numbers.csv'}
    assert not (Path(req['job_root'])/'job_result.json').exists()


def test_no_writable_host_mount_or_tools(tmp_path):
    from core import isolated_jobs as J
    from core import _reviewed_experiment_inputs as R
    _,spec=prepared(tmp_path)
    spec=J.validate_job_spec(spec)
    snapshot=R.capture(spec,J._files(Path(spec['input_stage'])))
    argv=J.docker_argv(spec,_manual_snapshot=snapshot)
    mounts=[a for a in argv if a.startswith('--mount=')]
    assert not mounts
    assert any(a.startswith('--tmpfs=/inputs:') for a in argv)
    for flag in ['--network=none','--read-only','--cap-drop=ALL','--user=65534:65534',
                 '--security-opt=no-new-privileges','--memory-swap=512m','--pids-limit=64','--log-driver=none']:
        assert flag in argv
    assert not any('docker.sock' in a or 'API_KEY' in a for a in mounts)


@pytest.mark.parametrize('approval',[None,True,'yes','0'*64])
def test_missing_or_nonexact_approval_never_starts(tmp_path,monkeypatch,approval):
    from core import isolated_jobs as J
    _,spec=prepared(tmp_path)
    monkeypatch.setattr(J,'runtime_diagnostic',lambda *a,**k:pytest.fail('No runtime call before approval'))
    with pytest.raises(PermissionError):J.run_isolated(spec,approval_sha256=approval)


@pytest.mark.parametrize('change',['source','data','limits','image'])
def test_changed_approved_job_requires_new_review(tmp_path,change):
    from core import isolated_jobs as J
    req,spec=prepared(tmp_path)
    if change=='source':(Path(spec['input_stage'])/'experiment.py').write_text('print(8)')
    if change=='data':(Path(spec['input_stage'])/'data/numbers.csv').write_text('value\n8\n')
    if change=='limits':spec['timeout_seconds']+=1
    if change=='image':spec['image_digest']='sha256:'+'2'*64
    with pytest.raises(PermissionError):J.run_isolated(spec,approval_sha256=req['approval_sha256'])


def test_unavailable_container_cannot_fall_back(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    req,spec=prepared(tmp_path)
    monkeypatch.setattr(J,'runtime_diagnostic',lambda *a,**k:{'available':False})
    monkeypatch.setattr(J.subprocess,'Popen',lambda *a,**k:pytest.fail('No fallback'))
    result=J.run_isolated(spec,approval_sha256=req['approval_sha256'])
    assert result['status']=='unavailable' and result['host_fallback'] is False


def test_generated_workflow_no_longer_uses_network_only_wsl(tmp_path,monkeypatch):
    from core import sandbox as S
    monkeypatch.setattr(S,'detect_backends',lambda *a:pytest.fail('No legacy tier discovery'))
    result=S.run('print(7)',tmp_path/'work',require_isolation=True)
    assert not result.ok and result.backend=='blocked' and 'approved' in result.note


def test_stale_outputs_cannot_be_approved(tmp_path):
    from core import sandbox_experiments as E
    _,spec=prepared(tmp_path);(Path(spec['output_stage'])/'old.txt').write_text('old')
    with pytest.raises(ValueError,match='fresh'):E.approval_fingerprint(spec)


def test_credential_file_not_staged(tmp_path):
    from core import sandbox_experiments as E
    with pytest.raises(ValueError,match='Data names'):
        E.prepare_experiment('print(7)',{'.env':tmp_path/'not-read'},tmp_path/'jobs',image_digest='sha256:'+'1'*64)


def test_wsl_local_daemon_command_is_fixed():
    from core import isolated_jobs as J
    command=J._docker_command('wsl-docker')
    assert command[:7]==['wsl','-d','Ubuntu','-u','root','--','/usr/bin/env']
    assert '--host=unix:///var/run/docker.sock' in command and '--config=/nonexistent' in command
    assert J._mount_path('D:\\Projects\\data','wsl-docker')=='/mnt/d/Projects/data'
    with pytest.raises(ValueError):J._mount_path('\\\\remote\\share','wsl-docker')


class Process:
    def __init__(self,stdout):
        self.stdout=io.BytesIO(stdout);self.stderr=io.BytesIO();self.stdin=io.BytesIO();self.returncode=0
    def poll(self):return self.returncode
    def wait(self,timeout=None):return self.returncode


def test_valid_protocol_artifacts_are_copied_by_host_not_mounted(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    req,spec=prepared(tmp_path);data=b'7\n';digest=J.hashlib.sha256(data).hexdigest()
    messages=[{'type':'artifact','path':'stdout.txt','data_b64':base64.b64encode(data).decode(),'sha256':digest},
              {'type':'manifest','manifest':{'schema':1,'status':'completed','returncode':0,
                  'artifacts':[{'path':'stdout.txt','bytes':len(data),'sha256':digest}]}}]
    monkeypatch.setattr(J,'runtime_diagnostic',lambda *a,**k:{'available':True})
    monkeypatch.setattr(J.subprocess,'Popen',lambda *a,**k:Process(('\n'.join(map(json.dumps,messages))+'\n').encode()))
    monkeypatch.setattr(J.subprocess,'run',lambda argv,**k:SimpleNamespace(returncode=1,stderr='No such container')
                        if 'inspect' in argv else SimpleNamespace(returncode=0,stderr=''))
    result=J.run_isolated(spec,approval_sha256=req['approval_sha256'])
    assert result['status']=='completed' and result['cleanup_verified']
    assert (Path(spec['output_stage'])/'stdout.txt').read_bytes()==data


@pytest.mark.parametrize('path',['../result.txt','result.py','private.env'])
def test_unapproved_output_type_refused(tmp_path,monkeypatch,path):
    from core import isolated_jobs as J
    req,spec=prepared(tmp_path);data=b'fixed fixture'
    message={'type':'artifact','path':path,'data_b64':base64.b64encode(data).decode(),'sha256':J.hashlib.sha256(data).hexdigest()}
    monkeypatch.setattr(J,'runtime_diagnostic',lambda *a,**k:{'available':True})
    monkeypatch.setattr(J.subprocess,'Popen',lambda *a,**k:Process((json.dumps(message)+'\n').encode()))
    monkeypatch.setattr(J.subprocess,'run',lambda argv,**k:SimpleNamespace(returncode=1,stderr='No such container')
                        if 'inspect' in argv else SimpleNamespace(returncode=0,stderr=''))
    result=J.run_isolated(spec,approval_sha256=req['approval_sha256'])
    assert result['status']=='failed' and not result['artifacts']


def test_image_worker_contract_required(monkeypatch):
    from core import isolated_jobs as J
    monkeypatch.setattr(J.shutil,'which',lambda *a:'docker')
    monkeypatch.setattr(J.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stdout=json.dumps({'Id':'sha256:'+'1'*64,'Os':'linux','Config':{}})))
    result=J.runtime_diagnostic('sha256:'+'1'*64,kind='experiment')
    assert not result['available'] and result['status']=='not_prepared'


def test_cli_refuses_noninteractive_run(tmp_path,monkeypatch):
    from core import sandbox_experiments as E
    req,_=prepared(tmp_path)
    monkeypatch.setattr(E.sys,'stdin',SimpleNamespace(isatty=lambda:False))
    monkeypatch.setattr(E,'run_prepared',lambda *a,**k:pytest.fail('No unattended CLI execution'))
    with pytest.raises(PermissionError,match='interactive'):
        E.main(['run','--job-root',req['job_root']])


def test_cli_user_decline_never_dispatches(tmp_path,monkeypatch):
    from core import sandbox_experiments as E
    req,_=prepared(tmp_path)
    monkeypatch.setattr(E.sys,'stdin',SimpleNamespace(isatty=lambda:True))
    monkeypatch.setattr('builtins.input',lambda *a:'no')
    monkeypatch.setattr(E,'run_prepared',lambda *a,**k:pytest.fail('Declined job cannot start'))
    with pytest.raises(PermissionError,match='cancelled'):
        E.main(['run','--job-root',req['job_root']])


def test_cli_exact_user_approval_dispatches_reviewed_job(tmp_path,monkeypatch):
    from core import sandbox_experiments as E
    req,_=prepared(tmp_path);seen=[]
    monkeypatch.setattr(E.sys,'stdin',SimpleNamespace(isatty=lambda:True))
    monkeypatch.setattr('builtins.input',lambda *a:req['approval_sha256'])
    def dispatch(root,*,approval_sha256):
        seen.append((str(root),approval_sha256));return {'status':'completed'}
    monkeypatch.setattr(E,'run_prepared',dispatch)
    assert E.main(['run','--job-root',req['job_root']])==0
    assert seen==[(req['job_root'],req['approval_sha256'])]
