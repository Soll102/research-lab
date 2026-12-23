"""Defensive snapshot policy tests with benign fixtures, no real Docker/model/net."""
import base64
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import sys

import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import _reviewed_experiment_inputs as R, isolated_jobs as J, sandbox_experiments as E


def fixture(tmp_path):
    f=tmp_path/'original.csv'
    f.write_bytes(b'value\n3\n4\n')
    req=E.prepare_experiment("print(3 + 4)\n",{'nested/table.csv':f},tmp_path/'jobs',
                             image_digest='sha256:'+'3'*64,runtime_backend='docker')
    return req,Path(req['job_root'])


def small_protocol():
    blob=b'7\n';digest=hashlib.sha256(blob).hexdigest()
    return (json.dumps({'type':'artifact','path':'stdout.txt','data_b64':base64.b64encode(blob).decode(),
                       'sha256':digest})+'\n'+json.dumps({'type':'manifest','manifest':{
        'schema':1,'status':'completed','returncode':0,
        'artifacts':[{'path':'stdout.txt','bytes':len(blob),'sha256':digest}]}})+'\n').encode()


class Sink(io.BytesIO):
    def __init__(self):
        super().__init__();self.written=None
    def close(self):
        if not self.closed:self.written=self.getvalue()
        super().close()


def test_snapshot_review_ignores_unverified_display_fields(tmp_path):
    req,root=fixture(tmp_path)
    metadata=root/'approval_request.json'
    payload=json.loads(metadata.read_text())
    payload["image_digest"]="not the approved display"
    payload["input_files"]=[]
    payload["limits"]={}
    metadata.write_text(json.dumps(payload),encoding="utf8")
    review,source,spec=E.review_snapshot(root)
    assert source=="print(3 + 4)\n"
    assert review["input_files"]==req["input_files"]
    assert review["image_digest"]==spec["image_digest"]==req["image_digest"]
    assert review["limits"]==req["limits"]
    assert review["input_tmpfs_mb"]+review["work_tmpfs_mb"]==64


def test_pre_upgrade_manual_receipt_needs_new_review(tmp_path):
    _,root=fixture(tmp_path)
    spec=J.validate_job_spec(json.loads((root/'spec.json').read_text()))
    old=E.approval_fingerprint(spec,_fixed_batch=True)
    assert old!=E.approval_fingerprint(spec)
    with pytest.raises(PermissionError):J.run_isolated(spec,approval_sha256=old)


def test_manual_stream_and_no_host_mount(tmp_path,monkeypatch):
    req,root=fixture(tmp_path);capture={};sink=Sink()
    after_launch=threading.Event()
    def docker(argv,**kw):
        capture["argv"]=argv
        p=SimpleNamespace(stdout=io.BytesIO(small_protocol()),stderr=io.BytesIO(),stdin=sink,
                          returncode=0,poll=lambda:0,wait=lambda timeout=None:0)
        after_launch.set()
        return p
    monkeypatch.setattr(J,'runtime_diagnostic',lambda *a,**k:{'available':True})
    monkeypatch.setattr(J.subprocess,'Popen',docker)
    monkeypatch.setattr(J.subprocess,'run',lambda argv,**k:SimpleNamespace(returncode=1,stderr='No such container')
                        if 'inspect' in argv else SimpleNamespace(returncode=0,stderr=''))
    result=E.run_prepared(root,approval_sha256=req["approval_sha256"])
    assert result["status"]=="completed" and after_launch.is_set()
    argv=capture["argv"]
    assert '--network=none' in argv and '--pull=never' in argv and '--read-only' in argv
    assert '--user=65534:65534' in argv and '--memory-swap=512m' in argv
    assert not any(x.startswith('--mount=') for x in argv)
    assert any(x.startswith('--tmpfs=/inputs:') for x in argv)
    header,sep,body=sink.written.partition(b'\n')
    assert sep and hashlib.sha256(header+sep).hexdigest()==argv[-1]
    cursor=0;seen={}
    for name,n,digest in json.loads(header):
        blob=body[cursor:cursor+n];cursor+=n
        assert hashlib.sha256(blob).hexdigest()==digest
        seen[name]=blob
    assert cursor==len(body) and seen["experiment.py"]==b"print(3 + 4)\n"
    assert seen["data/nested/table.csv"]==b"value\n3\n4\n"
    assert json.loads(seen["job.json"])["timeout_seconds"]==120


@pytest.mark.parametrize('timing',['before-diagnostic','during-diagnostic','after-process-options'])
def test_manual_cancel_is_checked_before_dispatch(tmp_path,monkeypatch,timing):
    req,root=fixture(tmp_path)
    stop=threading.Event();diag=[]
    if timing=='before-diagnostic':stop.set()
    def diagnostic(*a,**kw):
        diag.append(True)
        if timing=='during-diagnostic':stop.set()
        return {'available':True}
    def get_options():
        if timing=='after-process-options':stop.set()
        return {}
    monkeypatch.setattr(J,'runtime_diagnostic',diagnostic)
    monkeypatch.setattr(J,'_options',get_options)
    monkeypatch.setattr(J.subprocess,'Popen',lambda *a,**k:pytest.fail('Cancelled review must not launch'))
    monkeypatch.setattr(J.subprocess,'run',lambda *a,**k:pytest.fail('No cleanup when dispatch never occurred'))
    result=E.run_prepared(root,approval_sha256=req['approval_sha256'],should_stop=stop.is_set)
    assert result['status']=='cancelled' and result['dispatched'] is False
    assert bool(diag) == (timing!='before-diagnostic')


def test_manifest_requires_exact_snapshot_and_limits(tmp_path,monkeypatch):
    req,root=fixture(tmp_path)
    m=root/'inputs'/'job.json'
    record=json.loads(m.read_text());record['timeout_seconds']+=1
    m.write_text(json.dumps(record),encoding='utf8')
    monkeypatch.setattr(J,'runtime_diagnostic',lambda *a,**k:pytest.fail('Unapproved input must not reach diagnostic'))
    with pytest.raises(PermissionError,match='approved limits'):
        E.run_prepared(root,approval_sha256=req['approval_sha256'])


def test_review_argv_without_validated_input_refuses(tmp_path):
    _,root=fixture(tmp_path)
    spec=json.loads((root/'spec.json').read_text())
    with pytest.raises(PermissionError,match='snapshot'):
        J.docker_argv(spec)


def test_compile_keeps_legacy_input_output_mount_layout(tmp_path):
    for name in ('inputs','outputs'):(tmp_path/name).mkdir()
    root=tmp_path
    spec={'schema':1,'kind':'compile','job_id':'compile-review-fixture','image_digest':'sha256:'+'4'*64,
          'timeout_seconds':10,'job_root':str(root),'input_stage':str(root/'inputs'),
          'output_stage':str(root/'outputs')}
    argv=J.docker_argv(spec)
    mounts=[a for a in argv if a.startswith('--mount=')]
    assert len(mounts)==2 and mounts[0].endswith(',dst=/inputs,readonly')
    assert mounts[1].endswith(',dst=/outputs')
    assert argv[-4:]==['-I','/worker/runner.py','compile','/inputs/job.json']

class InterruptingClient:
    def __init__(self, commands):
        self.stopped=False
        self.commands=commands
    def poll(self):
        return 143 if self.stopped else None
    def terminate(self):
        self.commands.append("terminate")
    def wait(self, timeout):
        self.commands.append("wait")
        self.stopped=True
        return 143


def test_interrupted_client_stops_before_exact_cleanup_and_late_presence_probe(monkeypatch):
    history=[]
    client=InterruptingClient(history)
    calls=iter([(1,"No such container"),(0,""),(0,""),(1,"No such container")])
    owned="labs-experiment-fixed-test-owned"
    def call(argv, **kw):
        assert argv[-1]==owned
        history.append("inspect" if "inspect" in argv else "rm")
        assert client.stopped
        rc,stderr=next(calls)
        return SimpleNamespace(returncode=rc,stderr=stderr)
    monkeypatch.setattr(J.subprocess,"run",call)
    monkeypatch.setattr(J.time,"sleep",lambda _:None)
    assert J._finish_experiment_container(client,{"runtime_backend":"docker","grace_seconds":3},owned)
    assert history==["terminate","wait","rm","inspect","rm","inspect"]


def test_interrupted_never_seen_is_not_claimed_as_verified(monkeypatch):
    history=[]
    client=InterruptingClient(history)
    owned="labs-experiment-fixed-test-owned"
    def call(argv, **kw):
        assert argv[-1]==owned and client.stopped
        history.append("inspect" if "inspect" in argv else "rm")
        return SimpleNamespace(returncode=1,stderr="No such container")
    monkeypatch.setattr(J.subprocess,"run",call)
    monkeypatch.setattr(J.time,"sleep",lambda _:None)
    assert not J._finish_experiment_container(client,{"runtime_backend":"docker","grace_seconds":3},owned)
    assert history[:4]==["terminate","wait","rm","inspect"] and len(history)==10


def test_daemon_error_is_not_container_absence(monkeypatch):
    complete=SimpleNamespace(poll=lambda:0)
    def call(argv, **kw):
        return SimpleNamespace(returncode=1,stderr="Cannot connect to the Docker daemon")
    monkeypatch.setattr(J.subprocess,"run",call)
    monkeypatch.setattr(J.time,"sleep",lambda _:None)
    assert not J._finish_experiment_container(complete,{"runtime_backend":"docker","grace_seconds":3},
                                              "labs-experiment-fixed-test-owned")
