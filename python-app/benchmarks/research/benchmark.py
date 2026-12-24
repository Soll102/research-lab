"""LabsResearchBench: separated synthetic materials, offline validation and explicit live tracks."""
from __future__ import annotations
import argparse
import copy
import json
from pathlib import Path
import re
import sys
from datetime import datetime,timezone
from uuid import uuid4
import time
if __package__ in (None,''):sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from core.research_project import sha,canonical,unlinked,read_bytes,read_record,validate_project,identifier

DATA=Path(__file__).resolve().parent/'data'
TRACKS=('ingestion','results-validation','writing','pipeline','recovery','conference-export')
FAMILIES={'latency-memory','accuracy','retrieval','negative-trials','repetition','multilingual'}

def _json(root,name):return json.loads(read_record(unlinked(root,name)))

def production_input(case,data):
    """Deliberate production projection; evaluator receipts never cross this boundary."""
    data=Path(data).absolute();identifier(case.get('id'),'Case ID')
    files={}
    for name in case.get('materials',[]):
        if not isinstance(name,str) or not name.startswith('production/'+case['id']+'/'):raise ValueError('Production path outside selected case')
        raw=read_bytes(unlinked(data,name))
        expected=case.get('file_sha256',{}).get(name)
        if not expected or sha(raw)!=expected:raise ValueError('Production input hash changed')
        files[name.split('/',2)[2]]=raw.decode('utf-8-sig')
    project_name=case.get('project','').split('/',2)[-1]
    if project_name not in files:raise ValueError('Explicit production project is missing')
    project=validate_project(json.loads(files[project_name]))
    if set(files)!={project_name,*[m['path'] for m in project['materials']]}:raise ValueError('Undeclared production/evaluator files are forbidden')
    if project['question']!=case.get('question'):raise ValueError('Frozen question changed')
    return {'schema':1,'id':case['id'],'family':case['family'],'question':case['question'],'project_file':project_name,
            'project':project,'files':files,'source_ids':list(case.get('source_ids',[])),'synthetic':True}

def load_dataset(data):
    data=Path(data).absolute();suite=_json(data,'cases.json');corpus=_json(data,'corpus.json');licenses=_json(data,'sources/licenses.json')
    if suite.get('schema')!=1 or corpus.get('schema')!=1 or licenses.get('schema')!=1:raise ValueError('Unknown research benchmark schema')
    cases=suite.get('cases')
    if not isinstance(cases,list) or len(cases)!=12 or {c.get('family') for c in cases}!=FAMILIES:raise ValueError('Expected 12 cases in six declared families')
    if len({c['id'] for c in cases})!=len(cases):raise ValueError('Duplicate research cases')
    sources={s['id']:s for s in corpus['sources']}
    if len(sources)!=len(corpus['sources']):raise ValueError('Duplicate frozen sources')
    proof={r['source_id']:r for r in licenses['records']};extended=[]
    hashes={n:sha(read_record(unlinked(data,n))) for n in ('cases.json','corpus.json','sources/licenses.json')}
    for sid,source in sources.items():
        if source.get('snapshot_scope')!='licensed_fulltext_excerpt':continue
        filename=source.get('excerpt_file','')
        if filename not in ('sources/methods_excerpt.txt','sources/limitations_excerpt.txt'):raise ValueError('Unsupported full-text snapshot path')
        raw=read_bytes(unlinked(data,filename));record=proof.get(sid,{})
        if (sha(raw)!=source.get('excerpt_sha256') or raw.decode().strip()!=source.get('extended') or source.get('license')!='CC-BY-4.0'
                or record.get('license')!='CC-BY-4.0' or record.get('proof_url')!='https://aclanthology.org/faq/copyright/'
                or not re.fullmatch('[a-f0-9]{64}',record.get('proof_snapshot_sha256',''))):raise ValueError('Unverified licensed full-text fixture')
        hashes[filename]=sha(raw);extended.append(sid)
    if len(extended)!=2:raise ValueError('Two licensed full-text source excerpts are required')
    # Retain the existing authentic abstract snapshots byte-for-byte as values.
    v1=Path(__file__).resolve().parents[1]/'labs/data/corpus.json'
    for source in json.loads(v1.read_text(encoding='utf8'))['sources']:
        if sources.get(source['id'])!=source:raise ValueError('Original frozen source snapshot changed')
    for case in cases:
        view=production_input(case,data)
        if set(view['source_ids'])-sources.keys() or set(case.get('tracks',[]))-set(TRACKS):raise ValueError('Unknown source/track eligibility')
        gold_name='gold/'+case['id']+'.json'
        if case.get('gold')!=gold_name:raise ValueError('Evaluator receipt path changed')
        gold=_json(data,gold_name)
        if gold.get('case_id')!=case['id'] or gold.get('visibility')!='EVALUATOR_ONLY':raise ValueError('Invalid evaluator-only receipt')
        hashes[gold_name]=sha(read_record(unlinked(data,gold_name)))
        hashes.update(case['file_sha256'])
    identity={'schema':1,'dataset':'LabsResearchBench','files':hashes};identity['sha256']=sha(identity)
    return suite,sources,identity

def _write(path,value):
    from core.workspace import atomic_write
    atomic_write(path,canonical(value))

def run_case(case,data,output,*,track,engine,variant,repeat_id,limits,model,judge_model=None,live=False,should_stop=None,runtime_manifest=None):
    started=time.monotonic()
    if track not in TRACKS:raise ValueError('Unknown research benchmark track')
    if track not in ('ingestion','results-validation') and not live:raise ValueError('Production tracks require explicit live authorization before key access or job setup')
    from core.research_engines import ENGINES,CAPS
    from core.model_policy import require_free_model
    from core import crew_research as C,research_results as R,research_sharing as S
    if engine not in ENGINES or variant not in ('labs','single-pass') or (engine!='labs' and variant!='labs'):raise ValueError('Unsupported research engine/variant')
    if type(repeat_id) is not int or not 1<=repeat_id<=1000:raise ValueError('Explicit finite repeat ID required')
    if set(limits)!=set(CAPS) or any(type(limits[k]) is not int or not 1<=limits[k]<=v for k,v in CAPS.items()):raise ValueError('Invalid finite benchmark limits')
    require_free_model(model,vision=engine=='paper_orchestra_adapted')
    if judge_model:require_free_model(judge_model)
    suite,sources,dataset_identity=load_dataset(data)
    frozen=next((c for c in suite['cases'] if c['id']==case.get('id')),None)
    if frozen is None or frozen!=case or track not in case['tracks']:raise ValueError('Changed/unknown frozen case or track')
    view=production_input(case,data);source_bank={sid:sources[sid] for sid in view['source_ids']}
    from benchmarks.labs.provenance import generation_identity
    generation=generation_identity(Path(__file__).resolve().parents[2],Path(__file__),{'model':model,'requests':limits['requests'],'max_tokens':limits['tokens'],'step_seconds':limits['step_seconds'],'minutes':limits['seconds']/60})
    attempt='attempt-'+uuid4().hex;root=unlinked(Path(output).absolute(),case['id']+'/repeat-'+str(repeat_id)+'/'+attempt)
    workspace=root/'workspace';workspace.mkdir(parents=True)
    for name,text in view['files'].items():
        path=unlinked(workspace,name);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,encoding='utf8',newline='')
    manifest={'schema':1,'case_id':case['id'],'family':case['family'],'repeat_id':repeat_id,'attempt_id':attempt,'engine':engine,'variant':variant,'track':track,
        'created_utc':datetime.now(timezone.utc).isoformat(),'dataset_sha256':dataset_identity['sha256'],'production_input_sha256':sha(view),
        'source_sha256':sha(source_bank),'generation':generation,'generation_sha256':sha(generation),'limits':copy.deepcopy(limits),'synthetic':True,'target_words':3000}
    manifest['sha256']=sha(manifest);_write(root/'manifest.json',manifest)
    try:inventory,registry=C.prepare_bundle(view['project'],workspace,root/'inputs-snapshot')
    except Exception as exc:
        row={k:manifest[k] for k in ('schema','case_id','family','repeat_id','attempt_id','engine','variant','track')}
        row.update(manifest_sha256=manifest['sha256'],attempt_path=root.relative_to(Path(output).absolute()).as_posix(),execution_status='failed',completed=False,
                   software_fidelity=None,independent_quality=None,human_review=None,grading_usage=None,cost=None,error=type(exc).__name__,
                   production_usage={'max_tokens':limits['tokens'],'max_requests':limits['requests'],'requests':0,'usage_complete':True,'actual_tokens':0,'over_budget':False,'receipts':[]},
                   scope='Import failed before provider admission; fixture fidelity remains unassessed.')
        row['elapsed_seconds']=round(time.monotonic()-started,3)
        row['sha256']=sha(row);_write(root/'row.json',row);return row
    notes='\n'.join(v for n,v in view['files'].items() if n.endswith('.md'))
    findings=R.collection_findings(registry,notes,set(source_bank))
    row={'schema':1,'case_id':case['id'],'family':case['family'],'repeat_id':repeat_id,'attempt_id':attempt,'engine':engine,'variant':variant,'track':track,
        'manifest_sha256':manifest['sha256'],'attempt_path':root.relative_to(Path(output).absolute()).as_posix(),'execution_status':'not_started','completed':False,
        'software_fidelity':None,'independent_quality':None,'human_review':None,'grading_usage':None,'cost':None,
        'production_usage':{'max_tokens':limits['tokens'],'max_requests':limits['requests'],'requests':0,'usage_complete':True,'actual_tokens':0,'over_budget':False,'receipts':[]},
        'findings':findings['issues'],'registry_sha256':registry['sha256'],'scope':'Synthetic integration fixture; no acceptance or scientific quality claim.'}
    _write(root/'registry.json',registry);_write(root/'collection_findings.json',findings)
    if track in ('ingestion','results-validation'):row['execution_status']='validated' if findings['passed'] else 'detected_invalid'
    elif not findings['passed']:row['execution_status']='rejected_input'
    else:
        from core import storage
        from core.orchestra_jobs import make_orchestra_request
        from core.research_engines import run_engine
        from core.venue_profiles import resolve_profile
        # These approvals are explicitly attributed synthetic fixture records,
        # never inferred approvals for an arbitrary user's project.
        ids=[r['id'] for r in registry['observations']]
        approval=R.approve_registry(registry,ids,reviewer='Synthetic fixture operator',approved_at='2026-11-21T00:00:00Z',inventory_sha256=inventory['sha256'])
        grants=S.empty_store()
        ancestry=[sha(view['project']),*[sha(r) for r in R.selected_rows(registry,ids)],*[sha(t) for t in approval['trial_context']]]
        ancestry += [m['sha256'] for m in inventory['materials'] if m['role']=='idea']
        for h in dict.fromkeys(ancestry):grants=S.grant(grants,{'id':h,'kind':'synthetic_fixture','sha256':h},'provider','openrouter',reviewer='Synthetic fixture operator',granted_at='2026-11-21T00:00:00Z',allow_run_derivations=True)
        _write(workspace/'research_approval.json',approval);_write(workspace/'research_sharing.json',grants)
        full={**inventory,'contents':{m['sha256']:read_bytes(unlinked(root/'inputs-snapshot',m['snapshot'])).decode('utf-8-sig') for m in inventory['materials'] if m['role']!='figure'}}
        request=make_orchestra_request(view['project'],full,registry,approval,list(source_bank.values()),resolve_profile(view['project'].get('venue_profile') or 'generic'),model=model,reflection_model=model,limits=limits,grants=grants)
        request.update(engine=engine,variant=variant,track=track,execution_consent=True,project_file=view['project_file'],runtime_manifest=runtime_manifest)
        # Persist only allowlisted input/binding references, never provider keys.
        _write(root/'production_projection.json',view)
        key=storage.get_api_key()
        stop=should_stop or (lambda:False)
        grading_started=False
        try:
            if not key:raise ValueError('Explicit live run requires the configured OpenRouter key')
            result=run_engine(request,api_key=key,should_stop=stop,workspace_base=workspace,output=root/'engine-run')
            row.update(execution_status=result['execution_status'],completed=result['execution_status']=='complete',production_usage=result.get('production_usage') or {'usage_complete':False,'actual_tokens':None},engine_result='engine-run/engine_result.json')
            if not row['completed'] and result.get('error'):
                row['error']=str(result['error']).replace(key,'[redacted]')[:500]
            if track=='conference-export' and row['completed']:
                from core import crew_latex as L,research_export as E
                if engine!='labs':
                    row['conference_export']={'status':'engine_owned_latex','publication_ready':False}
                else:
                    report=read_record(unlinked(root/'engine-run',result['document']['path'])).decode('utf8')
                    source=root/'conference-source';L.export_project(report,list(source_bank.values()),source,template='cvpr',figure_base=root/'engine-run')
                    validation=E.compile_draft(source,resolve_profile('cvpr-2027-review'),(runtime_manifest or {}).get('image_digest',''))
                    _write(root/'conference_validation.json',validation);row['conference_export']={'status':validation['status'],'publication_ready':False}
                    if validation['status']!='compiled':row.update(completed=False,execution_status='unavailable' if validation['status']=='unavailable' else 'failed')
            if judge_model and row['completed']:
                grading_started=True
                from core.crew import Crew
                from core.run_budget import RunBudget
                from benchmarks.labs.benchmark import assess,judging_limits
                from benchmarks.labs.judge_context import build as judge_context
                judge_limits=judging_limits(argparse.Namespace(step_seconds=limits['step_seconds']))
                judge=Crew(view['question'],key,out_dir=root/'grading'/('assessment-'+uuid4().hex),workspace_base=workspace,project_file=view['project_file'],research_mode=view['project']['mode'],run_experiments=False,long_run=True,power_step_timeout=judge_limits['step_seconds'],max_requests=judge_limits['requests'],max_run_seconds=judge_limits['minutes']*60,role_models={'benchmark_judge':[judge_model]},production_budget=RunBudget(judge_limits['tokens'],judge_limits['requests'],time.monotonic()+judge_limits['minutes']*60))
                judge._prepare_workspace_inputs()
                grading_case={'question':view['question'],'materials':'Explicit synthetic supplied observations and frozen source scope.'}
                grading_refs=result['source_map']
                grading_sources={p['id']:source_bank[p['id']] for p in grading_refs}
                judge.workflow_context=judge_context(root,grading_case,'engine-run',
                    'pipeline' if view['project']['mode']=='new_experiment' else 'writing')
                row.update(grading_limits=judge_limits,grading_task=grading_case,
                           grading_workflow_context=judge.workflow_context,
                           grading_sources=list(grading_sources.values()))
                document=read_record(unlinked(root/'engine-run',result['document']['path'])).decode('utf8')
                if result['document']['format']=='latex':
                    from core.research_documents import extract_pdf_review
                    review=extract_pdf_review(unlinked(root/'engine-run',result['review_pdf']['path']));document=review['text']
                    row['grading_input']={'representation':'pdf_extracted','text_sha256':review['text_sha256'],'document_sha256':review['document_sha256'],'coverage':review['coverage']}
                else:row['grading_input']={'representation':'markdown','text_sha256':sha(document.encode('utf8')),'document_sha256':result['document']['sha256']}
                row['independent_quality']=assess(judge,grading_case,document,grading_refs,grading_sources)
                row['grading_usage']=judge.production_budget.snapshot()
                actual_models=result.get('actual_models')
                actual_model_ids={m.get('model') if isinstance(m,dict) else m for m in actual_models} if isinstance(actual_models,list) else set()
                row['judge_uses_distinct_model']=judge_model not in actual_model_ids if actual_model_ids and None not in actual_model_ids else None
                row['grading_evidence_bank']=str((judge.dir/'evidence_bank.json').relative_to(root).as_posix())
                row['judge_model']=judge_model
        except Exception as exc:
            if grading_started:
                row.update(independent_quality=None,judge_error=type(exc).__name__)
                if 'judge' in locals():row['grading_usage']=judge.production_budget.snapshot()
            else:row.update(execution_status='interrupted' if stop() else 'failed',completed=False,error=type(exc).__name__)
    # Gold is first opened only by this evaluator, after the production boundary.
    gold=_json(Path(data),case['gold']);actual={r['id']:r['value'] for r in registry['observations']}
    checks=[sid in actual and actual[sid]==value for sid,value in gold['exact_values'].items()]
    observed={i['code'] for i in findings['issues']}
    if track!='ingestion':checks += [code in observed for code in gold['expected_codes']]
    row['software_fidelity']={'passed':all(checks),'checks':len(checks),'passed_checks':sum(checks),'scope':'Exact fixture numbers and specified deterministic corruption checks only.'}
    row['elapsed_seconds']=round(time.monotonic()-started,3)
    row['sha256']=sha(row);_write(root/'row.json',row)
    return row

def resume_case(attempt,*,data=DATA,live=False,should_stop=None):
    if not live:raise ValueError('Resume requires explicit live authorization')
    from benchmarks.labs.provenance import generation_identity
    from core import crew_state as CS,storage
    root=Path(attempt).absolute();manifest=_json(root,'manifest.json');prior=_json(root,'row.json')
    if manifest.get('sha256')!=sha({k:v for k,v in manifest.items() if k!='sha256'}) or prior.get('sha256')!=sha({k:v for k,v in prior.items() if k!='sha256'}):raise ValueError('Changed attempt manifest/row')
    if prior.get('manifest_sha256')!=manifest['sha256'] or prior.get('completed') or manifest['engine']!='labs':raise ValueError('Only incomplete native attempts can resume; engine changes require a fresh attempt')
    suite,sources,identity=load_dataset(data);case=next(c for c in suite['cases'] if c['id']==manifest['case_id'])
    view=production_input(case,data);limits=manifest['limits'];config=manifest['generation']['production_config']
    current=generation_identity(Path(__file__).resolve().parents[2],Path(__file__),config)
    if current!=manifest['generation'] or sha(current)!=manifest['generation_sha256'] or identity['sha256']!=manifest['dataset_sha256'] or sha(view)!=manifest['production_input_sha256']:raise ValueError('Generation or frozen input changed; start a new attempt')
    elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(manifest['created_utc'])).total_seconds()
    remaining=int(limits['seconds']-max(0,elapsed))
    if remaining<=0:raise ValueError('Original production deadline exhausted; resume cannot reset it')
    run=root/'engine-run'
    # Real production checkpoint verification checks inputs, current approvals,
    # grants and usage before a credential is read or a provider can be called.
    crew=CS.resume(run,'',allow_run=False,should_stop=should_stop or (lambda:False))
    key=storage.get_api_key()
    if not key:raise ValueError('Resume requires the configured OpenRouter key')
    crew.api_key=key;crew.max_run_seconds=remaining
    if crew.production_budget is None:raise ValueError('Saved production budget missing')
    crew.production_budget.deadline=time.monotonic()+remaining
    from core.research_resources import frozen_search
    source_bank={sid:sources[sid] for sid in view['source_ids']};crew.paper_search=frozen_search(source_bank);crew.frozen_corpus=True
    crew.paper_fulltext=lambda aid:next((s.get('extended','') for s in source_bank.values() if aid in (s['id'],s.get('arxiv_id'))),'')
    stamp='resume-'+uuid4().hex;_write(root/'history'/stamp/'prior_row.json',prior)
    summary=crew.run(max_revise=0);status=summary.get('execution_status')
    row={**prior,'execution_status':'complete' if status=='complete' else 'interrupted' if status in ('stopped','timeout') else 'failed',
         'completed':status=='complete' and bool(crew.report),'production_usage':crew.production_budget.snapshot(),'independent_quality':None,'human_review':None,'resumed_from_sha256':prior['sha256']}
    saved=_json(run,'engine_result.json')
    report=unlinked(run,'08_report.md');document=({'format':'markdown','path':'08_report.md','sha256':sha(read_record(report))} if report.is_file() else None)
    saved.update(execution_status=row['execution_status'],document=document,production_usage=row['production_usage'],actual_models=sorted(crew.models_used))
    _write(run/'engine_result.json',saved)
    row['sha256']=sha({k:v for k,v in row.items() if k!='sha256'});_write(root/'history'/stamp/'row.json',row);_write(root/'row.json',row)
    return row

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='command',required=True)
    validate=commands.add_parser('validate');validate.add_argument('--data',type=Path,default=DATA)
    report=commands.add_parser('report');report.add_argument('--data',type=Path,default=DATA);report.add_argument('--output',required=True,type=Path);report.add_argument('--case',action='append',required=True)
    report.add_argument('--track',action='append',choices=TRACKS);report.add_argument('--engine',action='append',choices=('labs','paper_orchestra_adapted'));report.add_argument('--variant',action='append',choices=('labs','single-pass'));report.add_argument('--repeat-id',type=int,action='append')
    report.add_argument('--human-review',action='append',nargs=3,default=[],metavar=('JOURNAL','PACKET','PAIR_ID'))
    run=commands.add_parser('run');run.add_argument('--data',type=Path,default=DATA);run.add_argument('--output',required=True,type=Path)
    run.add_argument('--case',required=True,action='append');run.add_argument('--track',choices=TRACKS,required=True)
    run.add_argument('--engine',choices=('labs','paper_orchestra_adapted'),default='labs');run.add_argument('--variant',choices=('labs','single-pass'),default='labs')
    run.add_argument('--repeat-id',type=int,default=1);run.add_argument('--model',default='nvidia/nemotron-3.5-super-vl:free');run.add_argument('--judge-model')
    run.add_argument('--tokens',type=int,default=100000);run.add_argument('--requests',type=int,default=80);run.add_argument('--step-seconds',type=int,default=90);run.add_argument('--seconds',type=int,default=900)
    run.add_argument('--live',action='store_true');run.add_argument('--runtime-manifest',type=Path)
    resume=commands.add_parser('resume');resume.add_argument('attempt',type=Path);resume.add_argument('--data',type=Path,default=DATA);resume.add_argument('--live',action='store_true')
    packet=commands.add_parser('packet');packet.add_argument('comparison',type=Path)
    decision=commands.add_parser('review');decision.add_argument('packet',type=Path);decision.add_argument('--store',type=Path,required=True);decision.add_argument('--case',required=True)
    decision.add_argument('--decision',choices=('A','tie','B'),required=True);decision.add_argument('--reviewer',required=True);decision.add_argument('--notes',default='');decision.add_argument('--decided-at')
    export=commands.add_parser('export-review');export.add_argument('packet',type=Path);export.add_argument('--output',type=Path,required=True);export.add_argument('--grants',type=Path,required=True);export.add_argument('--recipient',required=True)
    note=commands.add_parser('review-note');note.add_argument('run',type=Path);note.add_argument('--store',type=Path,required=True);note.add_argument('--case',required=True);note.add_argument('--reviewer',required=True);note.add_argument('--notes',required=True);note.add_argument('--decided-at')
    args=parser.parse_args(argv)
    if args.command=='validate':
        suite,sources,identity=load_dataset(args.data);print(json.dumps({'cases':len(suite['cases']),'families':len(FAMILIES),'sources':len(sources),'dataset_sha256':identity['sha256'],'provider_requests':0}));return 0
    if args.command=='run':
        if args.track not in ('ingestion','results-validation') and not args.live:parser.error('Production tracks require --live; no requests were sent')
        suite,_,_=load_dataset(args.data);selected=[c for c in suite['cases'] if c['id'] in args.case]
        if set(args.case)-{c['id'] for c in selected}:parser.error('Unknown case selection')
        runtime=json.loads(read_record(args.runtime_manifest)) if args.runtime_manifest else None
        rows=[run_case(c,args.data,args.output,track=args.track,engine=args.engine,variant=args.variant,repeat_id=args.repeat_id,
            limits={'tokens':args.tokens,'requests':args.requests,'step_seconds':args.step_seconds,'seconds':args.seconds},model=args.model,judge_model=args.judge_model,live=args.live,runtime_manifest=runtime) for c in selected]
        current_rows=rows
        from benchmarks.research.report import summarize,write_report,collect_rows
        rows=collect_rows(args.output)
        conditions=[{**c,'selected_tracks':[args.track],'selected_engines':[args.engine],'selected_variants':[args.variant],'selected_repeats':[args.repeat_id]} for c in selected]
        summary=summarize(rows,conditions);write_report(args.output,summary,rows);print(json.dumps(summary))
        # Preserve the report even when generation fails, but never let a shell
        # or CI interpret report creation as a successful requested manuscript.
        passed=all((r.get('software_fidelity') or {}).get('passed') is True for r in current_rows)
        if args.track not in ('ingestion','results-validation'):
            passed=passed and all(r.get('completed') is True for r in current_rows)
        return 0 if passed else 1
    if args.command=='report':
        from benchmarks.research.report import summarize,write_report,collect_rows
        suite,_,_=load_dataset(args.data);selected=[c for c in suite['cases'] if c['id'] in args.case]
        if set(args.case)-{c['id'] for c in selected}:parser.error('Unknown case selection')
        if args.repeat_id and any(not 1<=i<=1000 for i in args.repeat_id):parser.error('Finite repeat IDs required')
        selected=[{**c,'selected_tracks':args.track,'selected_engines':args.engine,'selected_variants':args.variant,'selected_repeats':args.repeat_id} for c in selected]
        rows=collect_rows(args.output);summary=summarize(rows,selected,human_pairs=args.human_review);write_report(args.output,summary,rows);print(json.dumps(summary));return 0
    if args.command=='resume':print(json.dumps(resume_case(args.attempt,data=args.data,live=args.live)));return 0
    if args.command=='packet':
        from core.research_reviews import freeze_packet
        print(json.dumps(freeze_packet(args.comparison)));return 0
    if args.command=='review':
        from core.research_reviews import append_decision
        print(json.dumps(append_decision(args.store,args.packet,args.case,args.decision,reviewer=args.reviewer,notes=args.notes,decided_at=args.decided_at or datetime.now(timezone.utc).isoformat())));return 0
    if args.command=='review-note':
        from core.research_reviews import append_partial_note
        print(json.dumps(append_partial_note(args.store,args.run,args.case,reviewer=args.reviewer,notes=args.notes,decided_at=args.decided_at or datetime.now(timezone.utc).isoformat())));return 0
    if args.command=='export-review':
        from core.research_reviews import export_review
        loader=lambda:json.loads(read_record(unlinked(args.grants.absolute().parent,args.grants.name)))
        print(json.dumps(export_review(args.packet,args.output,grants=loader(),recipient=args.recipient,current_grants=loader)));return 0
if __name__=='__main__':
    from core.profile_lock import run_cli_with_lock
    _read_only = not (len(sys.argv) > 1 and sys.argv[1] in {'run', 'resume'})
    raise SystemExit(run_cli_with_lock(main, read_only=_read_only))
