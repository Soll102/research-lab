"""Explicitly staged, per-job-approved, offline Python experiments.

Authoring does not execute. Approval belongs to a trusted user interface, not a
model/tool argument. The command-line runner requires an interactive user review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from . import isolated_jobs as J
from .research_project import unlinked


def _bytes(path: Path, maximum=32*1024*1024) -> bytes:
    path=unlinked(path.parent,path.name)
    if not path.is_file() or path.stat().st_nlink!=1:
        raise ValueError('Input must be an ordinary independent file')
    with path.open('rb') as stream:data=stream.read(maximum+1)
    if len(data)>maximum:raise ValueError('Input byte limit exceeded')
    return data


def approval_fingerprint(spec: dict, *, _fixed_batch=False) -> str:
    job=J.validate_job_spec(spec)
    if job['kind']!='experiment':raise ValueError('Only experiment approval is supported')
    root=Path(job['input_stage'])
    if _fixed_batch:
        files={p.relative_to(root).as_posix():hashlib.sha256(_bytes(p)).hexdigest()
               for p in J._files(root)}
        return _fingerprint(job,files)
    from ._reviewed_experiment_inputs import capture
    snapshot=capture(job,J._files(root))
    return _fingerprint(job,snapshot.file_hashes(),_manual=True)


def _fingerprint(job, files, *, _manual=False):
    envelope={'job':job,'files':files,'policy':'experiment-v1-no-host-tools'}
    if _manual:
        from ._reviewed_experiment_inputs import POLICY
        envelope['transport']=POLICY
    return hashlib.sha256(json.dumps(envelope,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _review_request(job, records, *, _fixed_batch=False):
    fields={name:digest for name,_,digest in records}
    fingerprint=_fingerprint(job,fields,_manual=not _fixed_batch)
    request={'schema':1,'status':'awaiting_user_approval','approval_sha256':fingerprint,
             'job_root':job['job_root'],'image_digest':job['image_digest'],'runtime_backend':job['runtime_backend'],
             'input_files':[{'path':name,'bytes':size,'sha256':digest} for name,size,digest in records],
             'limits':{k:job[k] for k in J.LIMITS}|{'timeout_seconds':job['timeout_seconds']},
             'network':'none','writable_host_mounts':[],'host_tools':False}
    if not _fixed_batch:
        from ._reviewed_experiment_inputs import INPUT_TMPFS_MB
        request.update(input_transport='verified private tmpfs snapshot, no host mount',
                       input_tmpfs_mb=INPUT_TMPFS_MB,
                       work_tmpfs_mb=job['tmpfs_mb']-INPUT_TMPFS_MB)
    return request


def _prepared_spec(root):
    spec=json.loads(_bytes(unlinked(root,'spec.json'),128*1024))
    if Path(spec.get('job_root','')).absolute()!=root:raise ValueError('Job root identity mismatch')
    return spec


def review_snapshot(job_root: Path) -> tuple[dict,str,dict]:
    """Derive displayed source, data hashes and limits from one concrete snapshot."""
    from ._reviewed_experiment_inputs import capture
    root=Path(job_root).absolute()
    spec=J.validate_job_spec(_prepared_spec(root))
    if spec['kind']!='experiment':
        raise ValueError('Only experiment review is supported')
    snap=capture(spec,J._files(Path(spec['input_stage'])))
    request=_review_request(spec,snap.records)
    saved=json.loads(_bytes(unlinked(root,'approval_request.json'),128*1024))
    if (not isinstance(saved,dict) or saved.get('status')!='awaiting_user_approval'
            or saved.get('approval_sha256')!=request['approval_sha256']):
        raise PermissionError('Job changed or uses an old transport; prepare a fresh review request')
    return request,dict(snap.files)['experiment.py'].decode('utf8'),spec



def prepare_experiment(code: str, inputs: dict[str,Path], jobs_root: Path, *,
                       image_digest: str, runtime_backend='docker', timeout_seconds=120,
                       memory_mb=512, cpus=1) -> dict:
    """Copy only caller-selected data. Return a review request, never approval."""
    from .sandbox import scan_code
    from .experiment_profiles import profile_for_image
    if not isinstance(code,str) or not code.strip() or len(code.encode())>128*1024:
        raise ValueError('Experiment source must be nonempty and at most 128 KiB')
    profile=profile_for_image(image_digest)
    # An unknown local image cannot claim the vetted third-party package set.
    # Legacy WSL imports remain unchanged; container review is profile-specific.
    imports=profile.import_roots if profile is not None else frozenset()
    findings=scan_code(code,third_party=imports)
    if findings:
        label=profile.label if profile is not None else 'unrecognized image (stdlib-only preflight)'
        raise ValueError('Source review blocked for '+label+': '+'; '.join(findings[:5]))
    if not isinstance(inputs,dict) or len(inputs)>8:raise ValueError('Select at most 8 data files')
    payload={};total=0
    for relative,source in inputs.items():
        if not isinstance(relative,str) or not J.EXPERIMENT_INPUT.fullmatch('data/'+relative):
            raise ValueError('Data names must be ordinary CSV/TSV/JSON/JSONL/TXT paths')
        data=_bytes(Path(source).absolute(),16*1024*1024-total);total+=len(data)
        if total>16*1024*1024:raise ValueError('Selected data exceeds 16 MiB')
        payload['data/'+relative]=data
    return _stage_experiment(code,payload,jobs_root,image_digest=image_digest,
                             runtime_backend=runtime_backend,timeout_seconds=timeout_seconds,
                             memory_mb=memory_mb,cpus=cpus)


def _stage_experiment(code, data_payload, jobs_root, *, image_digest, runtime_backend,
                      timeout_seconds, memory_mb, cpus, _capture=None):
    # Only trusted controller callers use this after validating the data/source.
    payload=dict(data_payload)
    root_parent=Path(jobs_root).absolute()
    job_id='experiment-'+uuid4().hex
    root=unlinked(root_parent,job_id)
    # A newly-owned staging tree only, never an existing project or home mount.
    root.mkdir(parents=True,exist_ok=False)
    (root/'inputs').mkdir();(root/'outputs').mkdir()
    payload['experiment.py']=code.encode('utf8')
    record={'schema':1,'files':{name:hashlib.sha256(data).hexdigest() for name,data in payload.items()},
            'timeout_seconds':timeout_seconds,'max_artifact_bytes':J.MAX_ARTIFACT,
            'max_output_bytes':8*1024*1024,'max_log_bytes':J.MAX_ARTIFACT}
    payload['job.json']=json.dumps(record,sort_keys=True).encode()
    for relative,data in payload.items():
        target=unlinked(root/'inputs',relative);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
    spec={'schema':1,'kind':'experiment','job_id':job_id,'image_digest':image_digest,
          'runtime_backend':runtime_backend,'job_root':str(root),'input_stage':str(root/'inputs'),
          'output_stage':str(root/'outputs'),'timeout_seconds':timeout_seconds,
          'memory_mb':memory_mb,'cpus':cpus,'pids':64,'tmpfs_mb':64,'max_output_bytes':8*1024*1024,
          'max_log_bytes':J.MAX_ARTIFACT}
    spec=J.validate_job_spec(spec)
    records=tuple((name,len(data),hashlib.sha256(data).hexdigest()) for name,data in sorted(payload.items()))
    request=_review_request(spec,records,_fixed_batch=_capture is not None)
    (root/'spec.json').write_text(json.dumps(spec,indent=2),encoding='utf8')
    (root/'approval_request.json').write_text(json.dumps(request,indent=2),encoding='utf8')
    if _capture is not None:
        _capture.extend(payload.items())
    return request


def run_prepared(job_root: Path, *, approval_sha256: str, should_stop=None,
                 _fixed_batch_inputs=None) -> dict:
    root=Path(job_root).absolute()
    spec=_prepared_spec(root)
    options={'_fixed_batch_inputs':_fixed_batch_inputs} if _fixed_batch_inputs is not None else {}
    return J.run_isolated(spec,approval_sha256=approval_sha256,should_stop=should_stop,**options)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Prepare first; explicitly approve the exact reviewed job second.')
    sub=parser.add_subparsers(dest='command',required=True)
    prepare=sub.add_parser('prepare');prepare.add_argument('--code',type=Path,required=True)
    prepare.add_argument('--input',action='append',default=[],metavar='NAME=PATH')
    prepare.add_argument('--jobs-root',type=Path,required=True);prepare.add_argument('--image',required=True)
    prepare.add_argument('--runtime',choices=sorted(J.RUNTIMES),default='docker')
    prepare.add_argument('--timeout',type=int,default=120)
    run=sub.add_parser('run');run.add_argument('--job-root',type=Path,required=True)

    args=parser.parse_args(argv)
    if args.command=='prepare':
        selected={}
        for entry in args.input:
            name,separator,path=entry.partition('=')
            if not separator or name in selected:raise ValueError('Invalid/duplicate selected input')
            selected[name]=Path(path)
        result=prepare_experiment(_bytes(args.code.absolute(),128*1024).decode('utf8'),selected,args.jobs_root,
                                  image_digest=args.image,runtime_backend=args.runtime,timeout_seconds=args.timeout)
    else:
        # Do not accept an auto-yes flag or redirected/piped model text.
        if not sys.stdin.isatty():raise PermissionError('Run approval requires an interactive user terminal')
        root=args.job_root.absolute()
        request,source,_=review_snapshot(root)
        fingerprint=request['approval_sha256']
        print(json.dumps(request,indent=2,ensure_ascii=False))
        print('\nEXACT SOURCE TO REVIEW:\n'+source)
        response=input('To approve this one job, type its full SHA256 shown above (anything else cancels): ').strip()
        if response!=fingerprint:raise PermissionError('Experiment cancelled: exact user approval was not given')
        result=run_prepared(root,approval_sha256=response)
    print(json.dumps(result,indent=2,ensure_ascii=False))
    return 0 if result['status'] in ('completed','awaiting_user_approval') else 1


if __name__=='__main__':raise SystemExit(main())
