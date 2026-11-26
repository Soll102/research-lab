"""Trusted keyless compile entrypoint. Invoked inside the prepared Linux image."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path,PurePosixPath
import re
import selectors
import shutil
import signal
import subprocess
import sys
import time

MAX_LOG=2*1024*1024
MAX_OUTPUT=64*1024*1024


def digest(data):return hashlib.sha256(data).hexdigest()


def safe(root,relative):
    if (not isinstance(relative,str) or not relative or ':' in relative or '\\' in relative
            or relative.startswith('/') or any(p in ('','.','..') for p in relative.split('/'))):
        raise ValueError('Unsafe worker artifact path')
    path=root
    for part in PurePosixPath(relative).parts:
        path/=part
        if path.is_symlink():raise ValueError('Linked worker input/output')
    return path


def verify_runtime(path):
    lock=json.loads(Path(path).read_text(encoding='utf8'))
    tools=lock.get('tools',{})
    if set(tools)!={'python3','pdflatex','bibtex'}:raise ValueError('Exact tool lock is required')
    for name,expected in tools.items():
        if not isinstance(expected,str) or not expected.strip():raise ValueError('Runtime lock is not prepared')
        result=subprocess.run([name,'--version'],capture_output=True,text=True,timeout=10,
                              env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'LANG':'C.UTF-8'})
        if result.returncode or not result.stdout.splitlines() or result.stdout.splitlines()[0].strip()!=expected:
            raise ValueError('Runtime tool identity mismatch: '+name)
    return tools


def run_command(argv,work,deadline,log):
    env={'PATH':os.environ.get('PATH','/usr/local/bin:/usr/bin:/bin'),'LANG':'C.UTF-8','HOME':'/tmp',
         'TMPDIR':'/tmp','TEXMFOUTPUT':str(work),'openin_any':'p','openout_any':'p','shell_escape':'f'}
    process=subprocess.Popen(argv,cwd=work,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                             start_new_session=True)
    selector=selectors.DefaultSelector();selector.register(process.stdout,selectors.EVENT_READ)
    try:
        while True:
            if time.monotonic()>=deadline:raise TimeoutError('Compile deadline reached')
            for key,_ in selector.select(timeout=.1):
                chunk=os.read(key.fileobj.fileno(),4096)
                if not chunk:selector.unregister(key.fileobj)
                else:
                    if len(log)+len(chunk)>MAX_LOG:raise ValueError('Compiler log limit exceeded')
                    log.extend(chunk)
            if process.poll() is not None and not selector.get_map():return process.returncode
    finally:
        if process.poll() is None:
            os.killpg(process.pid,signal.SIGKILL)
            process.wait(timeout=3)
        selector.close();process.stdout.close()


def compile_job(job_path):
    source=Path('/inputs');output=Path('/outputs');work=Path('/tmp/compile-work')
    if work.exists():raise ValueError('Compile working directory must be fresh')
    job=json.loads(Path(job_path).read_text(encoding='utf8'))
    if not isinstance(job,dict) or set(job)!={'schema','files','timeout_seconds'} or job.get('schema')!=1:
        raise ValueError('Invalid compile input manifest')
    if not isinstance(job['files'],dict) or not 1<=len(job['files'])<=128:raise ValueError('Invalid compile source set')
    if type(job['timeout_seconds']) is not int or not 1<=job['timeout_seconds']<=3600:raise ValueError('Invalid compile deadline')
    prepared=[];total=0
    allowed=re.compile(r'(?:main\.tex|references\.bib|[A-Za-z0-9_-]+\.(?:sty|bst)|figures/[a-f0-9]{12}\.(?:png|jpe?g|pdf))')
    for relative,expected in job['files'].items():
        if not allowed.fullmatch(relative):raise ValueError('Unlisted source type')
        path=safe(source/'project',relative)
        if not path.is_file() or path.stat().st_size>32*1024*1024:raise ValueError('Invalid compile input')
        data=path.read_bytes();total+=len(data)
        if digest(data)!=expected:raise ValueError('Compile input hash changed')
        prepared.append((relative,data))
    if total>32*1024*1024 or 'main.tex' not in job['files']:raise ValueError('Compile source limit exceeded')
    work.mkdir()
    for relative,data in prepared:
        target=safe(work,relative);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
    tools=verify_runtime('/worker/runtime.lock')
    deadline=time.monotonic()+job['timeout_seconds'];log=bytearray();rc=1;status='failed'
    try:
        args=['pdflatex','-no-shell-escape','-halt-on-error','-interaction=nonstopmode','-file-line-error','main.tex']
        rc=run_command(args,work,deadline,log)
        if rc==0:
            aux=work/'main.aux'
            if aux.exists() and '\\bibdata{' in aux.read_text(encoding='utf8',errors='replace'):
                rc=run_command(['bibtex','main'],work,deadline,log)
            if rc==0:
                for _ in range(2):
                    rc=run_command(args,work,deadline,log)
                    if rc:break
        if rc==0 and (work/'main.pdf').is_file():status='completed'
    except TimeoutError:status='timeout';rc=124
    except (ValueError,OSError):status='failed';rc=1
    (output/'compile.log').write_bytes(log[:MAX_LOG])
    listed=['compile.log']
    for name in ('main.log','main.pdf'):
        path=work/name
        if path.is_file() and not path.is_symlink() and path.stat().st_size<=MAX_OUTPUT and (name!='main.pdf' or status=='completed'):
            shutil.copyfile(path,output/name);listed.append(name)
    artifacts=[];size=0
    for name in listed:
        data=(output/name).read_bytes();size+=len(data)
        if size>MAX_OUTPUT:raise ValueError('Compile artifact limit exceeded')
        artifacts.append({'path':name,'sha256':digest(data),'bytes':len(data)})
    result={'schema':1,'status':status,'returncode':rc,'artifacts':artifacts,'compiler':tools}
    (output/'manifest.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps({'type':'complete','status':status}),flush=True)
    return rc


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--verify-runtime':
        verify_runtime(sys.argv[2]);raise SystemExit(0)
    if len(sys.argv)!=3 or sys.argv[1]!='compile':raise SystemExit('Unsupported worker job')
    raise SystemExit(compile_job(sys.argv[2]))
