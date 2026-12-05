"""Verified native ablations and explicitly descriptive, blinded review packets."""
from __future__ import annotations

from pathlib import Path

from .provenance import preflight_run, read_json


def resource_match(left_usage: dict, right_usage: dict) -> dict:
    def valid(u):
        return (isinstance(u, dict) and u.get('usage_complete') is True and u.get('over_budget') is False
                and type(u.get('max_tokens')) is int and u['max_tokens'] > 0
                and type(u.get('actual_tokens')) is int and 0 <= u['actual_tokens'] <= u['max_tokens'])
    known = valid(left_usage) and valid(right_usage)
    caps = known and left_usage['max_tokens'] == right_usage['max_tokens']
    positive = known and min(left_usage['actual_tokens'], right_usage['actual_tokens']) > 0
    difference = (abs(left_usage['actual_tokens'] - right_usage['actual_tokens']) /
                  max(left_usage['actual_tokens'], right_usage['actual_tokens'])) if positive else None
    return {'equal_production_token_budget': bool(caps),
            'actual_token_matched': bool(positive and difference <= .05),
            'actual_relative_difference': difference,
            'usage_complete': bool(known), 'actual_match_tolerance': .05}


def compare_runs(left: Path, right: Path, output: Path, *, profile='controlled_ablation',
                 representation='source_text',should_stop=None) -> dict:
    def stop():
        if should_stop and should_stop():raise InterruptedError('Comparison stopped; partial artifacts retained')
    stop()
    from . import benchmark as B
    if profile == 'matched_engine_study':
        if representation!='pdf':raise ValueError('Release 4 matched engine study requires common PDF review')
        from core.research_documents import compare_engine_runs
        return compare_engine_runs(left,right,output,should_stop=should_stop)
    if profile not in ('controlled_ablation', 'descriptive') or representation != 'source_text':
        raise ValueError('Unsupported comparison profile or representation')
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise ValueError('Use a new output folder; existing output and human decisions are never overwritten')
    a = preflight_run(left, allow_legacy=profile == 'descriptive')
    b = preflight_run(right, allow_legacy=profile == 'descriptive')
    ma, mb = a['manifest'], b['manifest']
    mismatch = []
    for key in ('dataset', 'track', 'case_ids'):
        if ma.get(key) != mb.get(key):
            mismatch.append(key)
    if not a['_preflight']['generation_verified'] or not b['_preflight']['generation_verified']:
        mismatch.append('legacy_generation')
    elif ma['generation_sha256'] != mb['generation_sha256']:
        mismatch.append('generation')
    if ma.get('production_config', ma.get('config')) != mb.get('production_config', mb.get('config')):
        mismatch.append('production_config')
    if ma.get('variant') not in ('labs', 'single-pass') or mb.get('variant') not in ('labs', 'single-pass'):
        mismatch.append('external_engine')
    by_a, by_b = {r['id']: r for r in a['cases']}, {r['id']: r for r in b['cases']}
    selected = list(dict.fromkeys(ma['case_ids'] + mb['case_ids']))
    for sid in selected:
        stop()
        x, y = by_a.get(sid), by_b.get(sid)
        if x is None or y is None:
            continue
        if ma['track'] == mb['track'] == 'writing' and x['papers_sha256'] != y['papers_sha256']:
            mismatch.append('registry:' + sid)
        qx, qy = (r['metrics'].get('independent_quality') for r in (x, y))
        if qx is not None and qy is not None:
            protocol_x = (qx.get('rubric_version'), x.get('judge_provenance', {}).get('model', ma.get('config', {}).get('judge_model')),
                          qx.get('assessment_protocol'))
            protocol_y = (qy.get('rubric_version'), y.get('judge_provenance', {}).get('model', mb.get('config', {}).get('judge_model')),
                          qy.get('assessment_protocol'))
            if protocol_x != protocol_y:
                mismatch.append('review_protocol:' + sid)
    if mismatch and profile == 'controlled_ablation':
        raise ValueError('Incompatible controlled comparison: ' + ', '.join(mismatch))
    # All inputs are verified before creating any review or decision artifact.
    output.mkdir(parents=True, exist_ok=False)
    contexts = {}
    for run_root in (left, right):
        for case in B.dataset(Path(run_root) / 'inputs')[0]['cases']:
            contexts.setdefault(case['id'], {'question': case['question'], 'materials': case['materials']})
    families = sorted({s.removesuffix('-sparse').removesuffix('-dense') for s in selected})
    pairs = []
    for sid in selected:
        stop()
        x, y = by_a.get(sid), by_b.get(sid)
        pair = {'id': sid, 'status': 'pending_pair' if x is None or y is None else 'incomplete_pair', 'decision': None}
        if x is not None and y is not None:
            pair['resources'] = resource_match(x.get('production_usage', {}), y.get('production_usage', {}))
        if x is None or y is None or not (x['metrics']['completed'] and y['metrics']['completed']):
            pairs.append(pair)
            continue
        family = sid.removesuffix('-sparse').removesuffix('-dense')
        flip = (families.index(family) + int(sid.endswith('-dense'))) % 2
        order = (right, left) if flip else (left, right)
        for label, source_root in zip(('A', 'B'), order):
            base = Path(source_root) / 'cases' / sid
            B.write(output / 'review' / sid / f'{label}.md', (base / 'benchmark_report.md').read_text(encoding='utf8'))
            B.write(output / 'review' / sid / f'{label}.sources.json', read_json(Path(source_root), f'cases/{sid}/benchmark_papers.json'))
        B.write(output / 'review' / sid / 'context.json', contexts[sid])
        B.write(output / 'private' / f'{sid}.json', {'A': str(Path(order[0]).absolute()), 'B': str(Path(order[1]).absolute())})
        pair.update(status='ready', rubric=list(B.AXES), notes='Read both drafts and numbered sources; choose A, tie, or B.')
        pairs.append(pair)
    B.write(output / 'review/rubric.json', {'version': B.RUBRIC_VERSION, 'axes': list(B.AXES),
                                          'representation': representation, 'extractor': None})
    B.write(output / 'review/decisions.json', {'pairs': pairs, 'scope': 'Blank human decisions; missing reviews imply no win rate.'})
    result = {'schema': 1, 'profile': profile, 'representation': representation, 'extractor': None,
              'controlled_ablation_verified': profile == 'controlled_ablation' and not mismatch,
              'matched_engine_study_verified': False,
              'writing_strategy_only_verified': profile == 'controlled_ablation' and not mismatch and ma['track'] == 'writing',
              'mismatch_codes': mismatch, 'pairs': pairs,
              'missing_judgments': sum(r['metrics'].get('independent_quality') is None for r in a['cases'] + b['cases']),
              'scope': 'Blinding is imperfect: prose and length may reveal strategy. No acceptance probability or win rate is inferred.'}
    B.write(output / 'private/generation.json', {'left': ma, 'right': mb})
    from core.research_project import sha
    stop()
    result['sha256']=sha(result)
    B.write(output / 'comparison.json', result)
    if any(pair['status']=='ready' for pair in pairs):
        from core.research_reviews import freeze_packet
        freeze_packet(output,should_stop=should_stop)
    B.write(output / 'REPORT.md', '# Benchmark comparison\n\nProfile: ' + profile + '\n\n'
            + ('Required conditions verified.' if result['controlled_ablation_verified'] else 'Descriptive only; no controlled comparison certification.')
            + '\n\nMismatches: ' + (', '.join(mismatch) or 'None') + '\n\n' + result['scope'] + '\n')
    return result
