import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def spec(root):
    (root/'inputs').mkdir(parents=True);(root/'outputs').mkdir()
    return {'schema':1,'image_digest':'sha256:'+'0'*64,'kind':'compile','job_id':'job-1',
            'job_root':str(root.absolute()),'input_stage':str((root/'inputs').absolute()),
            'output_stage':str((root/'outputs').absolute()),'timeout_seconds':180}


def test_worker_has_no_network_or_host_credentials(tmp_path):
    from core.isolated_jobs import docker_argv
    argv=docker_argv(spec(tmp_path/'job'))
    for flag in ('--network=none','--read-only','--pull=never','--cap-drop=ALL','--user=65534:65534'):
        assert flag in argv
    assert not any('docker.sock' in a or 'API_KEY' in a for a in argv)
    assert not any(a in argv for a in ('--privileged','--env-file','--net=host','--pid=host'))


@pytest.mark.parametrize('field,value',[('image_digest','latest'),('kind','shell'),('api_key','secret'),
    ('timeout_seconds',True),('input_stage','C:/private'),('output_stage','../escape'),('cpus',9)])
def test_unsafe_job_spec_is_rejected_before_dispatch(tmp_path,field,value):
    from core.isolated_jobs import validate_job_spec
    job=spec(tmp_path/'job');job[field]=value
    with pytest.raises((ValueError,PermissionError)):validate_job_spec(job)


def test_missing_runtime_never_pulls_or_runs_host_tex(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    monkeypatch.setattr(J.shutil,'which',lambda _:None)
    monkeypatch.setattr(J.subprocess,'Popen',lambda *a,**kw:pytest.fail('No process on unavailable runtime'))
    result=J.run_isolated(spec(tmp_path/'job'))
    assert result['status']=='unavailable' and not result['artifacts']


def test_stale_output_is_rejected(tmp_path):
    from core.isolated_jobs import docker_argv
    job=spec(tmp_path/'job');(Path(job['output_stage'])/'main.pdf').write_bytes(b'stale')
    with pytest.raises(ValueError,match='fresh'):docker_argv(job)


class Process:
    def __init__(self,stdout=b'',stderr=b'',running=False):
        self.stdout=io.BytesIO(stdout);self.stderr=io.BytesIO(stderr);self.stdin=io.BytesIO()
        self.returncode=None if running else 0;self.terminated=False;self.killed=False
    def poll(self):return self.returncode
    def terminate(self):self.terminated=True;self.returncode=-15
    def kill(self):self.killed=True;self.returncode=-9
    def wait(self,timeout=None):return self.returncode


def install_fake(monkeypatch,process):
    from core import isolated_jobs as J
    monkeypatch.setattr(J,'runtime_diagnostic',lambda image:{'available':True,'image_digest':image})
    monkeypatch.setattr(J.subprocess,'Popen',lambda *a,**kw:process)
    calls=[]
    def run(args,**kwargs):
        calls.append(args);return SimpleNamespace(returncode=0,stdout='',stderr='')
    monkeypatch.setattr(J.subprocess,'run',run)
    return calls


@pytest.mark.parametrize("stage", ["before", "during", "after"])
def test_cancel_before_launch_never_dispatches_compiler(tmp_path, monkeypatch, stage):
    from core import isolated_jobs as J
    calls = []

    def check(image):
        calls.append("diagnostic")
        return {"available": stage != "during", "image_digest": image}

    monkeypatch.setattr(J, "runtime_diagnostic", check)
    monkeypatch.setattr(J.subprocess, "Popen", lambda *a, **kw: pytest.fail("Dispatched after cancellation"))
    stops = iter([stage == "before", stage == "during", True])
    result = J.run_isolated(spec(tmp_path / "job"), should_stop=lambda: next(stops, True))
    assert result["kind"] == "compile" and result["status"] == "cancelled"
    assert result["dispatched"] is False and not result["artifacts"]
    assert calls == ([] if stage == "before" else ["diagnostic"])


@pytest.mark.parametrize("outcome", ["ready", "cancelled", "unavailable"])
def test_cold_wsl_compiler_uses_one_interruptible_inspection(tmp_path, monkeypatch, outcome):
    from core import isolated_jobs as J
    from unittest.mock import MagicMock

    job = dict(spec(tmp_path / "job"), runtime_backend="wsl-docker")
    process = MagicMock()
    process.returncode = 0
    process.poll.return_value = 0 if outcome == "ready" else None
    data = json.dumps({"Id": job["image_digest"], "Os": "linux"})
    process.communicate.side_effect = [J.subprocess.TimeoutExpired("wsl", 0.25), (data, None)]
    launcher = MagicMock()
    launcher.return_value.__enter__.return_value = process
    monkeypatch.setattr(J.subprocess, "Popen", launcher)
    monkeypatch.setattr(J.shutil, "which", lambda _: "wsl")
    clock = iter([0, 0.1, 12 if outcome == "ready" else 31])
    monkeypatch.setattr(J, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    check = J.runtime_diagnostic(job["image_digest"], runtime_backend="wsl-docker", kind="compile",
                                 should_stop=lambda: outcome == "cancelled" and process.communicate.called)
    assert check["status"] == outcome
    assert launcher.call_count == 1 and "inspect" in launcher.call_args.args[0]
    assert process.kill.called == (outcome != "ready")
    if outcome == "unavailable":
        assert "30 seconds" in check["error"]


def test_cancel_terminates_owned_container_and_cli(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    process=Process(running=True);calls=install_fake(monkeypatch,process)
    launched = []
    def launch(*args, **kwargs):
        launched.append(True)
        return process
    monkeypatch.setattr(J.subprocess, "Popen", launch)
    result=J.run_isolated(spec(tmp_path/'job'),should_stop=lambda:bool(launched))
    assert result['status']=='cancelled' and process.terminated
    assert any(args[:3]==['docker','rm','--force'] for args in calls)


def test_only_verified_manifest_artifacts_are_collected(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    from core.research_project import sha
    job=spec(tmp_path/'job');out=Path(job['output_stage'])
    def launch(*args,**kwargs):
        (out/'main.pdf').write_bytes(b'%PDF-fixture')
        (out/'manifest.json').write_text(json.dumps({'schema':1,'status':'completed','returncode':0,
            'artifacts':[{'path':'main.pdf','bytes':12,'sha256':sha(b'%PDF-fixture')}]}))
        return Process()
    install_fake(monkeypatch,Process());monkeypatch.setattr(J.subprocess,'Popen',launch)
    result=J.run_isolated(job)
    assert result['status']=='completed' and result['artifacts'][0]['path']=='main.pdf'
    assert result['artifacts'][0]['sha256']==sha(b'%PDF-fixture')


def test_protocol_and_log_limits_fail_closed(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    process=Process(stdout=b'x'*(2*1024*1024+1));install_fake(monkeypatch,process)
    result=J.run_isolated(spec(tmp_path/'job'))
    assert result['status']=='failed' and not result['artifacts']
    assert len(result.get('log',''))<=2*1024*1024


def test_timeout_cleans_up_without_host_fallback(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    process=Process(running=True);install_fake(monkeypatch,process)
    clock=iter([0,999])
    monkeypatch.setattr(J,'time',SimpleNamespace(monotonic=lambda:next(clock,999)))
    result=J.run_isolated(spec(tmp_path/'job'))
    assert result['status']=='timeout' and process.terminated and not result['host_fallback']


def test_credentials_are_not_an_allowlisted_input(tmp_path):
    from core import isolated_jobs as J
    job=spec(tmp_path/'job');(Path(job['input_stage'])/'.env').write_text('PRIVATE_CANARY')
    with pytest.raises(ValueError,match='allowlisted'):J.validate_job_spec(job)


@pytest.mark.parametrize('path,digest',[('../escape','a'*64),('main.pdf','0'*64),('private.txt','a'*64)])
def test_changed_or_unsafe_output_manifest_cannot_succeed(tmp_path,monkeypatch,path,digest):
    from core import isolated_jobs as J
    job=spec(tmp_path/'job');out=Path(job['output_stage'])
    def launch(*a,**kw):
        (out/'main.pdf').write_bytes(b'%PDF-fixture')
        (out/'manifest.json').write_text(json.dumps({'schema':1,'status':'completed','returncode':0,
             'artifacts':[{'path':path,'sha256':digest,'bytes':12}]}))
        return Process()
    install_fake(monkeypatch,Process());monkeypatch.setattr(J.subprocess,'Popen',launch)
    result=J.run_isolated(job)
    assert result['status']=='failed' and not result['artifacts']
