"""RunSummary v1: a read-only projection of already validated run manifests.

The adapter owns bounded file access and manuscript hashing.  This module never
opens the run, response metadata, the default store, or the daily quota.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .crew_usage import _ledger

SUMMARY_VERSION = 1
ENGINES = ('labs', 'paper_orchestra_adapted')
_EXECUTION = ('complete', 'running', 'paused', 'awaiting_approval', 'rejected',
              'interrupted', 'stopped', 'timeout', 'cancelled', 'canceled',
              'error', 'failed', 'unavailable', 'permission_denied', 'save_failed')


@dataclass(frozen=True)
class Usage:
    logical_calls: int | None
    confirmed_http_attempts: int | None
    reserved_requests: int | None
    actual_tokens: int | None
    usage_complete: bool
    remaining_tokens: int | None
    remaining_requests: int | None
    sources: tuple[tuple[str, str], ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class Readiness:
    state: str
    source: str | None
    reasons: tuple[str, ...]
    report_sha256: str | None
    evidence_state: str | None
    claim_scope: str | None
    publication_ready: bool = field(default=False, init=False)


@dataclass(frozen=True)
class RunSummary:
    run_id: str | None
    attempt_id: str | None
    commit_id: str | None
    workflow: str | None
    task_kind: str | None
    question: str | None
    ts: str | None
    engine: str
    status: str | None
    execution_status: str
    execution_source: str | None
    readiness: Readiness
    pending_gates: tuple[str, ...]
    usage: Usage
    warnings: tuple[str, ...]
    errors: tuple[str, ...]
    summary_version: int = field(default=SUMMARY_VERSION, init=False)
    publication_ready: bool = field(default=False, init=False)

    def to_dict(self) -> dict:
        """Detach JSON-compatible containers; never expose receipts, steps or logs."""
        result = asdict(self)
        result['pending_gates'] = list(self.pending_gates)
        result['readiness']['reasons'] = list(self.readiness.reasons)
        result['usage']['sources'] = dict(self.usage.sources)
        result['usage']['warnings'] = list(self.usage.warnings)
        result['warnings'] = list(self.warnings)
        result['errors'] = list(self.errors)
        return result


def _text(value):
    return value if isinstance(value, str) and value else None


def _strings(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _count(value):
    return type(value) is int and value >= 0


def _identity(record):
    return (_text(record.get('run_id')) or _text(record.get('id')),
            _text(record.get('attempt_id')), _text(record.get('commit_id')))


def _different(left, right):
    return any(a and b and a != b for a, b in zip(left, right))


def _receipt_totals(budget):
    """Check RunBudget.snapshot invariants without importing the app-wide Budget.

    Use the same unique settled IDs and token arithmetic as build_usage. An
    incomplete settlement proves dispatch, but keeps its full token allowance.
    """
    rows = budget.get('receipts')
    if (type(budget.get('schema')) is not int or budget['schema'] != 1
            or not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows)
            or not all(_count(budget.get(k)) for k in ('requests', 'max_requests', 'max_tokens', 'remaining_tokens'))
            or budget['requests'] != len(rows)):
        raise ValueError('invalid production budget')
    seen = set()
    charged = 0
    settled, all_sent = _ledger(budget)
    for row in rows:
        rid = row.get('request_id')
        if (not _text(rid) or rid.strip() != rid or len(rid) > 128 or rid in seen
                or not all(type(row.get(k)) is bool for k in ('settled', 'usage_complete', 'bound_exceeded'))
                or not all(_count(row.get(k)) for k in ('prompt_bound', 'max_output', 'reserved_tokens'))
                or row['reserved_tokens'] != row['prompt_bound'] + row['max_output']):
            raise ValueError('invalid production receipt')
        seen.add(rid)
        amount = settled.get(rid)
        if row['usage_complete']:
            if (amount is None or not _count(row.get('reasoning_tokens'))
                    or row['reasoning_tokens'] > row['completion_tokens']):
                raise ValueError('invalid settled usage')
            exceeded = row['prompt_tokens'] > row['prompt_bound'] or row['completion_tokens'] > row['max_output']
        else:
            if any(row.get(k) is not None for k in ('prompt_tokens', 'completion_tokens', 'reasoning_tokens', 'actual_tokens')):
                raise ValueError('unconfirmed receipt contains usage')
            exceeded = False
        if row['bound_exceeded'] != exceeded:
            raise ValueError('invalid receipt bound')
        charged += row['reserved_tokens'] if amount is None else amount
    complete = all_sent and None not in settled.values()
    remaining = max(0, budget['max_tokens'] - charged)
    over = charged > budget['max_tokens'] or len(rows) > budget['max_requests']
    if budget['remaining_tokens'] != remaining or budget.get('over_budget') is not over:
        raise ValueError('invalid remaining budget')
    return dict(confirmed_http_attempts=len(settled), reserved_requests=len(rows),
                remaining_tokens=remaining, remaining_requests=max(0, budget['max_requests'] - len(rows)),
                usage_complete=complete, actual_tokens=charged if complete else None)


def _usage(budgets, report, identity, errors):
    # Reconcile each metric separately. A token disagreement must not erase an
    # agreed HTTP count; a third source cannot resolve a conflict by majority.
    values, sources, warnings = {}, {}, []
    invalid_ledger = False

    def observe(source, **metrics):
        for key, value in metrics.items():
            if value is None:
                continue
            valid = type(value) is bool if key == 'usage_complete' else _count(value)
            if not valid:
                errors.append(f'Invalid usage record: {source}.{key}')
                continue
            if key not in values:
                values[key], sources[key] = value, source
            elif values[key] is not None and values[key] != value:
                warnings.append(f'conflict: {key} ({sources[key]} vs {source})')
                values[key], sources[key] = None, 'conflict'

    link = report.get('run', {})
    if not isinstance(link, dict) or any(_different(identity, _identity(r)) for r in (link, report)):
        warnings.append('stale: 10_usage.json belongs to a different run or attempt')
        report = {}
    for source, budget in (*budgets, ('10_usage.json.production_budget', report.get('production_budget'))):
        if budget is None:
            continue
        if not isinstance(budget, dict):
            errors.append(f'Invalid usage record: {source}')
            invalid_ledger = True
            continue
        # Older engine/production_budget aggregates had no receipt identities.
        # Preserve an explicitly complete token total, never count slots as HTTP.
        if (source != 'run.json.production_usage' and 'receipts' not in budget
                and 'schema' not in budget and 'max_tokens' not in budget):
            warnings.append(f'partial: {source} is a legacy aggregate without receipts')
            observe(source, reserved_requests=budget.get('requests'),
                    confirmed_http_attempts=budget.get('confirmed_http_attempts'),
                    usage_complete=budget.get('usage_complete'),
                    actual_tokens=budget.get('actual_tokens') if budget.get('usage_complete') is True else None)
            continue
        try:
            metrics = _receipt_totals(budget)
        except ValueError as exc:
            errors.append(f'Invalid usage record: {source} ({exc})')
            invalid_ledger = True
            continue
        observe(source + '.receipts', **metrics)
        # Check persisted totals as evidence, not as another charge.
        observe(source, usage_complete=budget.get('usage_complete'), actual_tokens=budget.get('actual_tokens'))
        if (type(budget.get('usage_complete')) is not bool
                or (metrics['usage_complete'] and not _count(budget.get('actual_tokens')))
                or (not metrics['usage_complete'] and budget.get('actual_tokens') is not None)):
            errors.append(f'Invalid usage record: {source} totals')
            observe(source, usage_complete=False)

    totals, attr = report.get('totals', {}), report.get('attribution', {})
    if not isinstance(totals, dict) or not isinstance(attr, dict):
        errors.append('Invalid usage record: 10_usage.json')
    elif attr.get('source') not in (None, 'production_receipts', 'response_metadata', 'legacy_events'):
        errors.append('Invalid usage record: 10_usage.json attribution source')
    elif invalid_ledger and attr.get('source') == 'production_receipts':
        # build_usage counts an absent/malformed receipts collection as zero
        # settled IDs. Its derivative is not independent proof of zero sends.
        warnings.append('partial: report derived from invalid production receipts')
    elif attr.get('source') != 'legacy_events':
        # totals.http_attempts can be null when *some* receipts are pending.
        # calls, raw tokens, known_logical_calls and workflow events are not totals.
        observe('10_usage.json.attribution', confirmed_http_attempts=attr.get('confirmed_http_attempts'))
        observe('10_usage.json.totals', confirmed_http_attempts=totals.get('http_attempts'),
                logical_calls=totals.get('logical_calls'))
        observe('10_usage.json.attribution', usage_complete=attr.get('usage_complete'))
        if attr.get('usage_complete') is True:
            unknown = attr.get('unknown_usage_attempts', 0)
            tokens = totals.get('tokens')
            attributed, unassigned = attr.get('attributed_tokens'), attr.get('unattributed_tokens')
            split_invalid = (attributed is not None and unassigned is not None and
                             (not _count(attributed) or not _count(unassigned) or attributed + unassigned != tokens))
            if (not _count(unknown) or unknown or not _count(tokens) or split_invalid
                    or attr.get('excess_attributed_tokens', 0) != 0):
                warnings.append('conflict: incomplete 10_usage.json token evidence')
                observe('10_usage.json.totals', usage_complete=False)
            else:
                observe('10_usage.json.totals', actual_tokens=tokens)

    http = values.get('confirmed_http_attempts')
    logical = values.get('logical_calls')
    if http is not None and logical is not None and logical > http:
        warnings.append('conflict: logical_calls exceeds confirmed HTTP attempts')
        logical, sources['logical_calls'] = None, 'conflict'
    tokens = values.get('actual_tokens') if values.get('usage_complete') is True else None
    if sources.get('confirmed_http_attempts') == 'conflict':
        tokens = None
        logical = None
    if http is None and 'confirmed_http_attempts' not in sources:
        warnings.append('missing: confirmed HTTP attempts')
    if tokens is None:
        warnings.append('partial: token usage is incomplete' if values else 'missing: token usage')
    return Usage(logical, http, values.get('reserved_requests'), tokens, tokens is not None,
                 values.get('remaining_tokens'), values.get('remaining_requests'),
                 tuple(sources.items()), tuple(warnings))


def _readiness(records, identity, report_hash, stale, invalid, warnings, errors):
    ready, source = {}, None
    for name, candidate in records:
        if candidate is None:
            continue
        if (not isinstance(candidate, dict) or type(candidate.get('schema', 1)) is not int
                or candidate.get('schema', 1) != 1 or candidate.get('state') not in ('needs_review', 'reviewed_draft')
                or not _strings(candidate.get('reasons', []))):
            errors.append(f'Invalid readiness record: {name}')
            continue
        if _different(identity, _identity(candidate)):
            warnings.append(f'stale: {name} belongs to a different run or attempt')
            stale = True
            continue
        if candidate.get('report_sha256') and candidate['report_sha256'] != report_hash:
            stale = True
        if not ready:
            ready, source = candidate, name
        elif any(key in ready and key in candidate and candidate[key] != ready[key]
                 for key in ('state', 'report_sha256', 'evidence_state')):
            warnings.append(f'conflict: readiness ({source} vs {name})')
            invalid = True
    state = ready.get('state', 'needs_review')
    bound = _text(ready.get('report_sha256'))
    if stale:
        warnings.append('stale: manuscript identity or review binding changed')
        state = 'stale'
    elif state == 'reviewed_draft':
        if not bound:
            warnings.append('missing: reviewed draft has no report binding')
        if not bound or invalid or errors:
            state = 'needs_review'
    return Readiness(state, source, tuple(ready.get('reasons', [])), bound,
                     _text(ready.get('evidence_state')) if not stale else None,
                     _text(ready.get('claim_scope')) if not stale else None)


def read_run_summary(records, *, document_sha256=None, stale_document=False, validation_failed=False) -> RunSummary:
    """Normalize decoded, schema-checked records. Missing inputs stay unknown."""
    native = records.get('run.json') or {}
    engine = records.get('engine_result.json') or {}
    warnings, errors = [], []
    engine_name = 'labs'
    if engine:
        if engine.get('engine') in ENGINES:
            engine_name = engine['engine']
        else:
            engine_name = 'unknown'
            errors.append('Unknown research engine')
            engine = {}
    if engine and _different(_identity(engine), _identity(native)):
        warnings.append('stale: run.json does not match engine_result.json')
        native = {}
    primary = engine or native
    name = 'engine_result.json' if engine else 'run.json'
    identity = tuple(a or b for a, b in zip(_identity(primary), _identity(native)))

    def text(key):
        return _text(primary.get(key)) or _text(native.get(key))

    execution = primary.get('execution_status')
    source = name + '.execution_status'
    if 'execution_status' not in primary:
        execution = primary.get('status')
        source = name + '.status'
        if execution == 'ok':
            execution = 'complete'
    if execution not in _EXECUTION:
        execution, source = 'unknown', None
        warnings.append('missing: execution status')
    for flag in ('index_pending', 'header_pending', 'usage_report_pending'):
        for record in (primary, native):
            notes = record.get('warnings')
            if record.get(flag) is True or (isinstance(notes, list) and flag in notes):
                warnings.append(flag)
                break

    ready = records.get('readiness.json') or primary.get('readiness') or {}
    gates = primary.get('pending_gates', native.get('pending_gates'))
    if gates is None:
        gates = ready.get('pending_gates', []) if isinstance(ready, dict) else []
    if not _strings(gates):
        errors.append('Invalid pending gates')
        gates = []
    budgets = [('engine_result.json.production_usage', engine.get('production_usage')),
               ('run.json.production_usage', native.get('production_usage'))]
    usage = _usage(budgets, records.get('10_usage.json') or {}, identity, errors)
    readiness = _readiness([('readiness.json', records.get('readiness.json')),
                            ('engine_result.json.readiness', engine.get('readiness')),
                            ('run.json.readiness', native.get('readiness'))],
                           identity, document_sha256, stale_document, validation_failed, warnings, errors)
    return RunSummary(*identity, text('workflow'), text('task_kind'), text('question'), text('ts'),
                      engine_name, text('status'), execution, source, readiness, tuple(gates), usage,
                      (*warnings, *usage.warnings), tuple(errors))
