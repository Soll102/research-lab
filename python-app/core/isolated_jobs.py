"""Bounded, keyless Docker jobs. No host execution or network fallback."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time

from .research_project import identifier,unlinked,read_record
from . import workspace as WS

KINDS={'compile','orchestra'}
LIMITS={'cpus':(2,1,2),'memory_mb':(1024,128,1024),'pids':(128,16,128),
        'tmpfs_mb':(128,16,128),'max_output_bytes':(64*1024*1024,1,64*1024*1024),
        'max_log_bytes':(2*1024*1024,1,2*1024*1024),'grace_seconds':(3,1,3)}
MAX_MESSAGE=1024*1024
COMPILE_INPUT=re.compile(r'(?:job\.json|project/(?:main\.tex|references\.bib|[A-Za-z0-9_-]+\.(?:sty|bst)|figures/[a-f0-9]{12}\.(?:png|jpe?g|pdf)))')
OUTPUTS={'compile':{'main.pdf','main.log','compile.log'}}
ORCHESTRA_INPUT=re.compile(r'(?:job\.json|tables\.json|sources\.json|raw_materials/(?:idea_sparse\.md|experimental_log\.md|figures/(?:info\.json|[a-f0-9]{12}\.(?:png|jpe?g|pdf))|shared/[a-f0-9]{12}\.(?:txt|md|json|jsonl|csv))|template/(?:template\.tex|guidelines\.md|[A-Za-z0-9_-]+\.(?:sty|bst)))')
ORCHESTRA_OUTPUT=re.compile(r'(?:main\.(?:tex|pdf)|references\.bib|compile\.log|engine\.json|source_map\.json|citation_map\.json|[A-Za-z0-9_-]+\.(?:sty|bst)|figures/[a-f0-9]{12}\.(?:png|jpe?g|pdf))')


def _env():
    return {**{k:v for k,v in os.environ.items() if k.upper() in
            {'PATH','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA'}},
            'DOCKER_CONTEXT':'default'}


def _options():
    return {'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}


def _files(root):
    out=[]
    def walk(base,depth):
        if depth>8:raise ValueError('Job artifact nesting limit exceeded')
        for path in base.iterdir():
            unlinked(root,path.relative_to(root).as_posix())
            if path.is_dir():walk(path,depth+1)
            elif path.is_file():out.append(path)
            else:raise ValueError('Nonregular job artifact')
            if len(out)>256:raise ValueError('Job artifact count limit exceeded')
    walk(root,0)
    return out


def validate_job_spec(spec:dict)->dict:
    fields={'schema','image_digest','kind','job_id','job_root','input_stage','output_stage','timeout_seconds'}
    if not isinstance(spec,dict) or set(spec)-fields-set(LIMITS) or fields-set(spec):raise ValueError('Invalid isolated job fields')
    if type(spec.get('schema')) is not int or spec['schema']!=1 or spec.get('kind') not in KINDS:
        raise ValueError('Unsupported isolated job schema/kind')
    if not isinstance(spec['image_digest'],str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',spec['image_digest']):
        raise ValueError('A prepared immutable local image digest is required')
    identifier(spec['job_id'],'Job ID')
    if type(spec['timeout_seconds']) is not int or not 1<=spec['timeout_seconds']<=3600:
        raise ValueError('Job timeout must be 1–3600 seconds')
    result=copy.deepcopy(spec)
    for key,(default,lo,hi) in LIMITS.items():
        value=result.get(key,default)
        if type(value) is not int or not lo<=value<=hi:raise ValueError('Invalid job limit: '+key)
        result[key]=value
    for key in ('job_root','input_stage','output_stage'):
        raw=spec[key]
        if not isinstance(raw,str) or not Path(raw).is_absolute() or any(c in raw for c in ',\r\n\x00'):
            raise ValueError('Job staging paths must be explicit absolute local paths')
    root=Path(spec['job_root']).absolute()
    if not root.is_dir():raise ValueError('Job-owned staging root is missing')
    for name,key in [('inputs','input_stage'),('outputs','output_stage')]:
        target=unlinked(root,name)
        if Path(spec[key]).absolute()!=target or not target.is_dir():raise ValueError('Only job-owned input/output staging can be mounted')
        result[key]=str(target)
    if any(Path(result['output_stage']).iterdir()):raise ValueError('Job outputs must be fresh and empty')
    if unlinked(root,'job_result.json').exists():raise ValueError('Choose a fresh job root')
    inputs=_files(Path(result['input_stage']))
    if result['kind']=='compile' and any(not COMPILE_INPUT.fullmatch(p.relative_to(Path(result['input_stage'])).as_posix()) for p in inputs):
        raise ValueError('Compile input staging contains a non-allowlisted file')
    if result['kind']=='orchestra' and any(not ORCHESTRA_INPUT.fullmatch(p.relative_to(Path(result['input_stage'])).as_posix()) for p in inputs):
        raise ValueError('Orchestra input staging contains a non-allowlisted file')
    if sum(p.stat().st_size for p in inputs)>32*1024*1024:raise ValueError('Input stage exceeds 32 MiB')
    result['job_root']=str(root)
    return result


def docker_argv(spec:dict)->list[str]:
    job=validate_job_spec(spec)
    return ['docker','run','--rm','-i','--pull=never','--name=labs-'+job['job_id'],
        '--network=none','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges',
        '--user=65534:65534','--cpus='+str(job['cpus']),'--memory='+str(job['memory_mb'])+'m',
        '--pids-limit='+str(job['pids']),
        '--tmpfs=/tmp:rw,noexec,nosuid,size='+str(job['tmpfs_mb']*1024*1024),
        '--mount=type=bind,src='+job['input_stage']+',dst=/inputs,readonly',
        '--mount=type=bind,src='+job['output_stage']+',dst=/outputs',
        '--workdir=/tmp','--env=PYTHONUNBUFFERED=1',job['image_digest'],
        'python3','-I','/worker/runner.py',job['kind'],'/inputs/job.json']


def runtime_diagnostic(image_digest:str)->dict:
    if not isinstance(image_digest,str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',image_digest):
        return {'available':False,'status':'not_prepared','error':'Select an explicitly prepared immutable research runtime image.'}
    if not shutil.which('docker'):
        return {'available':False,'status':'unavailable','error':'Docker is unavailable; sources remain usable. No host compiler fallback.'}
    try:
        result=subprocess.run(['docker','image','inspect',image_digest,'--format','{{.Id}}'],
            capture_output=True,text=True,timeout=8,env=_env(),**_options())
        available=result.returncode==0 and result.stdout.strip()==image_digest
        return {'available':available,'status':'ready' if available else 'not_prepared','image_digest':image_digest,
                'error':None if available else 'Prepared image is absent or the local engine is unavailable. No pull/build was attempted.'}
    except (OSError,subprocess.TimeoutExpired):
        return {'available':False,'status':'unavailable','image_digest':image_digest,'error':'Local runtime diagnostic failed; no setup attempted.'}


def _collect(job):
    root=Path(job['output_stage']); paths=_files(root)
    if sum(p.stat().st_size for p in paths)>job['max_output_bytes']:raise ValueError('Job output byte limit exceeded')
    manifest=json.loads(read_record(unlinked(root,'manifest.json')))
    if (not isinstance(manifest,dict) or manifest.get('schema')!=1 or type(manifest.get('returncode')) is not int
            or manifest.get('status') not in ('completed','failed','timeout') or not isinstance(manifest.get('artifacts'),list)):
        raise ValueError('Invalid worker completion manifest')
    checked=[]; seen=set()
    if len(manifest['artifacts'])>256:raise ValueError('Output artifact count limit exceeded')
    for record in manifest['artifacts']:
        if not isinstance(record,dict) or set(record)!={'path','sha256','bytes'} or record['path'] in seen:
            raise ValueError('Invalid artifact manifest entry')
        allowed=bool(ORCHESTRA_OUTPUT.fullmatch(record['path'])) if job['kind']=='orchestra' else record['path'] in OUTPUTS[job['kind']]
        if not allowed:raise ValueError('Non-allowlisted worker output')
        path=unlinked(root,record['path'])
        if not path.is_file() or path.name=='manifest.json' or type(record['bytes']) is not int or path.stat().st_size!=record['bytes']:
            raise ValueError('Output artifact byte identity mismatch')
        digest=hashlib.sha256()
        with path.open('rb') as handle:
            for chunk in iter(lambda:handle.read(65536),b''):digest.update(chunk)
        if digest.hexdigest()!=record['sha256']:raise ValueError('Output artifact digest mismatch')
        seen.add(record['path']);checked.append({**record,'absolute_path':str(path)})
    return manifest,checked


def run_isolated(spec:dict,*,on_message=None,should_stop=None)->dict:
    job=validate_job_spec(spec); argv=docker_argv(spec)
    root=Path(job['job_root']); status='failed'; error=None; artifacts=[]; returncode=None
    diagnostic=runtime_diagnostic(job['image_digest'])
    result={'schema':1,'job_id':job['job_id'],'kind':job['kind'],'image_digest':job['image_digest'],
            'status':'unavailable','artifacts':[],'runtime':diagnostic,'network':'none','host_fallback':False}
    if not diagnostic.get('available'):
        WS.atomic_write(root/'job_result.json',json.dumps(result,indent=2).encode());return result
    messages=queue.Queue(maxsize=64); cancel=threading.Event(); proc=None; log=bytearray(); pending=[]; buffers={'stdout':bytearray()}
    pool=ThreadPoolExecutor(max_workers=3,thread_name_prefix='research-broker') if on_message else None
    readers=[]; ended=set(); started=time.monotonic()
    redact=getattr(on_message,'redact',lambda text:text)
    def read_pipe(name,pipe):
        try:
            while not cancel.is_set():
                # A broker request can be much smaller than 4096 bytes. Buffered
                # read(n) waits for n/EOF and deadlocks an interactive worker.
                chunk=pipe.read1(4096)
                if not chunk:break
                while not cancel.is_set():
                    try:messages.put((name,chunk),timeout=.05);break
                    except queue.Full:pass
        finally:
            while not cancel.is_set():
                try:messages.put((name,None),timeout=.05);break
                except queue.Full:pass
    def handle(name,chunk):
        if chunk is None:ended.add(name);return
        if name=='stderr':
            content=redact(chunk.decode('utf8',errors='replace')).encode('utf8')
            if len(log)+len(content)>job['max_log_bytes']:raise ValueError('Worker log limit exceeded')
            log.extend(content);return
        buf=buffers['stdout'];buf.extend(chunk)
        while b'\n' in buf:
            line,_,rest=buf.partition(b'\n');buf[:]=rest
            if len(line)>MAX_MESSAGE:raise ValueError('Worker protocol message limit exceeded')
            if not line:continue
            value=json.loads(line)
            if not isinstance(value,dict):raise ValueError('Worker protocol must contain JSON objects')
            if value.get('type') in ('complete','progress'):continue
            if value.get('type')!='request' or pool is None:raise ValueError('Unexpected worker protocol message')
            if len(pending)>=3:raise ValueError('Worker pending request limit exceeded')
            pending.append(pool.submit(on_message,value))
        if len(buf)>MAX_MESSAGE:raise ValueError('Worker protocol message limit exceeded')
    try:
        proc=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              env=_env(),cwd=root,**_options())
        initial=getattr(on_message,'start_message',None)
        if initial is not None:
            data=json.dumps(initial,allow_nan=False).encode()+b'\n'
            if len(data)>MAX_MESSAGE:raise ValueError('Bootstrap too large')
            proc.stdin.write(data);proc.stdin.flush()
        for name,pipe in [('stdout',proc.stdout),('stderr',proc.stderr)]:
            thread=threading.Thread(target=read_pipe,args=(name,pipe),daemon=True);thread.start();readers.append(thread)
        while True:
            if should_stop and should_stop():status='cancelled';break
            if time.monotonic()-started>=job['timeout_seconds']:status='timeout';break
            try:handle(*messages.get(timeout=.025))
            except queue.Empty:pass
            for future in list(pending):
                if not future.done():continue
                response=future.result();pending.remove(future)
                if response is not None:
                    data=json.dumps(response,ensure_ascii=False,allow_nan=False).encode('utf8')+b'\n'
                    if len(data)>MAX_MESSAGE:raise ValueError('Broker response limit exceeded')
                    proc.stdin.write(data);proc.stdin.flush()
            paths=_files(Path(job['output_stage']))
            if sum(p.stat().st_size for p in paths)>job['max_output_bytes']:raise ValueError('Job output byte limit exceeded')
            if proc.poll() is not None and len(ended)==2 and messages.empty():
                returncode=proc.returncode
                if buffers['stdout'].strip():raise ValueError('Incomplete worker protocol line')
                manifest,artifacts=_collect(job)
                status=('completed' if returncode==0 and manifest['status']=='completed' and manifest['returncode']==0 else 'failed')
                break
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
        error=str(exc) if on_message is None else 'Worker/broker protocol failed ('+type(exc).__name__+')'
        status='failed'
    finally:
        cancel.set()
        if status!='completed':
            abort=getattr(on_message,'cancel',None)
            if callable(abort):abort()
        try:
            cleanup=subprocess.run(['docker','rm','--force','labs-'+job['job_id']],capture_output=True,text=True,
                                   timeout=job['grace_seconds']+3,env=_env(),**_options())
            cleaned=cleanup.returncode==0 or 'No such container' in cleanup.stderr
        except (OSError,subprocess.TimeoutExpired):cleaned=False
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=job['grace_seconds'])
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=3)
            for pipe in (proc.stdin,proc.stdout,proc.stderr):
                try:pipe.close()
                except OSError:pass
        if pool:pool.shutdown(wait=False,cancel_futures=True)
        for thread in readers:thread.join(timeout=.2)
    if not cleaned:
        if status=='completed':status='failed'
        error='Owned-container cleanup could not be verified'
    result.update(status=status,artifacts=artifacts,returncode=returncode,error=error,
                  cleanup_verified=cleaned,log=log.decode('utf8',errors='replace'))
    WS.atomic_write(root/'job_result.json',json.dumps(result,ensure_ascii=False,indent=2).encode('utf8'))
    return result
