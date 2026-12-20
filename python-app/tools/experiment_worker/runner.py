"""Trusted offline experiment worker, never a general host tool runner."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import time

MAX_ARTIFACT=512*1024
INPUT=re.compile(r'(?:experiment\.py|data/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\.(?:csv|tsv|json|jsonl|txt))')
OUTPUT=re.compile(r'(?:[A-Za-z0-9_-]+\.(?:json|csv|tsv|txt|png)|figures/[A-Za-z0-9_-]+\.png)')


def emit(value):print(json.dumps(value,separators=(',',':')),flush=True)
def sha(value):return hashlib.sha256(value).hexdigest()


def execute(job):
    work=Path('/tmp/work');work.mkdir(mode=0o700)
    (work/'inputs').symlink_to('/inputs/data',target_is_directory=True)
    env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':'/tmp','TMPDIR':'/tmp','LANG':'C.UTF-8',
         'PYTHONHASHSEED':'0','MPLBACKEND':'Agg','MPLCONFIGDIR':'/tmp/mplcache',
         'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
    proc=subprocess.Popen([sys.executable,'-I','/inputs/experiment.py'],cwd=work,env=env,
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
    selector=selectors.DefaultSelector();selector.register(proc.stdout,selectors.EVENT_READ)
    deadline=time.monotonic()+job['timeout_seconds'];log=bytearray();status='failed';rc=1
    try:
        while True:
            if time.monotonic()>=deadline:status='timeout';rc=124;break
            for key,_ in selector.select(timeout=.05):
                chunk=os.read(key.fileobj.fileno(),4096)
                if not chunk:selector.unregister(key.fileobj)
                else:
                    if len(log)+len(chunk)>job['max_log_bytes']:raise ValueError('Experiment log limit exceeded')
                    log.extend(chunk)
            if proc.poll() is not None and not selector.get_map():
                rc=proc.returncode;status='completed' if rc==0 else 'failed';break
    finally:
        # Kill every remaining process in this experiment's group, even when its
        # leader exited, before accepting any artifacts.
        try:os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        proc.wait(timeout=3);selector.close();proc.stdout.close()
    outputs={'stdout.txt':bytes(log)}
    for path in work.rglob('*'):
        relative=path.relative_to(work).as_posix()
        if relative=='inputs':continue
        if path.is_symlink():raise ValueError('Linked experiment artifact')
        if path.is_dir():continue
        if not path.is_file() or path.stat().st_nlink!=1 or not OUTPUT.fullmatch(relative):
            raise ValueError('Only data/text/PNG results are exportable')
        if relative=='stdout.txt':raise ValueError('stdout.txt is reserved')
        if path.stat().st_size>MAX_ARTIFACT:raise ValueError('Artifact exceeds 512 KiB')
        outputs[relative]=path.read_bytes()
        if len(outputs)>32:raise ValueError('Too many result artifacts')
    if sum(map(len,outputs.values()))>job['max_output_bytes']:raise ValueError('Output byte limit exceeded')
    records=[]
    for path,data in outputs.items():
        emit({'type':'artifact','path':path,'data_b64':base64.b64encode(data).decode(),'sha256':sha(data)})
        records.append({'path':path,'sha256':sha(data),'bytes':len(data)})
    manifest={'schema':1,'status':status,'returncode':rc,'artifacts':records,
              'runtime_observation':{'uid':os.getuid(),'gid':os.getgid(),
                                     'network_interfaces':sorted(os.listdir('/sys/class/net')),
                                     'python':sys.version.split()[0]}}
    emit({'type':'manifest','manifest':manifest});return rc


def main():
    if sys.argv[1:]!=['experiment','/inputs/job.json']:raise ValueError('Unsupported worker invocation')
    job=json.loads(Path('/inputs/job.json').read_text())
    if set(job)!={'schema','files','timeout_seconds','max_artifact_bytes','max_output_bytes','max_log_bytes'} or job['schema']!=1:
        raise ValueError('Invalid experiment manifest')
    for name,maximum in [('timeout_seconds',3600),('max_artifact_bytes',MAX_ARTIFACT),
                         ('max_output_bytes',8*1024*1024),('max_log_bytes',MAX_ARTIFACT)]:
        if type(job[name]) is not int or not 1<=job[name]<=maximum:raise ValueError('Invalid job limit')
    if not isinstance(job['files'],dict) or not 1<=len(job['files'])<=9 or 'experiment.py' not in job['files']:
        raise ValueError('Invalid input file list')
    for relative,expected in job['files'].items():
        if not INPUT.fullmatch(relative):raise ValueError('Invalid selected input path')
        path=Path('/inputs')/relative
        if path.is_symlink() or not path.is_file() or path.stat().st_size>16*1024*1024:
            raise ValueError('Invalid input file')
        if sha(path.read_bytes())!=expected:raise ValueError('Input changed after approval')
    if os.getuid()==0:raise ValueError('Worker must not run as root')
    return execute(job)


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as exc:
        print('Experiment worker failed: '+str(exc),file=sys.stderr)
        raise SystemExit(1)
