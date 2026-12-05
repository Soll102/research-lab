"""Failure-aware development summaries. Repetitions are never independent projects."""
from __future__ import annotations
from collections import Counter,defaultdict
from datetime import datetime,timezone
from itertools import product,combinations
import json
import math
from pathlib import Path
from uuid import uuid4
from core.research_project import sha,canonical,unlinked,read_record

SCOPE=('Synthetic development fixtures test software integration and specified numeric checks. '
       'They do not establish scientific validity, publication readiness, or engine superiority. '
       'Repeated attempts and variants are not independent research projects.')

def collect_rows(root):
    """Keep every attempt, and every immutable pre-resume outcome, exactly once."""
    root=Path(root).absolute();unlinked(root.parent,root.name)
    rows=[];seen=set()
    for manifest_path in sorted(root.glob('*/repeat-*/attempt-*/manifest.json')):
        unlinked(root,manifest_path.relative_to(root).as_posix());path=unlinked(manifest_path.parent,'row.json')
        manifest=json.loads(read_record(manifest_path))
        if manifest.get('sha256')!=sha({k:v for k,v in manifest.items() if k!='sha256'}):raise ValueError('Changed attempt manifest')
        if not path.exists():
            row={k:manifest.get(k) for k in ('schema','case_id','family','repeat_id','attempt_id','engine','variant','track')}
            row.update(manifest_sha256=manifest['sha256'],execution_status='interrupted',completed=False,production_usage={'usage_complete':False,'actual_tokens':None},
                       software_fidelity=None,independent_quality=None,scope='Manifest-only attempt; final outcome and actual usage are unknown.')
            row['sha256']=sha(row);rows.append(row);continue
        versions=sorted(path.parent.glob('history/resume-*/prior_row.json'))+[path]
        for version in versions:
            unlinked(root,version.relative_to(root).as_posix());row=json.loads(read_record(version))
            if (row.get('schema')!=1 or row.get('sha256')!=sha({k:v for k,v in row.items() if k!='sha256'})
                    or row.get('manifest_sha256')!=manifest['sha256']
                    or any(row.get(k)!=manifest.get(k) for k in ('case_id','family','attempt_id','repeat_id','engine','track','variant'))):raise ValueError('Changed benchmark row binding')
            if row['sha256'] not in seen:rows.append(row);seen.add(row['sha256'])
    return rows

def _slot(row):return (row.get('case_id'),row.get('track'),row.get('engine','labs'),row.get('variant','labs'),row.get('repeat_id',1))

def summarize(rows,selected,*,human_pairs=()):
    """human_pairs accepts (journal directory, packet directory, pair ID) tuples.

    Only current hash-verified journal events count; absent events remain missing.
    The rate is blinded A preference among non-ties, never an engine win rate.
    """
    from benchmarks.labs.comparison import resource_match
    from benchmarks.labs.benchmark import RUBRIC_VERSION
    chosen={c['id']:c for c in selected};rows=[r for r in rows if r.get('case_id') in chosen]
    expected=set()
    for cid,c in chosen.items():
        observed=[r for r in rows if r['case_id']==cid]
        tracks=c.get('selected_tracks') or sorted({r.get('track') for r in observed if r.get('track')}) or ['unselected']
        engines=c.get('selected_engines') or sorted({r.get('engine','labs') for r in observed}) or ['labs']
        variants=c.get('selected_variants') or sorted({r.get('variant','labs') for r in observed}) or ['labs']
        repeats=c.get('selected_repeats') or sorted({r.get('repeat_id',1) for r in observed}) or [1]
        expected.update((cid,*values) for values in product(tracks,engines,variants,repeats) if values[1]=='labs' or values[2]=='labs')
    slots=defaultdict(list)
    for row in rows:slots[_slot(row)].append(row)
    expected.update(slots)
    def coverage(keys):
        rr=[r for key in keys for r in slots[key]]
        return {'expected_slots':len(keys),'observed_slots':sum(bool(slots[k]) for k in keys),
                'missing_slots':sum(not slots[k] for k in keys),'completed_slots':sum(any(r.get('completed') is True for r in slots[k]) for k in keys),
                'attempts':len(rr),'failed_attempts':sum(r.get('execution_status')=='failed' for r in rr),
                'interrupted_attempts':sum(r.get('execution_status') in ('interrupted','stopped','cancelled') for r in rr),
                'deterministically_rejected_attempts':sum(r.get('execution_status') in ('detected_invalid','rejected_input') for r in rr)}
    counts=coverage(expected);counts.update(selected_cases=len(chosen),missing_cases=sum(not any(r['case_id']==c for r in rows) for c in chosen),
        fresh_attempts=len({(r.get('case_id'),r.get('attempt_id')) for r in rows}),saved_outcomes=len(rows))
    # Resume ledger totals are cumulative: charge the maximum known total once
    # per original attempt, while retaining all outcomes in failure coverage.
    attempts=defaultdict(list)
    for row in rows:attempts[(row['case_id'],row.get('attempt_id'))].append(row)
    def usage(field):
        values=[];requests=[];unknown=0;unknown_requests=0
        for versions in attempts.values():
            us=[r.get(field) for r in versions]
            if any(not isinstance(u,dict) or type(u.get('requests')) is not int or u['requests']<0 for u in us):unknown_requests+=1
            else:requests.append(max(u['requests'] for u in us))
            if any(not isinstance(u,dict) or u.get('usage_complete') is not True or type(u.get('actual_tokens')) is not int or u['actual_tokens']<0 for u in us):unknown+=1
            else:values.append(max(u['actual_tokens'] for u in us))
        return {'actual_tokens':sum(values) if values and not unknown else None,'known_tokens_subtotal':sum(values),'unknown_attempts':unknown,
                'requests':sum(requests) if requests and not unknown_requests else None,'cost':None,'usage_complete':bool(values) and not unknown}
    latest={k:v[-1] for k,v in slots.items() if v};groups=defaultdict(list)
    for key,row in latest.items():groups[(key[0],key[1],key[4])].append(row)
    pairs=[]
    for (cid,track,repeat),group in groups.items():
        for a,b in combinations(group,2):pairs.append({'case_id':cid,'track':track,'repeat_id':repeat,
            'left':{'engine':a.get('engine','labs'),'variant':a['variant'],'attempt_id':a['attempt_id']},
            'right':{'engine':b.get('engine','labs'),'variant':b['variant'],'attempt_id':b['attempt_id']},
            **resource_match(a.get('production_usage',{}),b.get('production_usage',{}))})
    scores=[];distinct=0;score_groups={}
    for row in latest.values():
        q=row.get('independent_quality')
        if isinstance(q,dict) and type(q.get('rubric_version')) is int and q['rubric_version'] in (3,RUBRIC_VERSION) and type(q.get('total')) in (int,float) and math.isfinite(q['total']) and 0<=q['total']<=100:
            scores.append(q['total']);distinct+=row.get('judge_uses_distinct_model') is True
            identity={'rubric_version':q['rubric_version'],'assessment_protocol_sha256':sha(q['assessment_protocol']) if isinstance(q.get('assessment_protocol'),dict) else None,'model':row.get('judge_model')}
            group=score_groups.setdefault(sha(identity),{**identity,'scores':[]});group['scores'].append(q['total'])
    score_groups=[{**{k:v for k,v in group.items() if k!='scores'},'judged_slots':len(group['scores']),
                   'mean_score':sum(group['scores'])/len(group['scores'])} for group in score_groups.values()]
    human_pairs=list(human_pairs);decisions={};review_errors=[];pair_votes=defaultdict(dict)
    from core.research_reviews import read_packet,review_history
    for journal,packet,pair_id in human_pairs:
        try:
            bound=read_packet(packet);pair=next(p for p in bound['pairs'] if p['id']==pair_id)
            history=review_history(journal,pair_id)
            current=[e for e in history if e['packet_sha256']==bound['sha256'] and e['documents']==pair['documents']]
            if current:
                pair_key=(bound['sha256'],pair_id)
                for event in current:pair_votes[pair_key][event['reviewer']]=event['decision']
                for reviewer,choice in pair_votes[pair_key].items():decisions[(*pair_key,reviewer)]=choice
        except (ValueError,OSError,KeyError,StopIteration,TypeError):review_errors.append('Unbound/stale human review excluded')
    votes=Counter(decisions.values());non_ties=votes['A']+votes['B']
    fidelity=[r.get('software_fidelity') for r in rows]
    return {'schema':1,'scope':SCOPE,'coverage':counts,
        'families':{f:coverage({k for k in expected if chosen[k[0]]['family']==f}) for f in sorted({c['family'] for c in chosen.values()})},
        'tracks':{t:coverage({k for k in expected if k[1]==t}) for t in sorted({k[1] for k in expected})},
        'software_fidelity':{'assessed_outcomes':sum(isinstance(f,dict) for f in fidelity),'passed_outcomes':sum(isinstance(f,dict) and f.get('passed') is True for f in fidelity),'scope':'Specified deterministic fixture checks only; not manuscript quality.'},
        'model_judgment':{'judged_slots':len(scores),'missing_slots':len(expected)-len(scores),'distinct_model_slots':distinct,
            'mean_score':score_groups[0]['mean_score'] if len(score_groups)==1 else None,'score_groups':score_groups,
            'scope':'Fallible judgments grouped by rubric, protocol and model; no combined mean across incompatible groups. Separately metered, not human preference.'},
        'human_review':{'judged_pairs':len(pair_votes),'human_pair_votes':len(decisions),'disagreement_pairs':sum(len(set(v.values()))>1 for v in pair_votes.values()),
            'missing_pairs':max(0,len({tuple(map(str,p)) for p in human_pairs})-len(pair_votes)),
            'votes':dict(votes),'win_rate':votes['A']/non_ties if non_ties else None,'scope':'Latest vote per named human and exact pair; blinded A preference among non-ties. No engine mapping or inferred ties.','errors':review_errors},
        'usage':usage('production_usage'),'grading_usage':usage('grading_usage'),'resources':{'pairs':pairs,'actual_match_tolerance':.05,'equal_caps_imply_actual_match':False},'publication_ready':False}

def write_report(root,summary,rows):
    from core.workspace import atomic_write
    root=Path(root).absolute();unlinked(root.parent,root.name)
    record={**summary,'generated_utc':datetime.now(timezone.utc).isoformat(),'row_sha256':[r.get('sha256') for r in rows]};record['sha256']=sha(record)
    archive=unlinked(root,'reports/report-'+uuid4().hex+'.json');atomic_write(archive,canonical(record));atomic_write(root/'summary.json',canonical(record))
    c=summary['coverage'];u=summary['usage'];m=summary['model_judgment'];h=summary['human_review']
    known=lambda x:'unknown / unassessed' if x is None else str(x)
    lines=['# LabsResearchBench development report','',SCOPE,'',f"Selected projects: {c['selected_cases']}; missing projects: {c['missing_cases']}.",
        f"Expected slots: {c['expected_slots']}; completed slots: {c['completed_slots']}; missing slots: {c['missing_slots']}.",
        f"Saved outcomes: {c['saved_outcomes']}; fresh attempts: {c['fresh_attempts']}; failed outcomes: {c['failed_attempts']}; interrupted: {c['interrupted_attempts']}.",'',
        '| Declared family | Expected slots | Completed | Missing | Failed outcomes |','| --- | ---: | ---: | ---: | ---: |']
    for name,f in summary['families'].items():lines.append(f"| {name} | {f['expected_slots']} | {f['completed_slots']} | {f['missing_slots']} | {f['failed_attempts']} |")
    lines += ['',f"Production tokens: {known(u['actual_tokens'])}; known subtotal: {u['known_tokens_subtotal']}; requests: {known(u['requests'])}; money: unknown.",
        f"Model judgments: {m['judged_slots']}; missing slots: {m['missing_slots']}; mean: {known(m['mean_score'])}.",
        f"Explicit current human pairs: {h['judged_pairs']}; missing pairs: {h['missing_pairs']}; disagreement pairs: {h['disagreement_pairs']}; blinded A preference rate among non-ties: {known(h['win_rate'])}.",'',
        'Equal resource caps do not certify actual token matching. Pair-specific actual consumption and mismatch conditions are in summary.json.',
        'Every original attempt and pre-resume outcome remains on disk; cumulative production tokens are counted once per original attempt.','']
    atomic_write(root/'REPORT.md','\n'.join(lines).encode('utf8'));return record
