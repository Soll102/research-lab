"""Explicit optional offline setup; no fetch, package installation or image pull."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from core.research_project import sha,unlinked,read_record
from core.isolated_jobs import _env,_options

def build(lock_path,output,*,run=None):
    from tools.research_worker.build_runtime import validate_lock
    from tools.orchestra_worker.adapter import verify_upstream
    from core.orchestra_jobs import adaptation_identity
    from core.research_engines import PIN
    run=run or subprocess.run;source=Path(__file__).resolve().parent
    lock=json.loads(read_record(Path(lock_path)));packages=lock.get('packages',{})
    validate_lock({k:v for k,v in lock.items() if k!='packages'})
    if set(packages)!={'pydantic','numpy','PyMuPDF','tqdm'} or any(not isinstance(v,str) or not v or len(v)>100 or '\n' in v for v in packages.values()):raise ValueError('Exact prepared package versions required')
    output=Path(output).absolute();unlinked(output.parent,output.name)
    if output.exists():raise ValueError('Fresh runtime manifest required')
    if not shutil.which('docker'):raise ValueError('Docker unavailable')
    if run(['docker','image','inspect',lock['base_image']],capture_output=True,text=True,timeout=10,env=_env(),**_options()).returncode:raise ValueError('Base image not local; no pull attempted')
    upstream=verify_upstream(source/'upstream');hashes={}
    with tempfile.TemporaryDirectory(prefix='labs-orchestra-build-') as temporary:
        context=Path(temporary)
        for name in ('runner.py','adapter.py','protocol.py','Dockerfile','upstream_manifest.json','NOTICE'):
            data=read_record(unlinked(source,name));(context/name).write_bytes(data);hashes[name]=sha(data)
        for name,h in upstream['files'].items():
            data=read_record(unlinked(source/'upstream',name))
            if sha(data)!=h:raise ValueError('Upstream source changed')
            target=context/'upstream'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data);hashes['upstream/'+name]=h
        data=(source.parent/'research_worker/runner.py').read_bytes();(context/'compile_tools.py').write_bytes(data);hashes['compile_tools.py']=sha(data)
        (context/'runtime.lock').write_text(json.dumps(lock,sort_keys=True),encoding='utf8');hashes['runtime.lock']=sha((context/'runtime.lock').read_bytes())
        iid=context/'image.id'
        result=run(['docker','build','--pull=false','--network=none','--build-arg','BASE_IMAGE='+lock['base_image'],'--iidfile',str(iid),str(context)],capture_output=True,text=True,timeout=900,env=_env(),**_options())
        if result.returncode or not iid.is_file():raise ValueError('Explicit runtime build failed')
        image=iid.read_text().strip()
        import re
        if not re.fullmatch('sha256:[a-f0-9]{64}',image):raise ValueError('Immutable image identity missing')
    record={'schema':1,'status':'prepared','image_digest':image,'upstream_pin':PIN,'adaptation_sha256':adaptation_identity(),'lock_sha256':sha(lock),'build_files_sha256':hashes}
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(record,indent=2),encoding='utf8');return record

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check',action='store_true');mode.add_argument('--install',action='store_true')
    p.add_argument('--lock',type=Path,default=Path(__file__).with_name('requirements.lock'));p.add_argument('--manifest',type=Path,required=True)
    a=p.parse_args()
    if a.check:
        from core.orchestra_jobs import orchestra_runtime_diagnostic
        print(json.dumps(orchestra_runtime_diagnostic(json.loads(read_record(a.manifest)) if a.manifest.is_file() else {}),indent=2))
    else:print(json.dumps(build(a.lock,a.manifest),indent=2))
