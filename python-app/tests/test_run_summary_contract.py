import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.mark.parametrize("case, sent, tokens", [
    ("settled", 1, 123),
    ("missing_usage", 1, None),
    ("pending", 0, None),
])
def test_native_quality_preserves_execution_and_confirmed_usage(tmp_path, case, sent, tokens):
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality
    from core.run_budget import RunBudget

    budget = RunBudget()
    budget.reserve("req1", 200, 80)
    if case != "pending":
        budget.settle("req1", {"usage_complete": case == "settled",
                               "prompt": 83, "total": 40, "reasoning": 5})
    ready = {"state": "needs_review", "publication_ready": False}
    run = {"id": case, "execution_status": "complete", "status": "needs_review",
           "readiness": ready, "steps": [], "calls": sent, "tokens": tokens or 0,
           "production_usage": budget.snapshot()}
    usage = build_usage(run, run_dir=tmp_path)
    assert usage["attribution"]["confirmed_http_attempts"] == sent
    assert run["production_usage"]["actual_tokens"] == tokens
    for name, record in [("run.json", run), ("readiness.json", ready), ("10_usage.json", usage)]:
        (tmp_path / name).write_text(json.dumps(record), encoding="utf-8")
    result = read_quality(tmp_path)
    assert (result["execution_status"], result["quality"]["manuscript"],
            result["usage"]["requests"], result["usage"]["actual_tokens"],
            result["usage"]["usage_complete"], result["publication_ready"]) == (
                "complete", "needs_review", sent, tokens, case == "settled", False)
    assert result['usage']['reserved_requests'] == 1
    assert result['usage']['remaining_requests'] == budget.max_requests - 1
    assert result['usage']['remaining_tokens'] == budget.max_tokens - (123 if case == 'settled' else 280)
    assert result['usage']['confirmed_http_attempts'] == sent
    assert result['usage']['sources']['confirmed_http_attempts'] == 'run.json.production_usage.receipts'
    assert not result['errors']
    if case != 'settled':
        assert any('partial' in warning for warning in result['warnings'])


def save(root, name, data):
    (root / name).write_text(json.dumps(data), encoding='utf-8')


def measured(amount=123):
    from core.run_budget import RunBudget

    budget = RunBudget(1000, 4)
    budget.reserve('one', 200, 80)
    budget.settle('one', {'prompt': amount, 'total': 0, 'usage_complete': True})
    return budget


@pytest.mark.parametrize('pending', [False, True])
def test_native_receipts_alone_measured_zero_or_partly_pending(tmp_path, pending):
    from core.research_quality_data import read_quality

    budget = measured(123 if pending else 0)
    if pending:
        budget.reserve('two', 100, 20)
    save(tmp_path, 'run.json', {'production_usage': budget.snapshot(), 'tokens': 123 if pending else 0})
    usage = read_quality(tmp_path)['usage']
    assert usage['requests'] == 1
    assert usage['reserved_requests'] == (2 if pending else 1)
    assert usage['remaining_tokens'] == (757 if pending else 1000)
    assert usage['usage_complete'] is not pending
    assert usage['actual_tokens'] == (None if pending else 0)


@pytest.mark.parametrize('legacy', ['needs_review', 'ok', 'stopped'])
def test_old_run_without_receipts_does_not_invent_measured_totals(tmp_path, legacy):
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality

    run = {'id': 'old', 'status': legacy, 'calls': 2, 'tokens': 0, 'steps': [{'model': 'one'}]}
    save(tmp_path, 'run.json', run)
    for report in (None, build_usage(run)):
        if report:
            save(tmp_path, '10_usage.json', report)
        result = read_quality(tmp_path)
        assert result['execution_status'] == {'needs_review': 'unknown', 'ok': 'complete', 'stopped': 'stopped'}[legacy]
        assert (result['run_id'], result['status'], result['summary_version']) == ('old', legacy, 1)
        assert all(result['usage'][key] is None for key in ('requests', 'reserved_requests', 'logical_calls', 'actual_tokens'))
        assert not result['usage']['usage_complete']
        assert any('missing' in warning for warning in result['warnings'])
    assert json.loads((tmp_path / 'run.json').read_bytes()) == run


@pytest.mark.parametrize('known_first', [False, True])
def test_retry_counts_one_logical_call_and_two_http_attempts(tmp_path, known_first):
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality
    from core.run_budget import RunBudget

    budget = RunBudget()
    for rid, amount, known in [('first', 3, known_first), ('second', 507, True)]:
        budget.reserve(rid, 600, 10)
        budget.settle(rid, {'usage_complete': known, 'prompt': amount - 1, 'total': 1, 'reasoning': 1})
    (tmp_path / 'context').mkdir()
    save(tmp_path, 'context/response-0002-0.json', {
        'schema': 1, 'stage': 'write', 'model': 'test',
        'requests': [{'request_id': 'first'}, {'request_id': 'second'}],
    })
    run = {'id': 'retry', 'calls': 2, 'tokens': 510 if known_first else 507,
           'steps': [{'stage': 'write', 'output': 'NOT_FOR_QUALITY'}], 'production_usage': budget.snapshot()}
    report = build_usage(run, run_dir=tmp_path)
    assert report['retries']['transport_retries'] == 1
    assert report['totals']['logical_calls'] == 1 and report['totals']['http_attempts'] == 2
    save(tmp_path, 'run.json', run)
    save(tmp_path, '10_usage.json', report)
    result = read_quality(tmp_path)
    usage = result['usage']
    assert (usage['logical_calls'], usage['requests'], usage['reserved_requests']) == (1, 2, 2)
    assert usage['sources']['logical_calls'] == '10_usage.json.totals'
    assert usage['actual_tokens'] == (510 if known_first else None)
    assert usage['usage_complete'] is known_first
    assert 'NOT_FOR_QUALITY' not in json.dumps(result) and 'request_id' not in json.dumps(result)


@pytest.mark.parametrize('part, field, value, expected_http', [
    ('totals', 'tokens', 124, 1), ('attribution', 'usage_complete', False, 1),
    ('totals', 'http_attempts', 2, None), ('attribution', 'confirmed_http_attempts', 0, None),
])
def test_same_run_conflicts_are_not_resolved_by_priority_or_averaging(tmp_path, part, field, value, expected_http):
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality

    run = {'id': 'same', 'calls': 1, 'tokens': 123, 'production_usage': measured().snapshot()}
    report = build_usage(run)
    report[part][field] = value
    save(tmp_path, 'run.json', run)
    save(tmp_path, '10_usage.json', report)
    result = read_quality(tmp_path)
    usage = result['usage']
    assert usage['requests'] == expected_http
    assert usage['actual_tokens'] is None and not usage['usage_complete']
    assert any('conflict' in warning for warning in result['warnings'])


def test_report_only_and_stale_attempt_are_distinct(tmp_path):
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality

    run = {'id': 'same', 'attempt_id': 'new', 'commit_id': 'c2', 'calls': 1, 'tokens': 123}
    save(tmp_path, 'run.json', run)
    report = build_usage({**run, 'production_usage': measured().snapshot()})
    save(tmp_path, '10_usage.json', report)
    usage = read_quality(tmp_path)['usage']
    assert (usage['requests'], usage['actual_tokens'], usage['reserved_requests']) == (1, 123, None)
    assert usage['sources']['actual_tokens'] == '10_usage.json.totals'
    report['run']['attempt_id'] = 'old'
    save(tmp_path, '10_usage.json', report)
    result = read_quality(tmp_path)
    assert result['usage']['requests'] is None and result['usage']['actual_tokens'] is None
    assert any('stale' in warning for warning in result['warnings'])


def test_legacy_budget_and_aggregate_do_not_confuse_slots_with_dispatch(tmp_path):
    from core.research_quality_data import read_quality

    budget = measured()
    budget.reserve('pending', 30, 10)
    save(tmp_path, '10_usage.json', {'production_budget': budget.snapshot()})
    usage = read_quality(tmp_path)['usage']
    assert (usage['requests'], usage['reserved_requests'], usage['actual_tokens']) == (1, 2, None)
    save(tmp_path, '10_usage.json', {'production_budget': {'requests': 2, 'usage_complete': True, 'actual_tokens': 40}})
    usage = read_quality(tmp_path)['usage']
    assert (usage['requests'], usage['reserved_requests'], usage['actual_tokens']) == (None, 2, 40)
    assert any('legacy' in warning for warning in usage['warnings'])


@pytest.mark.parametrize('problem', ['duplicate', 'flag', 'schema', 'missing_receipts', 'bad_token', 'remaining'])
def test_malformed_ledger_cannot_confirm_token_usage(tmp_path, problem):
    from core.research_quality_data import read_quality

    ledger = measured().snapshot()
    if problem == 'duplicate':
        ledger['receipts'] *= 2
        ledger.update(requests=2, actual_tokens=246, remaining_tokens=754)
    elif problem == 'flag':
        ledger['receipts'][0]['settled'] = 1
    elif problem == 'schema':
        ledger['schema'] = True
    elif problem == 'missing_receipts':
        del ledger['receipts']
    elif problem == 'bad_token':
        ledger['actual_tokens'] = True
    else:
        ledger['remaining_tokens'] += 1
    save(tmp_path, 'run.json', {'production_usage': ledger, 'calls': 1, 'tokens': 0})
    result = read_quality(tmp_path)
    assert result['errors'] and result['usage']['actual_tokens'] is None
    assert not result['usage']['usage_complete']
    assert result['usage']['requests'] == (1 if problem == 'bad_token' else None)


def test_missing_receipt_list_does_not_establish_zero_via_derived_report(tmp_path):
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality

    budget = measured().snapshot()
    del budget['receipts']
    run = {'id': 'missing', 'calls': 1, 'tokens': 123, 'production_usage': budget}
    report = build_usage(run)
    assert report['attribution']['confirmed_http_attempts'] == 0
    save(tmp_path, 'run.json', run)
    save(tmp_path, '10_usage.json', report)
    result = read_quality(tmp_path)
    assert result['usage']['requests'] is None and result['usage']['actual_tokens'] is None
    assert result['errors'] and not result['usage']['usage_complete']


def test_summary_v1_freezes_inputs_and_detaches_dicts():
    from dataclasses import FrozenInstanceError
    from core.run_summary import read_run_summary

    native = {'id': 'r', 'attempt_id': 'a', 'commit_id': 'c', 'workflow': 'topic', 'task_kind': 'survey',
              'ts': '20261223-101500', 'question': 'Synthetic?', 'execution_status': 'interrupted',
              'pending_gates': ['quality'], 'readiness': {'state': 'needs_review', 'reasons': ['partial draft']},
              'production_usage': measured().snapshot()}
    summary = read_run_summary({'run.json': native})
    before = summary.to_dict()
    assert json.loads(json.dumps(before)) == before
    assert (summary.summary_version, summary.run_id, summary.attempt_id, summary.commit_id) == (1, 'r', 'a', 'c')
    assert (summary.workflow, summary.task_kind, summary.question, summary.ts) == ('topic', 'survey', 'Synthetic?', native['ts'])
    native['pending_gates'].clear()
    before['readiness']['reasons'].clear()
    before['usage']['sources'].clear()
    assert summary.pending_gates == ('quality',) and summary.readiness.reasons == ('partial draft',)
    assert summary.usage.sources
    with pytest.raises(FrozenInstanceError):
        summary.usage.actual_tokens = 0
