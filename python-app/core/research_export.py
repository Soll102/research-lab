"""Fresh isolated compilation and hash-bound, separately consented publication."""
from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
import zipfile
import os
from uuid import uuid4

from . import isolated_jobs as JOB, research_sharing as SHARE, workspace as WS
from .research_project import sha, unlinked, read_record
from .research_results import attribution
from .venue_profiles import resolve_profile, profile_sha256

SOURCE_NAME=re.compile(r'(?:main\.tex|references\.bib|STYLE_NOTICE\.md|[A-Za-z0-9_-]+\.(?:sty|bst)|figures/[a-f0-9]{12}\.(?:png|jpe?g|pdf))')
ERRORS=re.compile(r'(?im)^.*(?:undefined references|Citation[^\n]*undefined|Undefined control sequence|LaTeX Error|Missing character|Emergency stop|Fatal error).*$')


def _sources(project:Path,profile:dict):
    project=Path(project).absolute()
    unlinked(project.parent,project.name)
    if profile!=resolve_profile(profile.get('id')):
        raise ValueError('Venue profile is not the current pinned profile')
    manifest_bytes=read_record(unlinked(project,'manifest.json'))
    manifest=json.loads(manifest_bytes)
    if not isinstance(manifest,dict) or not isinstance(manifest.get('files'),dict):
        raise ValueError('Generated source manifest is missing')
    from .crew_latex import TEMPLATES
    template=next((key for key,value in TEMPLATES.items() if value[0]==manifest.get('template')),None)
    if template is None:raise ValueError('Unknown source template identity')
    if profile['template'] is not None and profile['template']!=template:
        raise ValueError('Source template differs from the requested venue profile')
    pinned=resolve_profile('cvpr-2027-review' if template=='cvpr' else 'iclr-2026-review')
    if sha(manifest.get('template_source'))!=pinned['source_record_sha256']:
        raise ValueError('Style source metadata changed')
    files={};total=0
    if not {'main.tex','references.bib'}<=manifest['files'].keys() or len(manifest['files'])>128:
        raise ValueError('Incomplete or excessive generated source set')
    for name,expected in manifest['files'].items():
        if not isinstance(name,str) or not SOURCE_NAME.fullmatch(name):
            raise ValueError('Non-allowlisted manuscript source')
        data=read_record(unlinked(project,name));total+=len(data)
        if sha(data)!=expected:raise ValueError('Generated source changed: '+name)
        files[name]=data
    for style in pinned['style_files']:
        name=Path(style['path']).name
        if name not in files or sha(files[name])!=style['sha256']:
            raise ValueError('Generated style does not match the pinned author kit')
    if total>32*1024*1024:raise ValueError('Compilation source limit exceeded')
    main=files['main.tex'].decode('utf8')
    if profile.get('anonymous') and r'\author{Anonymous authors}' not in main:
        raise ValueError('Anonymous review profile requires the anonymous generated author field')
    if 'scientific_binding_sha256' in manifest:
        data=read_record(unlinked(project,'scientific_binding.json'))
        if sha(data)!=manifest['scientific_binding_sha256']:raise ValueError('Scientific export binding changed')
        binding=json.loads(data)
        _science(binding['report'],binding['registry'],binding['approval'],binding['contract'])
        if sha(binding['report'].encode('utf8'))!=manifest.get('source_report_sha256'):
            raise ValueError('Scientific source report identity changed')
    return manifest,sha(manifest_bytes),files


def _science(report,registry,approval,contract):
    from . import manuscript_contract as M,research_results as R
    R.verify_approval(registry,approval,approval['inventory_sha256'])
    if (contract.get('sha256')!=sha({k:v for k,v in contract.items() if k!='sha256'})
            or contract.get('registry_sha256')!=registry['sha256'] or contract.get('approval_sha256')!=approval['sha256']
            or contract.get('tables')!=M.canonical_tables(registry,approval)):
        raise ValueError('Scientific manuscript contract is stale')
    if M.replace_bound_tables(report,contract['tables'])!=report:
        raise ValueError('Canonical scientific tables were rewritten after generation')
    findings=M.check_numeric_bindings(report,registry,contract)
    if not findings['passed']:raise ValueError('Scientific numeric/caption bindings contain blocking findings')
    return findings


def bind_scientific_export(project,report,registry,approval,contract):
    findings=_science(report,registry,approval,contract)
    project=Path(project).absolute();manifest_path=unlinked(project,'manifest.json')
    manifest=json.loads(read_record(manifest_path))
    if sha(report.encode('utf8'))!=manifest.get('source_report_sha256'):raise ValueError('Exported manuscript differs from approved scientific source')
    binding={'schema':1,'report':report,'registry':registry,'approval':approval,'contract':contract,
             'numeric_findings':findings,'scope':'Scoped source/number binding; collection validity and semantic completeness remain unverified.'}
    data=json.dumps(binding,ensure_ascii=False,sort_keys=True).encode('utf8')
    target=unlinked(project,'scientific_binding.json')
    if target.exists() and target.read_bytes()!=data:raise ValueError('A different scientific binding already exists')
    WS.atomic_write(target,data);manifest['scientific_binding_sha256']=sha(data)
    WS.atomic_write(manifest_path,json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf8'))
    return {'sha256':sha(data),'numeric_findings':findings}


def compile_request(project:Path,profile:dict,image_digest:str,*,timeout_seconds=180)->dict:
    _,_,files=_sources(project,profile)
    if type(timeout_seconds) is not int or not 1<=timeout_seconds<=3600:raise ValueError('Invalid compilation deadline')
    if not isinstance(image_digest,str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',image_digest):
        raise ValueError('A prepared immutable local research runtime image is required')
    project=Path(project).absolute()
    job_id='compile-'+uuid4().hex
    root=unlinked(project.parent,'compile-jobs/'+job_id)
    source=root/'inputs';output=root/'outputs'
    # All source/profile hashes pass before staging begins. Nothing else in the
    # project or workspace is copied into the compile sandbox.
    (source/'project').mkdir(parents=True);output.mkdir()
    staged={}
    for name,data in files.items():
        if name=='STYLE_NOTICE.md':continue
        path=unlinked(source,'project/'+name)
        path.parent.mkdir(parents=True,exist_ok=True);WS.atomic_write(path,data);staged[name]=sha(data)
    payload={'schema':1,'files':staged,'timeout_seconds':timeout_seconds}
    WS.atomic_write(source/'job.json',json.dumps(payload,sort_keys=True).encode('utf8'))
    return {'schema':1,'kind':'compile','job_id':job_id,'image_digest':image_digest,
            'job_root':str(root),'input_stage':str(source),'output_stage':str(output),'timeout_seconds':timeout_seconds}


def _artifact(spec,entry):
    if not isinstance(entry,dict) or entry.get('path') not in JOB.OUTPUTS['compile']:
        raise ValueError('Unexpected compile artifact')
    path=unlinked(Path(spec['output_stage']),entry['path'])
    if entry.get('absolute_path') is not None and Path(entry['absolute_path']).absolute()!=path:
        raise ValueError('Compile artifact escaped the fresh output stage')
    data=read_record(path)
    if len(data)!=entry.get('bytes') or sha(data)!=entry.get('sha256'):
        raise ValueError('Fresh compile artifact hash mismatch')
    return path,data


def _page_compliance(profile,texts):
    if profile.get('rules_status')!='rules_verified' or not profile.get('page_rule'):
        return {'rules_status':'rules_unverified','page_compliance':'unknown','counted_pages':None}
    rule=profile['page_rule'];count=len(texts)
    if rule['counting']=='body_excluding_references':
        headings=[(index,match.start()) for index,text in enumerate(texts)
                  for match in re.finditer(r'(?m)^\s*(?:\d+\.?\s+)?References\s*$',text)]
        if len(headings)!=1:
            return {'rules_status':'rules_verified','page_compliance':'unknown','counted_pages':None,
                    'page_issue':'Reference boundary is absent/ambiguous; no page compliance is inferred.'}
        index,offset=headings[0]
        # A mixed body/reference page counts as a body page; do not silently
        # subtract a fractional page or assume header text is not body content.
        count=index+bool(texts[index][:offset].strip())
    return {'rules_status':'rules_verified','counted_pages':count,
            'page_compliance':'passed' if count<=rule['max_pages'] else 'failed'}


def compile_draft(project:Path,profile:dict,image_digest:str,*,runner=None,timeout_seconds=180)->dict:
    result={'schema':1,'status':'failed','pdf':None,'pdf_sha256':None,'pages':None,
            'profile':profile,'profile_sha256':profile_sha256(profile),'rules_status':profile.get('rules_status'),
            'publication_ready':False,'findings':[],'layout_findings':[],
            'scope':'Compilation verifies rendering artifacts; it does not establish scientific validity or submission compliance.'}
    spec=None
    try:
        _,source_hash,files=_sources(project,profile)
        result.update(source_manifest_sha256=source_hash,source_files={name:sha(data) for name,data in files.items()})
        if not image_digest:
            result.update(status='unavailable',error='Prepare and select a pinned research runtime. No host TeX fallback.')
            return result
        spec=compile_request(project,profile,image_digest,timeout_seconds=timeout_seconds)
        worker=(runner or JOB.run_isolated)(spec)
        result['job_root']=spec['job_root'];result['image_digest']=image_digest
        if worker.get('status')!='completed' or type(worker.get('returncode')) is not int or worker['returncode']!=0:
            result.update(status=worker.get('status') if worker.get('status') in ('unavailable','timeout','cancelled') else 'failed',
                          error=worker.get('error') or 'Fresh isolated compilation did not complete')
        else:
            if _sources(project,profile)[1]!=source_hash:raise ValueError('Manuscript changed while compiling')
            artifacts={}
            for entry in worker.get('artifacts',[]):
                if entry.get('path') in artifacts:raise ValueError('Duplicate compile output')
                artifacts[entry['path']]=_artifact(spec,entry)
            if not {'main.pdf','main.log','compile.log'}<=artifacts.keys():raise ValueError('No fresh isolated PDF and final-pass compiler log were produced')
            logs='\n'.join(data.decode('utf8',errors='replace') for name,(_,data) in artifacts.items() if name.endswith('.log'))
            if len(logs.encode('utf8'))>4*1024*1024:raise ValueError('Compile logs exceed capacity')
            # Initial LaTeX passes normally have unresolved citations. The worker
            # already requires every command to exit successfully; validate the
            # final pass, while retaining the complete transcript for diagnosis.
            final_log=artifacts['main.log'][1].decode('utf8',errors='replace')
            result['findings']=ERRORS.findall(final_log)
            result['layout_findings']=re.findall(r'(?m)^.*Overfull[^\n]*$',final_log)
            if result['findings']:raise ValueError('Compilation retains unresolved citations, fonts or TeX errors')
            pdf,data=artifacts['main.pdf']
            import fitz
            with fitz.open(stream=data,filetype='pdf') as document:
                if document.is_encrypted or not 1<=len(document)<=1000:raise ValueError('Invalid or encrypted PDF')
                pages=len(document)
                page_text=[page.get_text() for page in document]
            result.update(status='compiled',pdf=str(pdf),pdf_sha256=sha(data),pdf_bytes=len(data),pages=pages,
                          rules_status='rules_unverified',page_compliance='unknown',
                          compiler=worker.get('compiler') or 'prepared image: '+image_digest)
            result.update(_page_compliance(profile,page_text))
    except (ValueError,TypeError,KeyError,OSError,RuntimeError) as exc:
        result.update(status='failed',pdf=None,pdf_sha256=None,error=str(exc))
    result['sha256']=sha({k:v for k,v in result.items() if k!='sha256'})
    if spec:WS.atomic_write(Path(spec['job_root'])/'validation.json',json.dumps(result,ensure_ascii=False,indent=2).encode('utf8'))
    return result


def publication_manifest(project:Path,validation:dict,*,grants:dict,recipient:str)->dict:
    if (not isinstance(validation,dict) or validation.get('sha256')!=sha({k:v for k,v in validation.items() if k!='sha256'})
            or validation.get('status')!='compiled'):
        raise ValueError('A bound fresh compilation record is required')
    profile=validation['profile'];_,manifest_hash,files=_sources(project,profile)
    if manifest_hash!=validation.get('source_manifest_sha256') or {n:sha(d) for n,d in files.items()}!=validation.get('source_files'):
        raise ValueError('Source or asset identity changed after compilation')
    if profile_sha256(profile)!=validation.get('profile_sha256'):raise ValueError('Venue approval identity changed')
    job_root=Path(validation['job_root']).absolute()
    if job_root.parent!=Path(project).absolute().parent/'compile-jobs' or not re.fullmatch(r'compile-[a-f0-9]{32}',job_root.name):
        raise ValueError('Publication must reference the job-owned compile staging root')
    expected_pdf=unlinked(job_root,'outputs/main.pdf')
    if Path(validation['pdf']).absolute()!=expected_pdf:raise ValueError('Publication PDF is not the bound isolated output')
    pdf=read_record(expected_pdf)
    if sha(pdf)!=validation['pdf_sha256']:raise ValueError('Compiled PDF changed')
    # Each generated/public asset has an independent current export grant.
    entries=[]
    for name,data in {**files,'main.pdf':pdf}.items():
        SHARE.require_grant(grants,sha(data),'public_export',recipient)
        entries.append({'path':name,'sha256':sha(data),'bytes':len(data)})
    public_profile={k:v for k,v in profile.items() if k!='rules_review'}
    result={'schema':1,'kind':'public_manuscript','files':entries,'profile':public_profile,
            'profile_sha256':validation['profile_sha256'],'compile_sha256':validation['sha256'],
            'rules_status':validation['rules_status'],'page_compliance':validation.get('page_compliance','unknown'),
            'publication_ready':False,'anonymous':profile.get('anonymous',False),
            'scope':'Generated manuscript/bibliography/styles/consented figures/PDF only. Runtime prompts and private review records excluded.'}
    result['sha256']=sha(result);return result


def approve_submission(package_manifest:dict,*,reviewer:str,approved_at:str)->dict:
    attribution(reviewer,approved_at)
    if (not isinstance(package_manifest,dict) or package_manifest.get('kind')!='public_manuscript'
            or package_manifest.get('sha256')!=sha({k:v for k,v in package_manifest.items() if k!='sha256'})):
        raise ValueError('Exact final public package manifest required')
    if package_manifest.get('page_compliance')=='failed':raise ValueError('The package exceeds its verified page rule')
    result={'schema':1,'package_sha256':package_manifest['sha256'],'profile_sha256':package_manifest['profile_sha256'],
            'asset_hashes':{f['path']:f['sha256'] for f in package_manifest['files']},
            'reviewer':reviewer,'approved_at':approved_at,'status':'human_approved_bound_package',
            'rules_status':package_manifest['rules_status'],'publication_ready':False,
            'scope':'Attributable human decision for this exact package; no automatic submission or scientific certification.'}
    result['sha256']=sha(result);return result


def write_public_package(project:Path,validation:dict,*,grants:dict,recipient:str,destination:Path,current_grants=None)->dict:
    """Write an immutable public allowlist; recheck queued consent before commit."""
    destination=Path(destination).absolute();unlinked(destination.parent,destination.name)
    if destination.exists():raise ValueError('Choose a fresh package destination')
    loader=current_grants or (lambda:grants)
    manifest=publication_manifest(project,validation,grants=loader(),recipient=recipient)
    destination.parent.mkdir(parents=True,exist_ok=True)
    handle=tempfile.NamedTemporaryFile(prefix='.labs-package-',suffix='.zip',dir=destination.parent,delete=False)
    temporary=Path(handle.name);handle.close()
    try:
        with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            for file in manifest['files']:
                path=Path(validation['pdf']) if file['path']=='main.pdf' else unlinked(Path(project),file['path'])
                data=read_record(path)
                if sha(data)!=file['sha256']:raise ValueError('Package asset changed during export')
                archive.writestr(file['path'],data)
            archive.writestr('publication_manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        if publication_manifest(project,validation,grants=loader(),recipient=recipient)!=manifest:
            raise ValueError('Queued publication bindings changed')
        if destination.exists():raise ValueError('Package destination appeared during export')
        os.rename(temporary,destination)
    finally:
        if temporary.exists():temporary.unlink()
    return {'path':str(destination),'manifest':manifest,'sha256':sha(destination.read_bytes())}


def private_review_manifest(run:Path,*,grants:dict,recipient:str)->dict:
    names=('08_report.md','08f_validation.json','08g_article_review.json','peer_review.json','readiness.json',
           'research/numeric_findings.json','research/contributions.json','research/manuscript_contract.json')
    files=[]
    for name in names:
        path=unlinked(run,name)
        if not path.is_file():continue
        data=read_record(path)
        SHARE.require_grant(grants,sha(data),'human_review',recipient)
        files.append({'path':name,'sha256':sha(data),'bytes':len(data)})
    result={'schema':1,'kind':'private_review','files':files,'recipient':recipient,
            'scope':'Private scientific/editorial records, separately consented; no raw material or runtime prompt inheritance.'}
    result['sha256']=sha(result);return result
