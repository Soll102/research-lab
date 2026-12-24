"""Bounded read-only projection of research manifests, never prompt/log ingestion."""
from __future__ import annotations
import json
from pathlib import Path
from .research_project import read_bytes,unlinked,sha
from .run_record import validate_manifest
from .run_summary import SUMMARY_VERSION, read_run_summary

MAX_JSON=2*1024*1024


def _matches_span(text, span, expected):
    if not isinstance(span, dict) or not isinstance(text, str) or not expected:
        return False
    start, end = span.get("start"), span.get("end")
    return (type(start) is int and type(end) is int and 0 <= start < end <= len(text)
            and text[start:end] == expected)


def _verified_quote(row, sources):
    source = sources.get(row.get("source_id"))
    if (not source or row.get("quote_found") is not True or not source.get("sha256")
            or row.get("source_sha256") != source["sha256"]
            or any(row.get(k) != source.get(k) for k in ("kind", "source_ref", "paper_idx") if k in row)
            or not _matches_span(source.get("text"), row.get("quote_span"), row.get("quote"))):
        raise ValueError("A quotation changed or cannot be verified. Refresh the evidence review.")
    span = row["quote_span"]
    ref = source.get("source_ref") or source["id"]
    scope = source.get("text_scope") or source.get("kind") or "unknown"
    header = f"{ref} · {scope.replace('_', ' ')} · characters {span['start'] + 1}–{span['end']}"
    if source.get("kind") == "imported_observation" and row["quote"] == source["text"]:
        observation = json.loads(row["quote"])
        if (not isinstance(observation, dict) or ref != "M:" + str(observation.get("id"))
                or observation.get("origin") != "user_reported"):
            raise ValueError("Observation identity cannot be verified.")
        value = observation.get("value")
        unit = observation.get("unit") or ""
        label = f"{observation.get('metric')} = {value} {unit}" if value is not None else "No reported value"
        header += f"\nUser-reported · {observation.get('method')} · {label}"
    return header + "\n" + row["quote"]


def _claim_context(report, span):
    """Bound the context and map Python offsets to UTF-16 positions for QTextCursor."""
    start, end = span["start"], span["end"]
    left = max(0, start - 220)
    context = report[left:end + 220]
    offsets = [len(report[left:i].encode("utf-16-le")) // 2 for i in (start, end)]
    return context, offsets


def claim_review(run, version, report):
    """Return bounded excerpts, never source bodies, for the exact selected draft."""
    from .crew_claim_batch import review_status, review_summary
    from .crew_protocol import digest
    name = {"original": "08_report.md", "revised": "08_report_polished.md"}[version]
    current = read_bytes(unlinked(Path(run), name)).decode("utf8").replace("\r\n", "\n").replace("\r", "\n")
    if current != report:
        raise ValueError("The selected draft changed. Reopen the saved run.")
    audit = read_json(run, "08d_article_audit.json")
    summary = review_summary(audit, report)
    if not summary:
        raise ValueError("No matching claim assessment for this draft version.")
    ledger = read_json(run, "evidence_ledger.json") or {}
    sources, seen = {}, set()
    for source in ledger.get("sources", []):
        if not isinstance(source, dict) or not isinstance(source.get("id"), str):
            continue
        sid = source["id"]
        if sid in seen:
            sources.pop(sid, None)
            continue
        seen.add(sid)
        if sid and isinstance(source.get("text"), str) and digest(source["text"]) == source.get("sha256"):
            sources[sid] = source
    unresolved = set(audit.get("unresolved", []))
    rows = []
    for claim in audit["claims"]:
        span = claim.get("claim_span")
        if (not _matches_span(report, span, claim.get("claim"))
                or (claim["claim_ref"].startswith("D") and
                    claim["claim_ref"] != f"D{span['start']}:{span['end']}")):
            rows.append({"status": "Unverified", "line": "?", "claim": claim.get("claim") or "",
                         "reason": "The saved location does not match this statement.", "quotes": []})
            continue
        status = review_status(claim, unresolved)
        evidence = claim.get("evidence", [claim])
        reason = claim.get("evidence_binding_issue") or claim.get("entailment_issue") or ""
        try:
            if not isinstance(evidence, list) or not all(isinstance(item, dict) for item in evidence):
                raise ValueError("Invalid evidence list.")
            quotes = [_verified_quote(item, sources) for item in evidence if item.get("quote_found")]
            if status in ("Supported", "Contradicted") and (not quotes or len(quotes) != len(evidence)):
                raise ValueError("Missing quotation for a saved assessment.")
        except (ValueError, TypeError):
            status, reason, quotes = "Unverified", "Source or quotation changed. Reassess this claim.", []
        if quotes and any(q.get("status") == "calculation_only" for q in
                          (claim.get("quantity_grounding") or {}).get("quantities", [])):
            reason = "Calculated value. Only the operands come from the sources. " + str(reason)
        line = report.count("\n", 0, span["start"]) + 1
        rows.append({"status": status, "line": line, "claim": claim["claim"],
                     "reason": str(reason), "quotes": quotes, "context": _claim_context(report, span)})
    stale = sum(row["status"] == "Unverified" for row in rows)
    if stale:
        summary = f"{stale} of {len(rows)} statements could not be verified. Saved totals withheld."
    return {"summary": summary, "rows": rows}

def read_json(root,name):
    path=unlinked(Path(root).absolute(),name)
    if not path.exists():return None
    if not path.is_file() or path.stat().st_size>MAX_JSON:raise ValueError('Manifest size/type limit: '+name)
    value=json.loads(read_bytes(path).decode('utf-8-sig'),parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    if not isinstance(value,dict) or type(value.get('schema',1)) is not int or value.get('schema',1)!=1:raise ValueError('Unknown manifest schema: '+name)
    if name == 'run.json':
        validate_manifest(value)
    elif name in ('engine_result.json', 'readiness.json', '10_usage.json'):
        version = value.get('summary_version', SUMMARY_VERSION)
        if type(version) is not int or version != SUMMARY_VERSION:raise ValueError('Unknown summary version: '+name)
    if 'sha256' in value and value['sha256']!=sha({k:v for k,v in value.items() if k!='sha256'}):raise ValueError('Changed manifest hash: '+name)
    for key in {'research/inventory.json':('materials',),'research/registry.json':('observations',),'engine_result.json':('source_map',)}.get(name,()):
        if key in value and (not isinstance(value[key],list) or any(not isinstance(x,dict) for x in value[key])):raise ValueError('Malformed manifest collection: '+name)
    return value

def read_quality(run,*,should_stop=None):
    run=Path(run).absolute();unlinked(run.parent,run.name)
    if should_stop and should_stop():raise InterruptedError('Review inspection stopped')
    if (run/'row.json').exists():
        raise ValueError('Benchmark folders require the development desktop. Select a saved research run instead.')
    out={'schema':1,'mode':None,'quality':{'materials':'unknown','measurements':'unknown','venue':'rules_unverified','human':'not_reviewed'},
         'coverage':{'independent_quality':None,'judged':0,'findings_detected':None,'findings_checked':None,'findings_unresolved':None},
         'document':None,'findings':[],'errors':[]}
    records = {}
    invalid_primary = False
    for name in ('run.json','engine_result.json','readiness.json','research/project.json','research/inventory.json','research/registry.json','research/approval.json','research/venue.json','research/numeric_findings.json','research/collection_findings.json','08g_article_review.json','10_usage.json'):
        if should_stop and should_stop():raise InterruptedError('Review inspection stopped')
        try:records[name]=read_json(run,name)
        except (ValueError, OSError, TypeError, RecursionError) as exc:
            out['errors'].append(str(exc))
            records[name] = None
            if name == 'run.json':
                invalid_primary = True
    engine = records.get('engine_result.json') or {}
    native = records.get('run.json') or {}
    if invalid_primary and not engine:
        # A rejected primary record cannot be reconstructed from stale projections.
        records['readiness.json'] = records['10_usage.json'] = None
    ready = records.get('readiness.json') or engine.get('readiness') or (records.get('run.json') or {}).get('readiness')
    report_hash = native.get('report_sha256') or (ready.get('report_sha256') if isinstance(ready, dict) else None)
    project=records.get('research/project.json') or {};out['mode']=project.get('mode')
    stale_document = bool(not engine and native.get('has_report') and report_hash
                          and not (run / '08_report.md').is_file())
    if stale_document:
        out['errors'].append('Missing committed manuscript: 08_report.md')
    document=engine.get('document') or ({'format':'markdown','path':'08_report.md','sha256':report_hash} if (run/'08_report.md').exists() else None)
    if document:
        try:
            if not isinstance(document,dict):raise ValueError('Invalid manuscript record')
            if document.get('format') not in ('markdown','latex') or Path(document.get('path','')).suffix not in ('.md','.tex'):raise ValueError('Unsupported manuscript representation')
            p=unlinked(run,document['path'])
            if p.stat().st_size>MAX_JSON:raise ValueError('Manuscript size limit')
            data=read_bytes(p);actual=sha(data)
            if document.get('sha256') and document['sha256']!=actual:raise ValueError('Stale manuscript identity')
            out['document']={**document,'sha256':actual,'binding':'verified' if document.get('sha256') else 'unbound_legacy'}
        except (ValueError,OSError,KeyError,TypeError) as exc:out['errors'].append(str(exc));stale_document=True
    pdf=engine.get('review_pdf')
    if pdf:
        try:
            if not isinstance(pdf,dict) or pdf.get('validation')!='fresh_verified':raise ValueError('Unverified review PDF')
            path=unlinked(run,pdf['path'])
            if path.suffix.lower()!='.pdf' or path.stat().st_size>32*1024*1024 or sha(path.read_bytes())!=pdf.get('sha256'):raise ValueError('Stale review PDF identity')
            out['review_pdf']={**pdf,'binding':'verified'}
        except (ValueError,OSError,KeyError,TypeError) as exc:out['errors'].append(str(exc));stale_document=True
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
    if should_stop and should_stop():raise InterruptedError('Review inspection stopped')
    summary = read_run_summary(records, document_sha256=(out['document'] or {}).get('sha256'),
                               stale_document=stale_document, validation_failed=bool(out['errors']))
    projection = summary.to_dict()
    out['errors'].extend(projection.pop('errors'))
    out.update(projection)
    out['quality']['manuscript'] = summary.readiness.state
    # Keep the Quality API; budget slots (including unsent reservations) are separate.
    out['usage'].update(requests=summary.usage.confirmed_http_attempts, cost=None)
    # Internal article reviews are not independent judgments or human decisions.
    out['internal_review_present']=bool(records.get('08g_article_review.json'))
    out['findings']=out['findings'][:2000]
    return out

def finding_target(run,finding):
    try:
        run=Path(run).absolute()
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
