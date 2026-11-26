"""Versioned native/adapted dispatch. No direct provider or automatic fallback."""
from __future__ import annotations
import copy
from pathlib import Path
import re
import time
from .research_project import sha,identifier,relative_path
from .model_policy import require_free_model
from . import research_sharing as S,research_results as R

ENGINES=('labs','paper_orchestra_adapted')
PIN='d9bae997e793a015ed38bb1605be9eb58c00284f'
# Absolute opt-in ceilings, not defaults. The UI/CLI retain their 100k default.
# Real multimodal jobs reserve inline-media bytes conservatively; an explicit
# larger allowance must be possible without weakening the reservation contract.
CAPS={'tokens':1000000,'requests':80,'step_seconds':90,'seconds':900}

def validate_engine_request(request:dict)->dict:
    if not isinstance(request,dict) or request.get('engine') not in ENGINES:raise ValueError('Unsupported research engine')
    fields={'schema','job_id','engine','mode','project','project_sha256','inventory','registry','registry_sha256','approval','approval_sha256','projection','projection_sha256','sources','source_policy','venue','models','limits','grants','artifacts','upstream_pin','adaptation_sha256','execution_consent','runtime_manifest','project_file','attempt','variant','track','target_words'}
    if set(request)-fields or request.get('schema')!=1:raise ValueError('Invalid engine request fields/schema')
    identifier(request.get('job_id'),'Job ID')
    if request.get('mode')!='paper_from_existing_results':raise ValueError('External/common engine requests require existing results mode')
    if type(request.get('target_words',3000)) is not int or not 3000<=request.get('target_words',3000)<=30000:raise ValueError('Bounded manuscript word target required')
    for field in ('project','registry','approval','projection'):
        expected=request.get(field+'_sha256')
        if not isinstance(expected,str) or expected!=sha(request.get(field)):raise ValueError('Changed engine '+field+' identity')
    registry=request['registry'];approval=request['approval'];inventory=request['inventory']
    R.verify_approval(registry,approval,inventory['sha256'])
    expected=S.provider_projection(request['project'],inventory,registry,approval,request['grants'],recipient='openrouter')
    if expected!=request['projection']:raise ValueError('Consent projection changed')
    if set(request.get('models',{}))!={'writer','reflection'}:raise ValueError('Exact writer/reflection models required')
    for model in request['models'].values():require_free_model(model,vision=request['engine']=='paper_orchestra_adapted')
    if set(request.get('limits',{}))!=set(CAPS):raise ValueError('Finite production limits required')
    for key,maximum in CAPS.items():
        if type(request['limits'][key]) is not int or not 1<=request['limits'][key]<=maximum:raise ValueError('Invalid production limit')
    if type(request.get('execution_consent')) is not bool:raise ValueError('Explicit external execution consent required')
    if request.get('source_policy')!='frozen':raise ValueError('This integration accepts only explicit frozen sources')
    if not isinstance(request.get('sources'),list) or len(request['sources'])>64:raise ValueError('Bounded frozen sources required')
    seen=set()
    for source in request['sources']:
        if not isinstance(source,dict) or set(source)-{'id','title','authors','year','url','abstract','extended','scope','sha256','venue','publicationDate','published','snapshot_scope','arxiv_id','source'}:raise ValueError('Unsupported frozen source fields')
        identifier(source.get('id'),'Source ID')
        if source['id'] in seen or source.get('sha256')!=sha({k:v for k,v in source.items() if k!='sha256'}):raise ValueError('Frozen source identity changed')
        seen.add(source['id'])
    if request.get('upstream_pin')!=PIN:raise ValueError('Upstream revision changed')
    from .orchestra_jobs import adaptation_identity
    if request.get('adaptation_sha256')!=adaptation_identity():raise ValueError('Adaptation source changed')
    from .venue_profiles import resolve_profile
    if request.get('venue')!=resolve_profile(request.get('venue',{}).get('id')):raise ValueError('Venue/style identity changed')
    if not isinstance(request.get('artifacts'),list) or len(request['artifacts'])>16:raise ValueError('Explicit bounded artifact list required')
    for artifact in request['artifacts']:
        if not isinstance(artifact,dict) or set(artifact)!={'path','sha256','kind'}:raise ValueError('Invalid selected artifact')
        path=relative_path(artifact['path'])
        if any(part.lower() in {'gold','.env','original_paper.pdf'} for part in Path(path).parts) or artifact['kind'] not in ('figure','raw'):
            raise ValueError('Evaluator/private artifact staging is forbidden')
        if artifact['kind']=='figure' and Path(path).suffix.lower() not in ('.png','.jpg','.jpeg','.pdf'):raise ValueError('Unsupported supplied figure')
        S.require_grant(request['grants'],artifact['sha256'],'provider','openrouter')
    if len(__import__('json').dumps(request,allow_nan=False).encode())>16*1024*1024:raise ValueError('Engine request too large')
    return copy.deepcopy(request)

def run_engine(request,*,api_key,should_stop,on_progress=None,workspace_base=None,output=None):
    from . import storage
    if storage.get_api_provider() != 'openrouter':
        raise ValueError('The frozen research-engine integrations currently require the OpenRouter provider.')
    request=validate_engine_request(request)
    if not request['execution_consent']:raise PermissionError('Explicit engine execution consent required')
    from .crew import Crew
    from .run_budget import RunBudget
    from . import storage,budget
    from .workspace import active_base
    base=Path(workspace_base or active_base()).absolute()
    out=Path(output) if output else base/'engine-attempts'/request['job_id']
    if out.exists():raise ValueError('Engine changes/retries require a fresh attempt')
    limits=request['limits'];deadline=time.monotonic()+limits['seconds']
    # A common engine request declares its model identities explicitly. Cover
    # every Crew role so pipeline planning/review cannot inherit the desktop's
    # rotating pools while a benchmark records only the selected writer model.
    role_names=set(budget.ROLE_MODELS)|{'orchestra_outline','orchestra_literature','orchestra_writer','orchestra_reflection','writer','reporter'}
    roles={role:[request['models']['reflection' if role.endswith('reflection') else 'writer']] for role in role_names}
    native=request['engine']=='labs'
    crew=Crew(request['project']['question'],api_key,out_dir=out,workspace_base=base,should_stop=should_stop,project_file=request.get('project_file','research_project.json') if native else None,research_mode=request['mode'] if native else None,run_experiments=False,allow_run=False,long_run=True,article_quality=native,article_words=request.get('target_words',3000),power_step_timeout=limits['step_seconds'],production_budget=RunBudget(limits['tokens'],limits['requests'],deadline),max_run_seconds=limits['seconds'],role_models=roles)
    crew.generation_options={'temperature':0.7}
    crew._run_deadline=deadline
    if request['engine']=='paper_orchestra_adapted':
        from .orchestra_jobs import run_orchestra
        return run_orchestra(request,crew=crew,should_stop=should_stop,on_progress=on_progress)
    if request.get('variant','labs') not in ('labs','single-pass') or request.get('track','pipeline') not in ('writing','pipeline','recovery','conference-export'):raise ValueError('Unsupported native engine track/variant')
    from benchmarks.labs.benchmark import frozen_search
    source_bank={s['id']:s for s in request['sources']}
    crew.paper_search=frozen_search(source_bank)
    crew.paper_fulltext=lambda aid:next((s.get('extended','') for s in request['sources'] if aid in (s.get('id'),s.get('arxiv_id'))),'')
    crew.frozen_corpus=True;crew.deep_report=request.get('variant','labs')!='single-pass'
    summary={'execution_status':'failed'}
    try:
        if request.get('track') in ('writing','conference-export','recovery'):
            from . import crew_research as CR,crew_state as CS
            crew._prepare_workspace_inputs();crew.papers=copy.deepcopy(request['sources'])
            crew._write('01_papers.json',__import__('json').dumps(crew.papers,ensure_ascii=False,indent=2))
            context=CR.imported_analysis(crew,{})
            if request['track']=='recovery':
                CS.checkpoint(crew,context,phase='layers',completed_nodes=[])
                crew=CS.resume(crew.dir,api_key,should_stop=lambda:True,allow_run=False)
                crew.run(max_revise=0);summary={'execution_status':'stopped'}
            else:
                crew.stage8_report();summary={'execution_status':'complete'}
        else:summary=crew.run(max_revise=0)
    except Exception as exc:summary={'execution_status':'stopped' if should_stop() else 'failed','error':type(exc).__name__+': '+str(exc).replace(api_key,'[redacted]')[:300]}
    path=crew.dir/'08_report.md';data=path.read_bytes() if path.is_file() else b''
    status=summary.get('execution_status')
    result={'schema':1,'engine':'labs','execution_status':'interrupted' if should_stop() or status in ('stopped','timeout') else 'complete' if data and status=='complete' else 'failed',
        'document':{'format':'markdown','path':'08_report.md','sha256':sha(data)} if data else None,
        'artifacts':[],'source_map':request['sources'],'actual_models':sorted(crew.models_used),'completed_stages':list((getattr(crew,'_progress',{}) or {}).get('completed_nodes',[])),
        'production_usage':crew.production_budget.snapshot(),'quality':{'manuscript':'needs_review'},'audit_coverage':'scoped_native'}
    result['approved_materials']={'observations':request['projection']['observations'],'trial_context':request['projection']['trial_context']}
    if summary.get('error'):result['error']=summary['error']
    result['comparison_conditions']={'materials':request['projection_sha256'],'sources':sha(request['sources']),'venue':sha(request['venue']),
        'resources':limits,'models':None,'settings':None,'review':None,'host':None,'representation':'markdown','extractor':None,'compilation':None}
    from .workspace import atomic_write
    atomic_write(crew.dir/'engine_result.json',__import__('json').dumps(result,indent=2).encode())
    return result
