"""Offline accounting tests, including real Crew.ask and HTTP retry boundaries."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, services, storage


def test_unknown_response_does_not_refund_sent_allowance():
    from core.run_budget import RunBudget
    ledger = RunBudget(max_tokens=100, max_requests=2)
    ledger.reserve('r1', 30, 40)
    ledger.settle('r1', None)
    assert ledger.snapshot()['usage_complete'] is False
    assert ledger.snapshot()['remaining_tokens'] == 30
    assert ledger.snapshot()['actual_tokens'] is None


def test_usage_presence_and_reasoning_subset():
    assert services._usage_of({})['usage_complete'] is False
    for bad in [None, True, -1, '2', 1.5]:
        assert not services._usage_of({'usage': {'prompt_tokens': bad, 'completion_tokens': 3}})['usage_complete']
    from core.run_budget import RunBudget
    ledger = RunBudget(100, 2)
    ledger.reserve('r1', 30, 40)
    ledger.settle('r1', services._usage_of({'usage': {'prompt_tokens': 10, 'completion_tokens': 20,
                                                  'completion_tokens_details': {'reasoning_tokens': 15}}}))
    assert ledger.snapshot()['actual_tokens'] == 30
    assert services._usage_of({'usage': {'prompt_tokens': 0, 'completion_tokens': 0}})['usage_complete']


def test_duplicate_reservations_and_settlements_are_idempotent():
    from core.run_budget import RunBudget
    ledger = RunBudget(100, 2)
    ledger.reserve('a', 20, 30)
    ledger.reserve('a', 20, 30)
    with pytest.raises(ValueError):
        ledger.reserve('a', 21, 30)
    usage = {'prompt': 10, 'total': 20, 'reasoning': 5, 'usage_complete': True}
    ledger.settle('a', usage)
    ledger.settle('a', usage)
    assert ledger.snapshot()['requests'] == 1
    assert ledger.snapshot()['remaining_tokens'] == 70
    ledger.settle('a', None)  # a later uncertain notification cannot erase observed usage
    assert ledger.snapshot()['actual_tokens'] == 30


def test_racing_reservations_never_oversubscribe():
    from core.run_budget import RunBudget
    ledger = RunBudget(100, 20)
    def attempt(i):
        try:
            ledger.reserve(str(i), 20, 40)
            return True
        except B.BudgetExhausted:
            return False
    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(attempt, range(20))) == 1


def test_restore_preserves_unknown_consumption_and_rejects_forged_totals():
    from core.run_budget import RunBudget
    ledger = RunBudget(100, 2)
    ledger.reserve('sent', 30, 40)
    record = ledger.snapshot()
    restored = RunBudget.restore(record, deadline=None)
    assert restored.snapshot() == record
    with pytest.raises(B.BudgetExhausted):
        restored.reserve('next', 20, 20)
    record['remaining_tokens'] = 100
    with pytest.raises(ValueError):
        RunBudget.restore(record, deadline=None)


def test_actual_overrun_is_retained_and_stops_future_calls():
    from core.run_budget import RunBudget
    ledger = RunBudget(100, 4)
    ledger.reserve('a', 10, 20)
    with pytest.raises(B.BudgetExhausted):
        ledger.settle('a', {'prompt': 90, 'total': 20, 'usage_complete': True})
    snap = ledger.snapshot()
    assert snap['over_budget'] and snap['actual_tokens'] == 110
    assert snap['receipts'][0]['bound_exceeded']
    with pytest.raises(B.BudgetExhausted):
        ledger.reserve('b', 1, 1)


def test_deadline_and_utf8_prompt_bound(monkeypatch):
    from core import run_budget as RB
    monkeypatch.setattr(RB.time, 'monotonic', lambda: 12)
    with pytest.raises(B.BudgetExhausted):
        RB.RunBudget(deadline=11).reserve('a', 1, 1)
    messages = [{'role': 'user', 'content': 'Tiếng Việt ' + 'é' * 100}]
    assert RB.prompt_upper_bound(messages) >= len(json.dumps(messages, ensure_ascii=False).encode('utf8')) + 1024


def fake_response(status=200, usage=True):
    r = services.requests.Response()
    r.status_code = status
    payload = {'choices': [{'message': {'content': 'A sufficiently long offline research response.'}, 'finish_reason': 'stop'}]}
    if status == 400:
        payload = {'error': {'message': 'Reasoning is mandatory'}}
    elif usage:
        payload['usage'] = {'prompt_tokens': 10, 'completion_tokens': 20}
    r._content = json.dumps(payload).encode()
    r._content_consumed = True
    return r


def test_production_crew_charges_mandatory_retry_and_restores(tmp_path, monkeypatch):
    from core.run_budget import RunBudget
    from core.crew import Crew
    from core import crew_state as CS
    monkeypatch.setattr(storage, '_db_path', lambda: tmp_path / 'store.json')
    quota = B.Budget()
    monkeypatch.setattr(B, 'BUDGET', quota)
    monkeypatch.setattr(B, 'ROLE_MODELS', {'analyst': ['nvidia/nemotron-3.5-super-vl:free']})
    monkeypatch.setattr(services, '_NO_DISABLE_REASONING', set())
    post = Mock(side_effect=[fake_response(400), fake_response()])
    monkeypatch.setattr(services.requests, 'post', post)
    ledger = RunBudget(100000, 4)
    c = Crew('Question', 'offline', out_dir=tmp_path / 'run', workspace_base=tmp_path,
             long_run=True, production_budget=ledger)
    c.ask('analyst', 'test', [{'role': 'user', 'content': 'question'}], max_try=1)
    assert post.call_count == 2 and c.calls == 2
    assert quota.snapshot()['calls'] == 2
    snap = ledger.snapshot()
    assert snap['requests'] == 2 and snap['actual_tokens'] is None
    assert [x['usage_complete'] for x in snap['receipts']] == [False, True]
    assert len({x['request_id'] for x in snap['receipts']}) == 2
    CS.checkpoint(c, {}, phase='writing')
    restored = CS.resume(c.dir, 'offline')
    assert restored.production_budget.snapshot() == snap


def test_cancel_after_dispatch_keeps_allowance(tmp_path, monkeypatch):
    from core.run_budget import RunBudget
    monkeypatch.setattr(storage, '_db_path', lambda: tmp_path / 'store.json')
    stop = {'value': False}
    def post(*args, **kwargs):
        stop['value'] = True
        return fake_response()
    monkeypatch.setattr(services.requests, 'post', post)
    ledger = RunBudget(10000, 2)
    with pytest.raises(services.RequestCancelled):
        services.chat_complete([{'role': 'user', 'content': 'x'}], 'offline',
                               'nvidia/nemotron-3.5-super-vl:free', max_tokens=100,
                               should_stop=lambda: stop['value'], production_budget=ledger)
    assert ledger.snapshot()['requests'] == 1
    assert ledger.snapshot()['remaining_tokens'] < 10000
    assert ledger.snapshot()['actual_tokens'] is None


@pytest.mark.parametrize('field,value', [('max_tokens', True), ('requests', False),
                                       ('remaining_tokens', True), ('usage_complete', 1),
                                       ('over_budget', 0)])
def test_restore_rejects_wrong_counter_types(field, value):
    from core.run_budget import RunBudget
    record = RunBudget(100, 2).snapshot()
    record[field] = value
    with pytest.raises(ValueError):
        RunBudget.restore(record, deadline=None)


def test_quota_refusal_releases_only_unsent_reservation(tmp_path, monkeypatch):
    from core.run_budget import RunBudget
    monkeypatch.setattr(storage, '_db_path', lambda: tmp_path / 'store.json')
    ledger = RunBudget(10000, 2)
    post = Mock()
    monkeypatch.setattr(services.requests, 'post', post)
    def refuse(request_id):
        raise B.BudgetExhausted('Daily quota exhausted')
    with pytest.raises(B.BudgetExhausted):
        services.chat_complete([{'role': 'user', 'content': 'x'}], 'offline',
                               'nvidia/nemotron-3.5-super-vl:free', max_tokens=100,
                               production_budget=ledger, before_post=refuse)
    assert post.call_count == 0
    assert ledger.snapshot()['requests'] == 0
    assert ledger.snapshot()['remaining_tokens'] == 10000


def test_budget_refusal_precedes_quota_and_http(tmp_path, monkeypatch):
    from core.run_budget import RunBudget
    monkeypatch.setattr(storage, '_db_path', lambda: tmp_path / 'store.json')
    ledger = RunBudget(1, 2)
    before, post = Mock(), Mock()
    monkeypatch.setattr(services.requests, 'post', post)
    with pytest.raises(B.BudgetExhausted):
        services.chat_complete([{'role': 'user', 'content': 'x'}], 'offline',
                               'nvidia/nemotron-3.5-super-vl:free', max_tokens=100,
                               production_budget=ledger, before_post=before)
    before.assert_not_called()
    post.assert_not_called()
