"""Exact imported measurements; validation is not independent collection proof."""
from __future__ import annotations

import copy
import json
from decimal import Decimal, InvalidOperation, localcontext
import re

from .research_project import identifier, sha

CONDITIONS = ('hardware', 'software', 'model', 'precision', 'batch_size', 'context_length', 'seed')
FIELDS = {'id', 'experiment_id', 'run_id', 'method', 'dataset', 'split', 'metric', 'value', 'unit',
          'direction', 'conditions', 'trial_status', 'reason', 'aggregation', 'binding', 'numerator', 'denominator'}


def decimal_value(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)) or not str(value).strip():
        raise ValueError('Expected an explicit finite decimal string or exact number')
    try: result = Decimal(value)
    except InvalidOperation as exc: raise ValueError('Invalid decimal value') from exc
    if not result.is_finite() or len(str(value)) > 256 or abs(result.adjusted()) > 10000:
        raise ValueError('Nonfinite or unbounded decimal value')
    return result


def is_raw_duration(row):
    """Only values that can be rendered literally with a valid observation ID."""
    return (isinstance(row, dict)
            and row.get("trial_status") == "succeeded" and row.get("aggregation") == "raw"
            and row.get("unit") in ("s", "ms", "us", "seconds", "milliseconds", "microseconds")
            and isinstance(row.get("id"), str) and len(row["id"]) <= 64
            and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", row["id"]) is not None
            and re.fullmatch(r"-?\d{1,48}(?:\.\d{1,48})?", str(row.get("value", ""))) is not None)


def difference_sentence(rows):
    """Render one descriptive subtraction from two comparable supplied durations."""
    if len(rows) != 2 or not all(is_raw_duration(row) for row in rows):
        return None
    left, right = rows
    if (left.get("id") == right.get("id") or left.get("run_id") == right.get("run_id")
            or any(left.get(k) != right.get(k) or not left.get(k)
                   for k in ("unit", "metric", "experiment_id", "dataset", "split", "conditions"))):
        return None
    with localcontext() as ctx:
        ctx.prec = 100
        delta = decimal_value(left["value"]) - decimal_value(right["value"])
    unit = left["unit"]
    return (f"The arithmetic difference is {left['value']} {unit} [observation:{left['id']}] "
            f"- {right['value']} {unit} [observation:{right['id']}] = {delta:f} {unit}.")


def is_difference(sentence):
    return ("[observation:" in sentence and "=" in sentence and
            (sentence.strip().lower().startswith("the arithmetic difference") or
             bool(re.search(r"\[observation:[^\]]+\]\s*[-−]", sentence))))


def check_difference(sentence, bank):
    """Return None for ordinary prose. Only the full equation may pass this check."""
    if not is_difference(sentence):
        return None
    refs = re.findall(r"\[observation:([a-z0-9-]+)\]", sentence)
    if len(refs) != 2 or any(ref not in bank for ref in refs):
        return False
    return sentence.strip() == difference_sentence([bank[ref] for ref in refs])


def issue(code, *, observation_id=None, material_id=None, severity='error', location=None, message=None):
    return {'code': code, 'severity': severity, 'observation_id': observation_id,
            'material_id': material_id, 'location': location, 'message': message or code.replace('_', ' ')}


def _normalize(source):
    if not isinstance(source, dict) or set(source) - FIELDS: raise ValueError('Unknown observation fields')
    row = copy.deepcopy(source)
    for key in ('id', 'experiment_id', 'run_id'): identifier(row.get(key), key)
    for key in ('method', 'dataset', 'split', 'metric'):
        if not isinstance(row.get(key), str) or not row[key].strip() or len(row[key]) > 1000:
            raise ValueError('Missing or invalid ' + key)
    if row.get('direction') not in ('higher', 'lower', 'none'): raise ValueError('Unknown direction')
    if row.get('trial_status') not in ('succeeded', 'failed', 'excluded'): raise ValueError('Unknown trial status')
    if row.get('aggregation') not in ('raw', 'mean', 'median', 'count_ratio'): raise ValueError('Unknown aggregation')
    if row.get('trial_status') != 'succeeded' and (not isinstance(row.get('reason'), str) or not row['reason'].strip()):
        raise ValueError('Failed/excluded trials require a reason')
    if row.get('reason') is not None and (not isinstance(row['reason'], str) or len(row['reason']) > 4000):
        raise ValueError('Invalid trial reason')
    if row.get('value') is None:
        if row['trial_status'] == 'succeeded': raise ValueError('Succeeded observation requires a value')
    else: row['value'] = str(decimal_value(row['value']))
    if row.get('unit') is not None and (not isinstance(row['unit'], str) or len(row['unit']) > 80):
        raise ValueError('Invalid unit')
    conditions = row.get('conditions', {})
    if not isinstance(conditions, dict) or set(conditions) - set(CONDITIONS): raise ValueError('Invalid conditions')
    row['conditions'] = {key: conditions.get(key) for key in CONDITIONS}
    for key, val in row['conditions'].items():
        if val is None: continue
        if key in ('batch_size', 'context_length', 'seed'):
            n = decimal_value(val)
            if n != n.to_integral_value() or n < 0: raise ValueError('Invalid integer condition')
            row['conditions'][key] = int(n)
        elif not isinstance(val, str) or len(val) > 1000: raise ValueError('Invalid text condition')
    binding = row.get('binding')
    if (not isinstance(binding, dict) or set(binding) != {'material_id', 'sha256', 'location'}
            or not isinstance(binding['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', binding['sha256'])
            or not isinstance(binding['location'], dict) or not binding['location']):
        raise ValueError('Missing exact material binding')
    identifier(binding['material_id'], 'Material binding')
    row['origin'] = 'user_reported'
    return row


def validate_registry(observations: list[dict]) -> dict:
    rows, issues, seen, trials = [], [], set(), set()
    if not isinstance(observations, list) or len(observations) > 1000:
        issues.append(issue('observation_limit'))
    else:
        for source in observations:
            sid = source.get('id') if isinstance(source, dict) else None
            if not isinstance(sid,str): sid=None
            try: row = _normalize(source)
            except (ValueError, TypeError) as exc:
                issues.append(issue('invalid_observation', observation_id=sid, message=str(exc)))
                continue
            def add(code, severity='error'):
                issues.append(issue(code, observation_id=row['id'], material_id=row['binding']['material_id'],
                                    location=row['binding']['location'], severity=severity))
            if row['id'] in seen: add('duplicate_id')
            seen.add(row['id'])
            if not row.get('unit'): add('missing_units', 'warning')
            if any(row['conditions'][key] is None for key in CONDITIONS): add('missing_conditions', 'warning')
            trial = (row['experiment_id'], row['method'], row['dataset'], row['split'], row['metric'],
                     row['run_id'], row['conditions']['seed'])
            if trial in trials: add('duplicate_trial', 'warning')
            trials.add(trial)
            if row['aggregation'] in ('mean', 'median'): add('uncertainty_unestablished', 'warning')
            if row['aggregation'] == 'count_ratio':
                try:
                    k, n = (decimal_value(row.get(key)) for key in ('numerator', 'denominator'))
                    if any(v != v.to_integral_value() for v in (k,n)) or k < 0 or n < k:
                        raise ValueError('Invalid counts')
                    row['numerator'], row['denominator'] = int(k), int(n)
                    if n == 0: add('undefined_ratio')
                    elif row.get('unit') != 'percent': add('ratio_units')
                    elif row.get('value') is not None:
                        with localcontext() as context:
                            context.prec = 300
                            if abs(decimal_value(row['value']) - 100 * k / n) > Decimal('0.01'): add('ratio_mismatch')
                except (ValueError, InvalidOperation):
                    add('invalid_counts')
                    row.pop('numerator', None); row.pop('denominator', None)
            rows.append(row)
    result = {'schema': 1, 'observations': rows, 'issues': issues}
    result['sha256'] = sha(result)
    return result


def verify_registry(registry):
    if not isinstance(registry, dict) or registry.get('sha256') != sha({k:v for k,v in registry.items() if k != 'sha256'}):
        raise ValueError('Registry hash mismatch')
    # Revalidate rather than trusting caller-rewritten issue flags.
    source = [{k:v for k,v in row.items() if k != 'origin'} for row in registry['observations']]
    fresh = validate_registry(source)
    if any(i['severity'] == 'error' for i in registry['issues'] + fresh['issues']):
        raise ValueError('Blocking registry corruption or numeric issues')
    if fresh['observations'] != registry['observations']: raise ValueError('Noncanonical registry')


def selected_rows(registry, selected_ids):
    verify_registry(registry)
    if not isinstance(selected_ids, list) or len(set(selected_ids)) != len(selected_ids): raise ValueError('Invalid selection')
    bank = {r['id']:r for r in registry['observations']}
    if set(selected_ids) - bank.keys(): raise ValueError('Unknown observation selection')
    return [bank[sid] for sid in selected_ids]


def render_observations(registry: dict, selected_ids: list[str]) -> str:
    rows = selected_rows(registry, selected_ids)
    def cell(value): return 'unknown' if value is None else str(value).replace('|', '\\|').replace('\n', ' ')
    fixed = [r['binding']['location'].get('fixed_regression') for r in rows]
    fixed = [r for r in fixed if isinstance(r, dict)]
    lines = ['Imported results - origin: user_reported; collection and repetition independence are not independently established.', '']
    if fixed:
        lines += ['Fixed-regression receipt and numeric replay checked; historical execution is not attested.',
                  'Values are held-out measurements for the listed run and target; '
                  'no uncertainty, significance, causation or generalization is inferred.', '',
                  '| Run ID | Feature → target | Seed | Train / held-out rows | Metrics SHA-256 |',
                  '|---|---|---|---|---|']
        for record in {r['job_id']:r for r in fixed}.values():
            fields = [record['job_id'], record['feature'] + ' → ' + record['target'], record['seed'],
                      f"{record['train_rows']} / {record['test_rows']}", record['metrics_sha256']]
            lines.append('| ' + ' | '.join(cell(v) for v in fields) + ' |')
        lines.append('')
    header = '| ID | Method | Dataset / split | Metric | Value | Unit | Status | Reason | Reported conditions |'
    divider = '|---|---|---|---|---|---|---|---|---|'
    lines += [header, divider]
    for row in rows:
        values = [row['id'], row['method'], row['dataset'] + ' / ' + row['split'], row['metric'],
                  row['value'], row.get('unit'), row['trial_status'], row.get('reason'),
                  json.dumps(row['conditions'],ensure_ascii=False,sort_keys=True)]
        lines.append('| ' + ' | '.join(cell(v) for v in values) + ' |')
    return '\n'.join(lines)


TRIAL_GROUP_FIELDS = ('experiment_id', 'dataset', 'split', 'metric')


def trial_group(row):
    return tuple(row[field] for field in TRIAL_GROUP_FIELDS)


def trial_context(registry, selected_ids):
    selected = selected_rows(registry, selected_ids)
    groups = sorted({trial_group(row) for row in selected})
    contexts = []
    for group in groups:
        supplied = [r for r in registry['observations'] if trial_group(r) == group]
        context = {'group':dict(zip(TRIAL_GROUP_FIELDS,group)),
                   'scope':'Supplied snapshots only; completeness of original experiments is unverified.',
                   'selected_ids':[r['id'] for r in selected if trial_group(r) == group],
                   'trials':[{'id':r['id'],'run_id':r['run_id'],'status':r['trial_status'],
                              'reason':r.get('reason')} for r in supplied]}
        for status in ('succeeded','failed','excluded'):
            context[status + '_ids'] = [r['id'] for r in supplied if r['trial_status'] == status]
        context['supplied_count'] = len(supplied)
        contexts.append(context)
    return contexts


def attribution(reviewer, timestamp):
    from datetime import datetime
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 200:
        raise ValueError('A named human reviewer is required')
    try:
        when = datetime.fromisoformat(timestamp.replace('Z','+00:00'))
        if when.tzinfo is None: raise ValueError('Timezone is required')
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError('An explicit ISO timestamp with timezone is required') from exc


def approve_registry(registry: dict, selected_ids: list[str], *, reviewer: str,
                     approved_at: str, inventory_sha256: str) -> dict:
    attribution(reviewer, approved_at)
    if not isinstance(inventory_sha256,str) or not re.fullmatch('[a-f0-9]{64}',inventory_sha256):
        raise ValueError('Exact inventory hash is required')
    if not selected_ids: raise ValueError('Select observations explicitly')
    contexts = trial_context(registry, selected_ids)
    result = {'schema':1,'registry_sha256':registry['sha256'],'inventory_sha256':inventory_sha256,
              'selected_ids':list(selected_ids),'reviewer':reviewer,'approved_at':approved_at,
              'trial_context':contexts,'collection_validity':'not_independently_established'}
    result['sha256'] = sha(result)
    return result


def verify_approval(registry, approval, inventory_sha256):
    if not isinstance(approval,dict): raise ValueError('Explicit observation approval is required')
    expected = approve_registry(registry, approval.get('selected_ids'), reviewer=approval.get('reviewer'),
               approved_at=approval.get('approved_at'), inventory_sha256=inventory_sha256)
    if expected != approval: raise ValueError('Stale or changed research approval')


def collection_findings(registry,notes='',source_ids=None):
    """Deterministic cross-record/provisional-note checks; not semantic proof."""
    findings=list(registry.get('issues',[]));groups={}
    for row in registry.get('observations',[]):
        key=(row['experiment_id'],row['dataset'],row['split'],row['metric'])
        groups.setdefault(key,[]).append(row)
    for rows in groups.values():
        if len({r['unit'] for r in rows if r.get('unit')})>1:
            for row in rows:findings.append(issue('mixed_units',observation_id=row['id'],material_id=row['binding']['material_id'],location=row['binding']['location'],message='Units differ within the supplied metric group; no conversion or matched comparison is inferred.'))
    failed=sum(r.get('trial_status')=='failed' for r in registry.get('observations',[]))
    for match in re.finditer(r'(?im)^Reported failed trials:\s*(\d+)\s*$',notes):
        if int(match[1])<failed:findings.append(issue('omitted_failures',message='An explicit failed-trial count omits supplied failed records.'))
    if source_ids is not None:
        for match in re.finditer(r'\[source:([a-z0-9-]+)\]',notes):
            if match[1] not in source_ids:findings.append(issue('unknown_source',message='Provisional note cites an unavailable exact source ID.'))
    for match in re.finditer(r'!\[[^\]]*\]\([^)]+\)',notes):
        findings.append(issue('unbound_figure',message='A provisional image reference has no checked figure/observation lineage.'))
    return {'schema':1,'issues':findings,'passed':not any(i['severity']=='error' for i in findings),
            'scope':'Finite explicit unit/count/source/figure checks; no exhaustive semantic or collection-validity assessment.'}
