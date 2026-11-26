"""Keyless adapted entrypoint; installed image only, never the desktop process."""
from __future__ import annotations
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import sys
import time
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from adapter import digest,contained,run_upstream,verify_upstream,install_adapters


def verify_imports():
    """Import the real pinned agent graph without network, models or TeX."""
    class DeniedClient:
        def exchange(self,*a,**k):raise RuntimeError('Import check cannot call providers')
    with tempfile.TemporaryDirectory(prefix='orchestra-import-') as work:
        state=install_adapters(DeniedClient(),{'work_root':work,'models':{},'tables':{}},Path(__file__).parent/'upstream')
        importlib.import_module('methods.paper_writer')
        assert not state['completed']

def verify_runtime(path):
    from compile_tools import verify_runtime as verify_tools
    lock=json.loads(Path(path).read_text(encoding='utf8'))
    tools=verify_tools(path)
    if set(lock.get('packages',{}))!={'pydantic','numpy','PyMuPDF','tqdm'}:raise ValueError('Prepared package lock required')
    for name,version in lock['packages'].items():
        if importlib.metadata.version(name)!=version:raise ValueError('Worker dependency version changed')
    verify_upstream(Path(__file__).parent/'upstream')
    return tools

def run(path):
    from protocol import BrokerClient
    root=Path('/tmp/orchestra-work');output=Path('/outputs');inputs=Path('/inputs')
    if root.exists():raise ValueError('Fresh worker root required')
    job=json.loads(Path(path).read_text(encoding='utf8'))
    if job.get('schema')!=1 or job.get('engine')!='paper_orchestra_adapted':raise ValueError('Unsupported worker job')
    verify_runtime('/worker/runtime.lock')
    root.mkdir();total=0
    for name,expected in job['files'].items():
        source=contained(inputs,inputs/name);data=source.read_bytes();total+=len(data)
        if total>32*1024*1024 or digest(data)!=expected:raise ValueError('Worker input identity changed')
        target=contained(root,root/name);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
    bootstrap=sys.stdin.readline(512)
    boot=json.loads(bootstrap)
    if boot.get('type')!='bootstrap' or boot.get('job_id')!=job['job_id']:raise ValueError('Missing job bootstrap')
    client=BrokerClient(job['job_id'],boot['capability'],timeout=job['limits']['step_seconds'])
    job.update(work_root=str(root),deadline=time.monotonic()+job['limits']['seconds'],tables=json.loads((root/'tables.json').read_text(encoding='utf8')))
    status='failed';rc=1
    try:
        result=run_upstream(job,Path('/worker/upstream'),output,client)
        (output/'engine.json').write_text(json.dumps(result),encoding='utf8');status='completed';rc=0
    except Exception as exc:
        (output/'engine.json').write_text(json.dumps({'schema':1,'success':False,'error':type(exc).__name__+': '+str(exc)[:500],'completed_stages':[]}),encoding='utf8')
        # Preserve bounded failed-draft diagnostics without marking a manuscript
        # complete. Worker inputs contain only the authorized projection.
        for candidate in ('content_refinement_workdir/initial_draft.compile.log','content_refinement_workdir/final_refined_paper.compile.log'):
            path=contained(root,root/candidate)
            if path.is_file() and path.stat().st_size<=2*1024*1024:shutil.copyfile(path,output/'compile.log');break
        for candidate in ('content_refinement_workdir/initial_draft.tex','latex_writeup/first_draft.tex'):
            path=contained(root,root/candidate)
            if path.is_file() and path.stat().st_size<=2*1024*1024:shutil.copyfile(path,output/'main.tex');break
    artifacts=[];total=0
    for file in sorted(output.rglob('*')):
        if not file.is_file():continue
        contained(output,file);data=file.read_bytes();total+=len(data)
        if total>64*1024*1024:raise ValueError('Output limit exceeded')
        artifacts.append({'path':file.relative_to(output).as_posix(),'sha256':digest(data),'bytes':len(data)})
    (output/'manifest.json').write_text(json.dumps({'schema':1,'status':status,'returncode':rc,'artifacts':artifacts}),encoding='utf8')
    return rc

if __name__=='__main__':
    if len(sys.argv)==2 and sys.argv[1]=='--verify-imports':verify_imports();raise SystemExit(0)
    if len(sys.argv)==3 and sys.argv[1]=='--verify-runtime':verify_runtime(sys.argv[2]);raise SystemExit(0)
    if len(sys.argv)!=3 or sys.argv[1]!='orchestra':raise SystemExit('Unsupported worker entrypoint')
    raise SystemExit(run(sys.argv[2]))
