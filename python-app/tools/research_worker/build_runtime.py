"""Explicit offline build from an already-local digest-pinned Python/TeX base."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def validate_lock(lock):
    if (not isinstance(lock,dict) or set(lock)-{'schema','status','base_image','tools','instructions'}
            or lock.get('schema')!=1 or lock.get('status')!='prepared'):
        raise ValueError('Supply an explicitly reviewed prepared dependency lock')
    if not isinstance(lock.get('base_image'),str) or not re.fullmatch(r'(?:[a-zA-Z0-9][a-zA-Z0-9./:_-]*@)?sha256:[a-f0-9]{64}',lock['base_image']):
        raise ValueError('An existing immutable local image ID or repository@sha256 base is required; no mutable tag')
    if set(lock.get('tools',{}))!={'python3','pdflatex','bibtex'} or any(not isinstance(v,str) or not v.strip() or '\n' in v or '\r' in v or len(v)>500 for v in lock['tools'].values()):
        raise ValueError('Exact first-line --version identities for Python/TeX/BibTeX are required')
    return lock


def build(lock_path:Path,output:Path,*,run=None):
    run=run or subprocess.run
    lock=validate_lock(json.loads(lock_path.read_text(encoding='utf8')))
    if output.exists():raise ValueError('Choose a fresh runtime manifest path')
    if not shutil.which('docker'):raise ValueError('Docker is unavailable; no setup attempted')
    inspected=run(['docker','image','inspect',lock['base_image']],capture_output=True,text=True,timeout=10)
    if inspected.returncode:raise ValueError('Base image is not already local; no implicit pull is allowed')
    source=Path(__file__).resolve().parent;assets=source.parents[1]/'assets/latex'
    # Fresh, allowlisted context. Never send the repository/home/.env to Docker.
    with tempfile.TemporaryDirectory(prefix='labs-research-build-') as temporary:
        context=Path(temporary);hashes={}
        for name in ('runner.py','Dockerfile'):
            data=(source/name).read_bytes();(context/name).write_bytes(data);hashes[name]=hashlib.sha256(data).hexdigest()
        (context/'runtime.lock').write_text(json.dumps(lock,sort_keys=True),encoding='utf8')
        hashes['runtime.lock']=hashlib.sha256((context/'runtime.lock').read_bytes()).hexdigest()
        metadata=json.loads((assets/'sources.json').read_text(encoding='utf8'))
        expected={'cvpr2027':{'cvpr.sty','ieeenat_fullname.bst'},
                  'iclr2026':{'iclr2026_conference.sty','iclr2026_conference.bst'}}
        if set(metadata)!=set(expected):raise ValueError('Unexpected style build context')
        for family,record in metadata.items():
            if {f.get('file') for f in record['files']}!=expected[family]:raise ValueError('Unexpected style source filenames')
            for file in record['files']:
                path=assets/family/file['file'];data=path.read_bytes()
                if path.is_symlink() or hashlib.sha256(data).hexdigest()!=file['sha256']:raise ValueError('Style source changed')
                target=context/'assets'/family/file['file'];target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
                hashes[target.relative_to(context).as_posix()]=file['sha256']
        for name in ('sources.json','NOTICE.md'):
            data=(assets/name).read_bytes();(context/'assets'/name).write_bytes(data)
            hashes['assets/'+name]=hashlib.sha256(data).hexdigest()
        iid=context/'image.id'
        result=run(['docker','build','--pull=false','--network=none','--build-arg','BASE_IMAGE='+lock['base_image'],
                    '--iidfile',str(iid),str(context)],capture_output=True,text=True,timeout=900)
        if result.returncode or not iid.is_file():raise ValueError('Runtime build failed; sources/lock retained')
        image=iid.read_text().strip()
        if not re.fullmatch(r'sha256:[a-f0-9]{64}',image):raise ValueError('Build did not return an immutable image identity')
        record={'schema':1,'image_digest':image,'lock':lock,'build_context_sha256':hashes,'status':'prepared'}
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(record,indent=2),encoding='utf8')
    return record


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lock',required=True,type=Path);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(build(args.lock,args.output),indent=2))
