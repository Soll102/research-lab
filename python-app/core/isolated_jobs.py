"""Bounded, keyless Docker jobs. No host execution or network fallback."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import queue
import re
import shutil
import subprocess
import threading
import time
from uuid import uuid4

from .research_project import identifier,unlinked,read_record
from . import workspace as WS

KINDS={'compile','orchestra','experiment'}
RUNTIMES={'docker','wsl-docker'}
EXPERIMENT_INPUT=re.compile(r'(?:job\.json|experiment\.py|data/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\.(?:csv|tsv|json|jsonl|txt))')
EXPERIMENT_OUTPUT=re.compile(r'(?:stdout\.txt|[A-Za-z0-9_-]+\.(?:json|csv|tsv|txt|png)|figures/[A-Za-z0-9_-]+\.png)')
MAX_ARTIFACT=512*1024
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
    if not isinstance(spec,dict) or set(spec)-fields-set(LIMITS)-{'runtime_backend'} or fields-set(spec):raise ValueError('Invalid isolated job fields')
    if type(spec.get('schema')) is not int or spec['schema']!=1 or spec.get('kind') not in KINDS:
        raise ValueError('Unsupported isolated job schema/kind')
    if not isinstance(spec['image_digest'],str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',spec['image_digest']):
        raise ValueError('A prepared immutable local image digest is required')
    identifier(spec['job_id'],'Job ID')
    if type(spec['timeout_seconds']) is not int or not 1<=spec['timeout_seconds']<=3600:
        raise ValueError('Job timeout must be 1–3600 seconds')
    result=copy.deepcopy(spec)
    result['runtime_backend']=spec.get('runtime_backend','docker')
    if result['runtime_backend'] not in RUNTIMES:raise ValueError('Unsupported local container runtime')
    for key,(default,lo,hi) in LIMITS.items():
        value=result.get(key,default)
        if type(value) is not int or not lo<=value<=hi:raise ValueError('Invalid job limit: '+key)
        result[key]=value
    for key in ('job_root','input_stage','output_stage'):
        raw=spec[key]
        if not isinstance(raw,str) or not Path(raw).is_absolute() or any(c in raw for c in ',\r\n\x00') or raw.startswith(('\\\\','//')):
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
    if result['kind']=='experiment' and any(not EXPERIMENT_INPUT.fullmatch(p.relative_to(Path(result['input_stage'])).as_posix()) for p in inputs):
        raise ValueError('Experiment input staging contains a non-allowlisted file')
    if any(p.stat().st_nlink!=1 for p in inputs):raise ValueError('Input stage must contain independent copies')
    if sum(p.stat().st_size for p in inputs)>32*1024*1024:raise ValueError('Input stage exceeds 32 MiB')
    result['job_root']=str(root)
    return result


def _docker_command(backend='docker'):
    if backend=='wsl-docker':
        # Fixed local daemon only. Root is the daemon client, NEVER the worker.
        return ['wsl','-d','Ubuntu','-u','root','--','/usr/bin/env','-i',
                'PATH=/usr/bin:/bin','HOME=/nonexistent','/usr/bin/docker',
                '--config=/nonexistent','--host=unix:///var/run/docker.sock']
    if backend!='docker':raise ValueError('Unsupported local container runtime')
    return ['docker']


def _mount_path(path,backend):
    if backend!='wsl-docker':return path
    p=PureWindowsPath(path)
    if not re.fullmatch(r'[A-Za-z]:',p.drive) or not p.root:
        raise ValueError('WSL mounts require a local absolute Windows drive path')
    return '/mnt/'+p.drive[0].lower()+'/'+('/'.join(p.parts[1:]))


def docker_argv(spec:dict,*,container_name=None,_fixed_batch_wire=None,_manual_snapshot=None)->list[str]:
    job=validate_job_spec(spec)
    name=container_name or 'labs-'+job['job_id']
    if not re.fullmatch(r'labs-[a-z0-9-]{1,100}',name):raise ValueError('Invalid owned container name')
    argv=_docker_command(job['runtime_backend'])+['run','--rm','-i','--pull=never','--name='+name,
        '--network=none','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges',
        '--user=65534:65534','--cpus='+str(job['cpus']),'--memory='+str(job['memory_mb'])+'m',
        '--memory-swap='+str(job['memory_mb'])+'m','--pids-limit='+str(job['pids']),
        '--ulimit=nofile=256:256','--ulimit=core=0','--log-driver=none']
    if job['kind']=='experiment':
        if _fixed_batch_wire is not None and _manual_snapshot is None:
            from . import _sealed_experiment_inputs as Seal
            if job['tmpfs_mb']!=64:
                raise ValueError('Fixed batch isolation policy mismatch')
            input_mb, bootstrap = Seal.INPUT_TMPFS_MB, Seal.BOOTSTRAP
            header_identity=hashlib.sha256(_fixed_batch_wire).hexdigest()
        elif _manual_snapshot is not None and _fixed_batch_wire is None:
            from . import _reviewed_experiment_inputs as Reviewed
            if type(_manual_snapshot) is not Reviewed.Snapshot or job['tmpfs_mb']!=64:
                raise ValueError('Manual experiment isolation policy mismatch')
            input_mb, bootstrap = Reviewed.INPUT_TMPFS_MB, Reviewed.BOOTSTRAP
            header_identity=_manual_snapshot.header_sha256
        else:
            raise PermissionError('Experiment launch needs a verified private input snapshot')
        return argv+[
            '--tmpfs=/tmp:rw,noexec,nosuid,nodev,size='+str((job['tmpfs_mb']-input_mb)*1024*1024),
            '--tmpfs=/inputs:rw,noexec,nosuid,nodev,size='+str(input_mb*1024*1024)+',mode=0700,uid=65534,gid=65534',
            '--workdir=/tmp','--env=PYTHONUNBUFFERED=1','--entrypoint=python3',job['image_digest'],
            '-I','-c',bootstrap,header_identity]
    if _fixed_batch_wire is not None or _manual_snapshot is not None:
        raise ValueError('Private snapshot transport is experiment-only')
    argv+=['--tmpfs=/tmp:rw,noexec,nosuid,nodev,size='+str(job['tmpfs_mb']*1024*1024),
           '--mount=type=bind,src='+_mount_path(job['input_stage'],job['runtime_backend'])+',dst=/inputs,readonly']
    # Generated code has NO writable host mount. Its bounded artifacts are copied
    # by the broker from validated protocol messages after running in tmpfs.
    if job['kind']!='experiment':
        argv+=['--mount=type=bind,src='+_mount_path(job['output_stage'],job['runtime_backend'])+',dst=/outputs']
    return argv+['--workdir=/tmp','--env=PYTHONUNBUFFERED=1','--entrypoint=python3',job['image_digest'],
                 '-I','/worker/runner.py',job['kind'],'/inputs/job.json']


def _inspect_wsl_compiler(command, should_stop):
    """Allow a cold Ubuntu start while keeping cancellation responsive."""
    deadline = time.monotonic() + 30
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, env=_env(), **_options()) as process:
        try:
            while True:
                if should_stop and should_stop():
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, 30)
                try:
                    output, _ = process.communicate(timeout=min(remaining, 0.25))
                    return subprocess.CompletedProcess(command, process.returncode, output)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


def runtime_diagnostic(image_digest:str,*,runtime_backend='docker',kind=None,should_stop=None)->dict:
    if not isinstance(image_digest,str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',image_digest):
        return {'available':False,'status':'not_prepared','error':'Select an explicitly prepared immutable research runtime image.'}
    if runtime_backend not in RUNTIMES or not shutil.which('wsl' if runtime_backend=='wsl-docker' else 'docker'):
        return {'available':False,'status':'unavailable','error':'Local container runtime is unavailable. No host/WSL Python fallback.'}
    try:
        command=_docker_command(runtime_backend)+['image','inspect',image_digest,'--format','{{json .}}']
        if runtime_backend == "wsl-docker" and kind == "compile":
            result = _inspect_wsl_compiler(command, should_stop)
            if result is None:
                return {"available": False, "status": "cancelled", "backend": runtime_backend}
        else:
            result=subprocess.run(command,capture_output=True,text=True,timeout=8,env=_env(),**_options())
        info=json.loads(result.stdout) if result.returncode==0 else {}
        available=info.get('Id')==image_digest and info.get('Os')=='linux'
        if kind=='experiment':
            available=available and (info.get('Config',{}).get('Labels') or {}).get('org.ailabs.runtime')=='experiment-v1'
        return {'available':bool(available),'status':'ready' if available else 'not_prepared',
                'image_digest':image_digest,'backend':runtime_backend,
                'error':None if available else 'Prepared Linux image/worker contract is absent or engine unavailable. No pull/build was attempted.'}
    except subprocess.TimeoutExpired as exc:
        return {"available": False, "status": "unavailable", "image_digest": image_digest,
                "error": f"The {runtime_backend} image check timed out after {exc.timeout} seconds. "
                         "Start the selected Docker engine and retry."}
    except (OSError,ValueError,TypeError,AttributeError):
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
        allowed=(bool(EXPERIMENT_OUTPUT.fullmatch(record['path'])) if job['kind']=='experiment' else
                 bool(ORCHESTRA_OUTPUT.fullmatch(record['path'])) if job['kind']=='orchestra' else record['path'] in OUTPUTS[job['kind']])
        if not allowed:raise ValueError('Non-allowlisted worker output')
        path=unlinked(root,record['path'])
        if not path.is_file() or path.name=='manifest.json' or type(record['bytes']) is not int or path.stat().st_size!=record['bytes']:
            raise ValueError('Output artifact byte identity mismatch')
        digest=hashlib.sha256()
        with path.open('rb') as handle:
            for chunk in iter(lambda:handle.read(65536),b''):digest.update(chunk)
        if digest.hexdigest()!=record['sha256']:raise ValueError('Output artifact digest mismatch')
        seen.add(record['path']);checked.append({**record,'absolute_path':str(path)})
    actual={p.relative_to(root).as_posix() for p in paths}
    if actual!=seen|{'manifest.json'}:raise ValueError('Unlisted worker output')
    return manifest,checked



def _finish_experiment_container(proc, job, name):
    """Stop an in-flight launcher, remove only its unique owned container, verify."""
    if proc is None:
        return True  # Popen failed; no launcher was created.
    interrupted = proc.poll() is None
    if interrupted:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=job['grace_seconds'])
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            # We can still best-effort remove the named container below.
            pass
    launcher_stopped = proc.poll() is not None
    command = _docker_command(job['runtime_backend'])
    removed = False
    deadline = time.monotonic()+job['grace_seconds']+3
    # A cancelled Docker client may have handed creation to the daemon. A
    # first "No such container" is not confirmation for this in-flight case.
    for delay in (0, .12, .30, .65):
        if delay:
            if time.monotonic()+delay>=deadline:
                break
            time.sleep(delay)
        try:
            remaining = deadline-time.monotonic()
            if remaining<=0:
                break
            result = subprocess.run(command+['rm','--force',name],capture_output=True,text=True,
                                    timeout=remaining,env=_env(),**_options())
            removed = removed or result.returncode==0
            remaining = deadline-time.monotonic()
            if remaining<=0:
                break
            probe = subprocess.run(command+['container','inspect','--format','{{.Id}}',name],
                                   capture_output=True,text=True,timeout=remaining,
                                   env=_env(),**_options())
            stderr = (probe.stderr or '').casefold()
            absent = probe.returncode!=0 and ('no such container' in stderr or 'no such object' in stderr)
            if absent and launcher_stopped and (removed or not interrupted):
                return True
        except (OSError,subprocess.TimeoutExpired):
            break
    # No positive removal after stopping an incomplete client: absence alone
    # cannot rule out a later daemon-side create request for this exact name.
    return False


def run_isolated(spec:dict,*,on_message=None,should_stop=None,approval_sha256=None,
                 _fixed_batch_inputs=None)->dict:
    job=validate_job_spec(spec)
    fixed_wire=None
    manual_snapshot=None
    is_experiment=job['kind']=='experiment'
    if _fixed_batch_inputs is not None and not is_experiment:
        raise ValueError('Fixed batch transport is experiment-only')
    if is_experiment:
        from .sandbox_experiments import approval_fingerprint, _fingerprint
        if type(approval_sha256) is not str or re.fullmatch(r'[0-9a-f]{64}',approval_sha256) is None:
            raise PermissionError('Explicit approval of this exact code, data, image and limits is required')
        if on_message is not None:raise ValueError('Experiment workers cannot call host tools')
        if _fixed_batch_inputs is not None:
            from ._sealed_experiment_inputs import wire_bundle
            if approval_sha256!=approval_fingerprint(job,_fixed_batch=True):
                raise PermissionError('Explicit approval of this exact code, data, image and limits is required')
            fixed_wire=wire_bundle(_fixed_batch_inputs)
            file_hashes={name:hashlib.sha256(content).hexdigest() for name,content in _fixed_batch_inputs}
            if approval_sha256!=_fingerprint(job,file_hashes):
                raise PermissionError('Frozen fixed batch bytes differ from the approved job')
        else:
            from ._reviewed_experiment_inputs import capture
            manual_snapshot=capture(job,_files(Path(job['input_stage'])))
            if approval_sha256!=_fingerprint(job,manual_snapshot.file_hashes(),_manual=True):
                raise PermissionError('Explicit approval of this exact code, data, image and limits is required')
    container_name='labs-'+job['job_id'][:54]+'-'+uuid4().hex
    if manual_snapshot is not None:
        argv=docker_argv(job,_manual_snapshot=manual_snapshot)
    elif fixed_wire is not None:
        argv=docker_argv(job,_fixed_batch_wire=fixed_wire)
    else:
        argv=docker_argv(spec)
    argv=["--name="+container_name if arg.startswith("--name=") else arg for arg in argv]
    root=Path(job['job_root']); status='failed'; error=None; artifacts=[]; returncode=None
    result={'schema':1,'job_id':job['job_id'],'kind':job['kind'],'image_digest':job['image_digest'],
            'status':'unavailable','artifacts':[],'network':'none','host_fallback':False}
    if should_stop and should_stop():
        return {**result,'status':'cancelled','dispatched':False}
    options = {}
    if is_experiment or job["runtime_backend"] != "docker":
        options.update(runtime_backend=job["runtime_backend"], kind=job["kind"])
    if job["kind"] == "compile" and job["runtime_backend"] == "wsl-docker":
        options["should_stop"] = should_stop
    diagnostic = runtime_diagnostic(job["image_digest"], **options)
    result['runtime'] = diagnostic
    if diagnostic.get("status") == "cancelled" or (should_stop and should_stop()):
        return {**result,'status':'cancelled','dispatched':False}
    if not diagnostic.get('available'):
        result["error"] = diagnostic.get("error")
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
    received=set();received_bytes=0;manifest_received=False
    def handle(name,chunk):
        nonlocal received_bytes,manifest_received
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
            if job['kind']=='experiment' and value.get('type')=='artifact':
                if manifest_received or set(value)!={'type','path','data_b64','sha256'}:raise ValueError('Invalid experiment artifact')
                relative=value['path']
                if not isinstance(relative,str) or not EXPERIMENT_OUTPUT.fullmatch(relative) or relative in received:
                    raise ValueError('Unexpected experiment artifact path')
                if len(received)>=32:raise ValueError('Experiment artifact count limit exceeded')
                try:data=base64.b64decode(value['data_b64'],validate=True)
                except (ValueError,TypeError,binascii.Error):raise ValueError('Invalid experiment artifact bytes')
                if len(data)>MAX_ARTIFACT or received_bytes+len(data)>job['max_output_bytes']:raise ValueError('Experiment output limit exceeded')
                if hashlib.sha256(data).hexdigest()!=value['sha256']:raise ValueError('Experiment artifact digest mismatch')
                path=unlinked(Path(job['output_stage']),relative)
                if path.exists():raise ValueError('Refusing to overwrite experiment artifact')
                path.parent.mkdir(parents=True,exist_ok=True);WS.atomic_write(path,data)
                received.add(relative);received_bytes+=len(data);continue
            if job['kind']=='experiment' and value.get('type')=='manifest':
                if manifest_received or set(value)!={'type','manifest'}:raise ValueError('Invalid experiment completion')
                WS.atomic_write(unlinked(Path(job['output_stage']),'manifest.json'),json.dumps(value['manifest']).encode())
                manifest_received=True;continue
            if value.get('type') in ('complete','progress'):continue
            if value.get('type')!='request' or pool is None:raise ValueError('Unexpected worker protocol message')
            if len(pending)>=3:raise ValueError('Worker pending request limit exceeded')
            pending.append(pool.submit(on_message,value))
        if len(buf)>MAX_MESSAGE:raise ValueError('Worker protocol message limit exceeded')
    def write_snapshot(pipe):
        try:
            if manual_snapshot is not None:
                manual_snapshot.write_to(pipe)
            else:
                pipe.write(fixed_wire)
            pipe.flush()
        except (OSError, ValueError):
            # Container early exit or cancellation; the normal protocol requires a
            # valid worker manifest before success can be reported.
            pass
        finally:
            try:pipe.close()
            except OSError:pass
    env=_env(); options=_options()
    # Last check after diagnostics and argv/process setup, immediately before the
    # only Docker dispatch. No cleanup command is needed if nothing was launched.
    if should_stop and should_stop():
        return {**result,'status':'cancelled','dispatched':False}
    try:
        proc=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              env=env,cwd=root,**options)
        if is_experiment:
            writer=threading.Thread(target=write_snapshot,args=(proc.stdin,),daemon=True)
            writer.start();readers.append(writer)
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
        if is_experiment:
            cleaned=_finish_experiment_container(proc,job,container_name)
        else:
            try:
                cleanup=subprocess.run(_docker_command(job['runtime_backend'])+['rm','--force',container_name],capture_output=True,text=True,
                                       timeout=job['grace_seconds']+3,env=_env(),**_options())
                cleaned=cleanup.returncode==0 or 'No such container' in cleanup.stderr
            except (OSError,subprocess.TimeoutExpired):cleaned=False
        if proc is not None:
            if not is_experiment and proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=job['grace_seconds'])
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=3)
            # Don't block the controller on pipe locks if the interrupted
            # launcher could not be confirmed stopped. Report unverified.
            if not is_experiment or proc.poll() is not None:
                for pipe in (proc.stdin,proc.stdout,proc.stderr):
                    try:pipe.close()
                    except OSError:pass
        if pool:pool.shutdown(wait=False,cancel_futures=True)
        for thread in readers:thread.join(timeout=.2)
    if is_experiment and proc is not None:
        result['owned_container_name']=container_name
    if not cleaned:
        if status=='completed':status='failed'
        error='Owned-container cleanup could not be verified'
    if status!='completed':artifacts=[]
    result.update(status=status,artifacts=artifacts,returncode=returncode,error=error,
                  cleanup_verified=cleaned,log=log.decode('utf8',errors='replace'))
    WS.atomic_write(root/'job_result.json',json.dumps(result,ensure_ascii=False,indent=2).encode('utf8'))
    return result
