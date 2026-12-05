"""Bounded read-only projection of research manifests, never prompt/log ingestion."""
from __future__ import annotations
import json
from pathlib import Path
from .research_project import unlinked,sha

MAX_JSON=2*1024*1024

def read_json(root,name):
    path=unlinked(Path(root).absolute(),name)
    if not path.exists():return None
    if not path.is_file() or path.stat().st_size>MAX_JSON:raise ValueError('Manifest size/type limit: '+name)
    value=json.loads(path.read_text(encoding='utf-8-sig'),parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    if not isinstance(value,dict) or type(value.get('schema',1)) is not int or value.get('schema',1)!=1:raise ValueError('Unknown manifest schema: '+name)
    if 'sha256' in value and value['sha256']!=sha({k:v for k,v in value.items() if k!='sha256'}):raise ValueError('Changed manifest hash: '+name)
    for key in {'research/inventory.json':('materials',),'research/registry.json':('observations',),'engine_result.json':('source_map',)}.get(name,()):
        if key in value and (not isinstance(value[key],list) or any(not isinstance(x,dict) for x in value[key])):raise ValueError('Malformed manifest collection: '+name)
    return value

def read_quality(run,*,should_stop=None):
    run=Path(run).absolute();unlinked(run.parent,run.name)
    if should_stop and should_stop():raise InterruptedError('Review inspection stopped')
    if (run/'row.json').exists():return _benchmark_quality(run,should_stop)
    out={'schema':1,'engine':'labs','mode':None,'quality':{'materials':'unknown','measurements':'unknown','manuscript':'needs_review','venue':'rules_unverified','human':'not_reviewed'},
         'coverage':{'independent_quality':None,'judged':0,'findings_detected':None,'findings_checked':None,'findings_unresolved':None},
         'usage':{'actual_tokens':None,'usage_complete':False,'requests':None,'cost':None},'document':None,'findings':[],'errors':[],'publication_ready':False}
    records={}
    for name in ('run.json','engine_result.json','readiness.json','research/project.json','research/inventory.json','research/registry.json','research/approval.json','research/venue.json','research/numeric_findings.json','research/collection_findings.json','08g_article_review.json','10_usage.json'):
        if should_stop and should_stop():raise InterruptedError('Review inspection stopped')
        try:records[name]=read_json(run,name)
        except (ValueError,OSError,TypeError) as exc:out['errors'].append(str(exc));records[name]=None
    engine=records.get('engine_result.json') or {};native=records.get('run.json') or {};ready=records.get('readiness.json') or {}
    if engine.get('engine') in ('labs','paper_orchestra_adapted'):out['engine']=engine['engine']
    elif engine:out['engine']='unknown';out['errors'].append('Unknown research engine')
    project=records.get('research/project.json') or {};out['mode']=project.get('mode')
    status=engine.get('execution_status',native.get('status','empty'))
    out['execution_status']=status
    out['quality']['manuscript']=ready.get('state') if ready.get('state') in ('reviewed_draft','needs_review') else ('interrupted' if status in ('interrupted','cancelled','stopped') else status if status in ('failed','unavailable','permission_denied') else 'needs_review')
    document=engine.get('document') or ({'format':'markdown','path':'08_report.md','sha256':ready.get('report_sha256')} if (run/'08_report.md').exists() else None)
    if document:
        try:
            if not isinstance(document,dict):raise ValueError('Invalid manuscript record')
            if document.get('format') not in ('markdown','latex') or Path(document.get('path','')).suffix not in ('.md','.tex'):raise ValueError('Unsupported manuscript representation')
            p=unlinked(run,document['path'])
            if p.stat().st_size>MAX_JSON:raise ValueError('Manuscript size limit')
            data=p.read_bytes();actual=sha(data)
            if document.get('sha256') and document['sha256']!=actual:raise ValueError('Stale manuscript identity')
            out['document']={**document,'sha256':actual,'binding':'verified' if document.get('sha256') else 'unbound_legacy'}
        except (ValueError,OSError,KeyError,TypeError) as exc:out['errors'].append(str(exc));out['quality']['manuscript']='stale'
    pdf=engine.get('review_pdf')
    if pdf:
        try:
            if not isinstance(pdf,dict) or pdf.get('validation')!='fresh_verified':raise ValueError('Unverified review PDF')
            path=unlinked(run,pdf['path'])
            if path.suffix.lower()!='.pdf' or path.stat().st_size>32*1024*1024 or sha(path.read_bytes())!=pdf.get('sha256'):raise ValueError('Stale review PDF identity')
            out['review_pdf']={**pdf,'binding':'verified'}
        except (ValueError,OSError,KeyError,TypeError) as exc:out['errors'].append(str(exc));out['quality']['manuscript']='stale'
    def issues(record,label):
        value=(record or {}).get('issues',[])
        if not isinstance(value,list) or any(not isinstance(x,dict) for x in value):out['errors'].append('Malformed findings: '+label);return []
        return value[:2000]
    registry=records.get('research/registry.json');approval=records.get('research/approval.json');inventory=records.get('research/inventory.json')
    if registry:
        out['findings']+=issues(registry,'registry')
        try:
            from .research_results import verify_approval
            if not inventory or not approval:raise ValueError('Missing observation approval/inventory')
            verify_approval(registry,approval,inventory['sha256'])
            # Verify actual frozen bytes as well as JSON identities.
            for material in inventory['materials']:
                if should_stop and should_stop():raise InterruptedError('Review inspection stopped')
                path=unlinked(run,material['snapshot'])
                if path.stat().st_size!=material['bytes'] or sha(path.read_bytes())!=material['sha256']:raise ValueError('Stale frozen material bytes')
            out['quality'].update(materials='snapshot_verified',measurements='approved_user_reported')
        except (ValueError,OSError,KeyError,TypeError) as exc:out['errors'].append(str(exc));out['quality']['measurements']='needs_review'
    numeric=records.get('research/numeric_findings.json') or {}
    if numeric and (not out['document'] or numeric.get('report_sha256')!=out['document']['sha256'] or not registry or numeric.get('registry_sha256')!=registry.get('sha256')):
        out['errors'].append('Numeric findings are unbound or stale');numeric={}
    out['findings']+=issues(numeric,'numeric')
    out['findings']+=issues(records.get('research/collection_findings.json'),'collection')
    for src,target in [('detected','findings_detected'),('checked','findings_checked'),('unresolved','findings_unresolved')]:
        count=numeric.get(src)
        if type(count) is int and count>=0:out['coverage'][target]=count
        elif count is not None:out['errors'].append('Invalid finding coverage count')
    venue=records.get('research/venue.json')
    if venue:
        try:
            from .venue_profiles import resolve_profile
            if venue!=resolve_profile(venue['id']):raise ValueError('Stale venue profile')
            out['quality']['venue']=venue['rules_status']
        except (ValueError,KeyError) as exc:out['errors'].append(str(exc))
    usage=engine.get('production_usage') or (records.get('10_usage.json') or {}).get('production_budget') or {}
    if not isinstance(usage,dict):out['errors'].append('Invalid usage record');usage={}
    if usage.get('usage_complete') is True and type(usage.get('actual_tokens')) is int and usage['actual_tokens']>=0:
        out['usage'].update(actual_tokens=usage['actual_tokens'],usage_complete=True,requests=usage.get('requests'))
    # Internal article reviews are not independent judgments or human decisions.
    out['internal_review_present']=bool(records.get('08g_article_review.json'))
    if out['errors'] and out['quality']['manuscript']=='reviewed_draft':out['quality']['manuscript']='needs_review'
    out['findings']=out['findings'][:2000]
    return out

def _benchmark_quality(root,should_stop):
    """Expose a saved benchmark assessment only after revalidating its anchors."""
    try:
        row=read_json(root,'row.json');manifest=read_json(root,'manifest.json')
        if not row or not row.get('sha256') or not manifest or not manifest.get('sha256') or row.get('manifest_sha256')!=manifest['sha256']:raise ValueError('Missing current benchmark/engine binding')
        if row.get('engine_result') is None and row.get('independent_quality') is None and row.get('execution_status') in ('validated','detected_invalid','rejected_input'):
            out=read_quality(root/'inputs-snapshot',should_stop=should_stop);out['execution_status']=row['execution_status']
            out['benchmark']={k:row.get(k) for k in ('case_id','family','track','variant','repeat_id','completed','software_fidelity')}
            out['quality']['measurements']='not_human_approved'
            findings=row.get('findings',[])
            if not isinstance(findings,list) or any(not isinstance(f,dict) for f in findings):raise ValueError('Malformed benchmark findings')
            out['findings']=findings[:2000];out['document']=None
            usage=row.get('production_usage') or {}
            if usage.get('usage_complete') is True and type(usage.get('actual_tokens')) is int and usage['actual_tokens']>=0:
                out['usage'].update(actual_tokens=usage['actual_tokens'],requests=usage.get('requests'),usage_complete=True)
            return out
        if row.get('engine_result')!='engine-run/engine_result.json':raise ValueError('Unknown benchmark engine location')
        engine=read_json(root/'engine-run','engine_result.json')
        if not engine or engine.get('engine')!=row.get('engine') or engine.get('execution_status')!=row.get('execution_status'):raise ValueError('Stale benchmark engine binding')
        out=read_quality(root/'engine-run',should_stop=should_stop)
        out['benchmark']={k:row.get(k) for k in ('case_id','family','track','variant','repeat_id','completed','software_fidelity')}
        quality=row.get('independent_quality')
        if quality:
            from benchmarks.labs.benchmark import evidence_bank,judge_result,RUBRIC_VERSION,digest,assessment_protocol
            from .research_documents import extract_pdf_review
            source_map=engine.get('source_map',[]);sources={s['id']:s for s in source_map}
            document=out.get('document');grading=row.get('grading_input') or {}
            if not document or document.get('binding')!='verified' or out['quality']['manuscript']=='stale':raise ValueError('Stale assessed manuscript')
            if grading.get('representation')=='pdf_extracted':
                pdf=out.get('review_pdf') or {};review=extract_pdf_review(unlinked(root/'engine-run',pdf['path']),should_stop=should_stop)
                text=review['text'];expected_document=review['document_sha256']
            else:
                if grading.get('representation')!='markdown' or document['format']!='markdown':raise ValueError('Unsupported assessment representation')
                path=unlinked(root/'engine-run',document['path']);text=path.read_bytes().decode('utf8');expected_document=document['sha256']
            if grading.get('document_sha256')!=expected_document or grading.get('text_sha256')!=sha(text.encode('utf8')):raise ValueError('Stale grading input')
            from benchmarks.labs.judge_context import validate as validate_context
            context=validate_context(row.get('grading_workflow_context'))
            # Verify captured bytes without parsing writer prompts into the dashboard.
            for binding in context['bindings']:
                path=unlinked(root,binding.get('path') or binding['request_path'])
                if path.stat().st_size>32*1024*1024 or sha(path.read_bytes())!=binding.get('sha256',binding.get('request_sha256')):
                    raise ValueError('Changed grading workflow input')
            task=row.get('grading_task')
            if not isinstance(task,dict) or not isinstance(task.get('question'),str) or not isinstance(task.get('materials'),str):raise ValueError('Missing grading task binding')
            originals=row.get('grading_sources')
            if not isinstance(originals,list) or any(not isinstance(s,dict) for s in originals) or [s.get('id') for s in originals]!=[s['id'] for s in source_map]:raise ValueError('Changed grading source order/identity')
            from .crew_metadata import normalize
            # Engine metadata may add a redundant year; source text/scope and
            # canonical bibliographic identities must still match frozen inputs.
            for original,current in zip(originals,source_map):
                a,b=normalize(original),normalize(current)
                if any(a.get(k)!=b.get(k) for k in ('id','title','authors','published','url','arxiv_id','abstract','extended','snapshot_scope')):
                    raise ValueError('Changed frozen grading source')
            sources={s['id']:s for s in originals}
            materials=engine.get('approved_materials') or {};expected_bank=evidence_bank(text,sources,materials.get('observations',[])+materials.get('trial_context',[]),context,task)
            saved_bank=read_json(root,row['grading_evidence_bank'])
            if saved_bank!=expected_bank:raise ValueError('Changed assessment evidence bank')
            validated=judge_result(json.dumps(quality),text,sources,expected_bank)
            if (type(quality.get('rubric_version')) is not int or quality['rubric_version']!=RUBRIC_VERSION
                    or quality.get('total')!=validated['total'] or quality.get('report_sha256')!=validated['report_sha256']
                    or quality.get('papers_sha256')!=digest(json.dumps(source_map,sort_keys=True,ensure_ascii=False))
                    or quality.get('assessment_protocol')!=assessment_protocol(row.get('judge_model'))):raise ValueError('Changed assessment score/report/protocol binding')
            out['coverage'].update(independent_quality=quality,judged=1)
        return out
    except (ValueError,OSError,KeyError,TypeError,AttributeError) as exc:
        out=read_quality(root/'engine-run',should_stop=should_stop) if (root/'engine-run').is_dir() else read_quality(root/'inputs-snapshot',should_stop=should_stop)
        out['errors'].append('Benchmark assessment unavailable: '+str(exc));return out

def finding_target(run,finding):
    try:
        run=Path(run).absolute()
        if (run/'row.json').is_file():
            row=read_json(run,'row.json')
            if not row.get('sha256') or row.get('engine_result')!='engine-run/engine_result.json':raise ValueError('Unbound benchmark source')
            run=unlinked(run,'engine-run')
        if not isinstance(finding,dict):raise ValueError('Invalid finding')
        oid=finding.get('observation_id')
        if oid:
            registry=read_json(run,'research/registry.json') or {};inventory=read_json(run,'research/inventory.json') or {}
            row=next(r for r in registry.get('observations',[]) if r.get('id')==oid)
            binding=row['binding'];material=next(m for m in inventory.get('materials',[]) if m['id']==binding['material_id'])
            path=unlinked(run,material['snapshot'])
            if not registry.get('sha256') or not inventory.get('sha256') or path.stat().st_size>MAX_JSON:raise ValueError('Unbound or oversized finding material')
            if sha(path.read_bytes())!=binding['sha256'] or binding['sha256']!=material['sha256']:raise ValueError('Stale finding material')
            return {'status':'resolved','path':str(path),'location':binding['location'],'observation_id':oid}
        sid=finding.get('source_id')
        if sid:
            p=unlinked(run,'01_papers.json')
            if not p.is_file():
                record=read_json(run,'engine_result.json') or {};papers=record.get('source_map',[])
                i=next(i for i,paper in enumerate(papers) if paper.get('id')==sid)
                return {'status':'resolved','path':str(unlinked(run,'engine_result.json')),'location':{'json_pointer':f'/source_map/{i}'},'source_id':sid}
            if p.stat().st_size>MAX_JSON:raise ValueError('Source registry too large')
            papers=json.loads(p.read_text(encoding='utf8'))
            if not isinstance(papers,list):raise ValueError('Malformed source registry')
            i=next(i for i,paper in enumerate(papers) if isinstance(paper,dict) and paper.get('id')==sid)
            return {'status':'resolved','path':str(p),'location':{'json_pointer':f'/{i}'},'source_id':sid}
    except (ValueError,OSError,KeyError,TypeError,StopIteration,AttributeError):pass
    return {'status':'unresolved','reason':'No exact current observation/source anchor is available.'}

def read_comparison(path):
    path=Path(path).absolute();record=read_json(path.parent,path.name)
    if not record or record.get('profile') not in ('controlled_ablation','matched_engine_study','descriptive'):raise ValueError('Unsupported comparison manifest')
    if not isinstance(record.get('mismatch_codes',[]),list) or any(not isinstance(x,str) for x in record.get('mismatch_codes',[])):raise ValueError('Malformed comparison mismatch codes')
    if any(k in record and type(record[k]) is not bool for k in ('controlled_ablation_verified','matched_engine_study_verified','actual_token_matched')):raise ValueError('Malformed comparison verification flags')
    if 'sha256' not in record:
        record={**record,'controlled_ablation_verified':False,'matched_engine_study_verified':False,'mismatch_codes':list(record.get('mismatch_codes',[]))+['unbound_comparison_manifest']}
    if record.get('mismatch_codes'):
        record={**record,'controlled_ablation_verified':False,'matched_engine_study_verified':False}
    return record
