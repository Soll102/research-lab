"""Consent projection, immutable staging and optional adapted worker jobs."""
from __future__ import annotations
import copy
import json
from pathlib import Path
from uuid import uuid4
from .research_project import sha,canonical,unlinked,read_record
from . import research_sharing as S,research_results as R,workspace as WS

def adaptation_identity():
    root=Path(__file__).resolve().parents[1]/'tools/orchestra_worker'
    names=('adapter.py','runner.py','protocol.py','upstream_manifest.json')
    files={n:sha((root/n).read_bytes()) for n in names if (root/n).is_file()}
    files['compile_tools.py']=sha((root.parent/'research_worker/runner.py').read_bytes())
    return sha(files)

def make_orchestra_request(project,inventory,registry,approval,sources,venue,*,model,reflection_model,limits,grants,target_words=3000):
    from .research_engines import PIN,validate_engine_request
    view=S.provider_projection(project,inventory,registry,approval,grants,recipient='openrouter')
    safe_sources=[]
    for source in sources:
        allowed={'id','title','authors','year','url','abstract','extended','scope','venue','publicationDate','published','snapshot_scope','arxiv_id','source'}
        item={k:v for k,v in source.items() if k in allowed}
        if not item.get('year') and source.get('published'):item['year']=int(source['published'][:4])
        item['sha256']=sha(item);safe_sources.append(item)
    record={'schema':1,'job_id':'orchestra-'+uuid4().hex,'engine':'paper_orchestra_adapted','mode':project['mode'],
        'project':copy.deepcopy(project),'project_sha256':sha(project),'inventory':copy.deepcopy(inventory),
        'registry':copy.deepcopy(registry),'registry_sha256':sha(registry),'approval':copy.deepcopy(approval),'approval_sha256':sha(approval),
        'projection':view,'projection_sha256':sha(view),'sources':safe_sources,'source_policy':'frozen','venue':copy.deepcopy(venue),
        'models':{'writer':model,'reflection':reflection_model},'limits':copy.deepcopy(limits),'grants':copy.deepcopy(grants),
        'artifacts':[],'upstream_pin':PIN,'adaptation_sha256':adaptation_identity(),'execution_consent':False,'runtime_manifest':None,'target_words':target_words}
    return validate_engine_request(record)

def stage_orchestra_inputs(request,base,output):
    from .research_engines import validate_engine_request
    request=validate_engine_request(request)
    if not request['execution_consent']:raise PermissionError('External engine execution consent is required')
    output=Path(output).absolute();unlinked(output.parent,output.name)
    if output.exists():raise ValueError('Choose fresh immutable engine staging')
    view=request['projection']
    ideas=[m['content'] for m in view['materials'] if m['role'] in ('idea','method','notes','scope')]
    files={'raw_materials/idea_sparse.md':(view['question']+'\n\n'+'\n\n'.join(ideas)).encode(),
        'raw_materials/experimental_log.md':(R.render_observations(request['registry'],request['approval']['selected_ids'])+'\n\nUser reported; not locally executed.\n'+json.dumps(view['trial_context'],ensure_ascii=False)).encode(),
        'tables.json':canonical(_tex_tables(request)), 'sources.json':canonical(request['sources'])}
    for artifact in request['artifacts']:
        data=read_record(unlinked(base,artifact['path']))
        if sha(data)!=artifact['sha256']:raise ValueError('Selected artifact bytes changed')
        prefix='raw_materials/figures/' if artifact['kind']=='figure' else 'raw_materials/shared/'
        files[prefix+sha(data)[:12]+Path(artifact['path']).suffix.lower()]=data
    figures=[{'name':Path(n).name,'caption':'Supplied illustration; collection validity unverified.'} for n in files if n.startswith('raw_materials/figures/')]
    files['raw_materials/figures/info.json']=canonical(figures)
    from .crew_latex import document
    template=request['venue']['template']
    if template is None:raise ValueError('Adapted writing requires a pinned conference template')
    scaffold=('# TITLE_PENDING\n\n## Abstract\n\nABSTRACT_PENDING\n\n## Introduction\n\nINTRO_PENDING\n\n'
        '## Related Work\n\nRELATED_PENDING\n\n## Method\n\nMETHOD_PENDING\n\n## Results\n\nLABSCANONICALRESULTS\n\n'
        '## Discussion\n\nDISCUSSION_PENDING\n\n## Limitations\n\nLIMITATIONS_PENDING\n\n## Conclusion\n\nCONCLUSION_PENDING')
    tex=document(scaffold,[],template)
    if request['sources']:
        from .crew_latex import TEMPLATES
        tex=tex.replace(r'\end{document}',r'\bibliographystyle{'+TEMPLATES[template][2]+'}\n'+r'\bibliography{references}'+'\n'+r'\end{document}')
    files['template/template.tex']=tex.replace('LABSCANONICALRESULTS','% LABS_TABLE_BEGIN results\n% LABS_TABLE_END results').encode()
    files['template/guidelines.md']=('Use the pinned anonymous style. Page rules: '+request['venue']['rules_status']+'. Preserve canonical LABS_TABLE markers and supplied-only observations. Target up to '+str(request.get('target_words',3000))+' words, but stay shorter when evidence is sparse; do not pad or fabricate content.').encode()
    assets=Path(__file__).resolve().parents[1]/'assets/latex'
    for style in request['venue']['style_files']:
        data=read_record(assets/style['path'])
        if sha(data)!=style['sha256']:raise ValueError('Pinned style changed')
        files['template/'+Path(style['path']).name]=data
    # A worker receives only the authorized projection, not approval identities,
    # unselected numbers, grants, evaluator labels or private workspace paths.
    job={k:request[k] for k in ('schema','job_id','engine','upstream_pin','adaptation_sha256','models','limits')}
    from tools.orchestra_worker.adapter import ADAPTATION_VERSION,normalized_cutoff
    from datetime import datetime,timezone
    cutoff=normalized_cutoff(request['project'].get('cutoff') or datetime.now(timezone.utc).date().isoformat())
    job.update(files={n:sha(d) for n,d in files.items()},venue_id=request['venue']['id'],
               research_cutoff=cutoff,adaptation_version=ADAPTATION_VERSION,max_output_tokens=32768)
    files['job.json']=canonical(job)
    if sum(map(len,files.values()))>32*1024*1024:raise ValueError('Engine staging limit exceeded')
    output.mkdir(parents=True)
    for name,data in files.items():
        p=unlinked(output,name);p.parent.mkdir(parents=True,exist_ok=True);WS.atomic_write(p,data)
    return {'schema':1,'files':{n:sha(d) for n,d in files.items()},'projection_sha256':request['projection_sha256']}

def _tex_tables(request):
    from .crew_latex import escape as esc
    rows=R.selected_rows(request['registry'],request['approval']['selected_ids'])
    lines=[r'\begin{table}[t]\centering\small',r'\begin{tabular}{lll}\hline Observation & Metric (unit) & Value \\ \hline']
    lines += [esc(r['id'])+' & '+esc(r['metric']+' ('+str(r['unit'])+')')+' & '+esc(str(r['value']))+r' \\' for r in rows]
    lines += [r'\hline\end{tabular}',r'\caption{User-reported supplied observations; no local execution or inferred uncertainty.}\end{table}']
    return {'results':'\n'.join(lines)}

def orchestra_runtime_diagnostic(manifest):
    from .isolated_jobs import runtime_diagnostic
    from .research_engines import PIN
    if not isinstance(manifest,dict) or manifest.get('upstream_pin')!=PIN or manifest.get('adaptation_sha256')!=adaptation_identity():
        return {'status':'unavailable','available':False,'error':'Prepare the exact pinned adapted worker explicitly.'}
    required={'schema','status','upstream_pin','adaptation_sha256','image_digest','lock_sha256','build_files_sha256'}
    if set(manifest)!=required or manifest.get('status')!='prepared':return {'available':False,'status':'unavailable','error':'Complete prepared runtime manifest required.'}
    source=Path(__file__).resolve().parents[1]/'tools/orchestra_worker'
    hashes=manifest.get('build_files_sha256',{})
    for name in ('adapter.py','runner.py','protocol.py','upstream_manifest.json','Dockerfile','NOTICE'):
        if hashes.get(name)!=sha((source/name).read_bytes()):return {'available':False,'status':'unavailable','error':'Prepared adapter bytes changed.'}
    return runtime_diagnostic(manifest.get('image_digest'))

def run_orchestra(request,*,crew,should_stop,on_progress=None,runner=None,current_grants=None):
    from .research_engines import validate_engine_request
    from . import isolated_jobs as J
    from .orchestra_broker import OrchestraBroker
    request=validate_engine_request(request)
    if not request['execution_consent']:raise PermissionError('External engine execution consent required')
    root=Path(crew.dir);root.mkdir(parents=True,exist_ok=True)
    result={'schema':1,'engine':'paper_orchestra_adapted','execution_status':'unavailable','document':None,'artifacts':[],
        'source_map':request['sources'],'completed_stages':[],'production_usage':None,'quality':{'manuscript':'needs_review'},'upstream_pin':request['upstream_pin'],'adaptation_sha256':request['adaptation_sha256']}
    diagnostic=orchestra_runtime_diagnostic(request['runtime_manifest'])
    if not diagnostic.get('available'):
        result['runtime']=diagnostic;WS.atomic_write(root/'engine_result.json',canonical(result));return result
    stage_orchestra_inputs(request,Path(crew.workspace_base),root/'inputs');(root/'outputs').mkdir()
    if current_grants is None:
        from .crew_research import _optional
        current_grants=lambda:_optional(Path(crew.workspace_base),'research_sharing.json',S.empty_store())
    broker=OrchestraBroker(request,crew,__import__('secrets').token_urlsafe(32),should_stop=should_stop,on_progress=on_progress,current_grants=current_grants)
    spec={'schema':1,'job_id':request['job_id'],'kind':'orchestra','job_root':str(root.absolute()),'input_stage':str((root/'inputs').absolute()),'output_stage':str((root/'outputs').absolute()),'image_digest':request['runtime_manifest']['image_digest'],'timeout_seconds':request['limits']['seconds']}
    try:
        raw=(runner or J.run_isolated)(spec,on_message=broker,should_stop=broker.stopped)
        result['execution_status']='interrupted' if raw['status'] in ('cancelled','timeout') else 'failed'
        if raw.get('error'):result['error']=str(raw['error'])[:500]
        result['artifacts']=[{k:v for k,v in a.items() if k!='absolute_path'} for a in raw.get('artifacts',[])]
        for artifact in result['artifacts']:
            if not J.ORCHESTRA_OUTPUT.fullmatch(artifact['path']):raise ValueError('Unsupported engine output artifact')
            data=read_record(unlinked(root/'outputs',artifact['path']))
            if sha(data)!=artifact['sha256'] or len(data)!=artifact['bytes']:raise ValueError('Engine output identity changed')
        if raw['status']!='completed' and (root/'outputs/engine.json').is_file():
            failed=json.loads(read_record(unlinked(root/'outputs','engine.json')))
            result['error']=str(failed.get('error') or result.get('error') or 'Worker did not complete')[:500]
        if raw['status']=='completed':
            completion=json.loads(read_record(unlinked(root/'outputs','engine.json')))
            required={'outline','literature','sections','reflection','compile'}
            if completion.get('success') is not True or not required<=set(completion.get('completed_stages',[])):raise ValueError('Upstream returned false or incomplete success')
            doc=next((a for a in result['artifacts'] if a['path']=='main.tex'),None)
            pdf=next((a for a in result['artifacts'] if a['path']=='main.pdf'),None)
            if not doc or not pdf:raise ValueError('Fresh engine TeX/PDF output missing')
            from .research_documents import extract_pdf_review
            extract_pdf_review(unlinked(root/'outputs','main.pdf'))
            text=read_record(unlinked(root/'outputs','main.tex')).decode('utf8')
            from tools.orchestra_worker.adapter import enforce_canonical_tables
            if text!=enforce_canonical_tables(text,_tex_tables(request)):raise ValueError('Canonical output table differs')
            result.update(execution_status='complete',document={'format':'latex','path':'outputs/main.tex','sha256':doc['sha256']},completed_stages=completion['completed_stages'],
                          review_pdf={'path':'outputs/main.pdf','sha256':pdf['sha256'],'validation':'fresh_verified'})
    except (ValueError,KeyError,OSError,TypeError) as exc:result.update(execution_status='failed',error=str(exc))
    finally:broker.close()
    result['production_usage']=crew.production_budget.snapshot()
    result['actual_models']=broker.actual_models;result['audit_coverage']='numeric prose and visuals require independent review'
    result['approved_materials']={'observations':request['projection']['observations'],'trial_context':request['projection']['trial_context']}
    result['comparison_conditions']={'materials':request['projection_sha256'],'sources':sha(request['sources']),'venue':sha(request['venue']),
        'resources':request['limits'],'models':None,'settings':None,'review':None,'host':None,
        'representation':'pdf','extractor':None,'compilation':'fresh_verified' if result.get('review_pdf') else None}
    WS.atomic_write(root/'engine_result.json',canonical(result));return result
