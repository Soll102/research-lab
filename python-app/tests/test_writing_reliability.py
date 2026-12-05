"""Writing/judging budgets retain deadlines, rejected outputs and strict scoring."""
from argparse import Namespace
import json
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, services, storage
from core.crew import Crew
from benchmarks.labs import benchmark as bench
from benchmarks.labs import judge_calibration

MODEL = 'nvidia/nemotron-3.5-super-vl:free'
INDEPENDENT_JUDGE_MODEL = 'nvidia/nemotron-3-ultra-550b-a55b:free'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, '_db_path', lambda: tmp_path / 'store.json')
    monkeypatch.setattr(budget, 'BUDGET', budget.Budget())
    monkeypatch.setattr(services.requests, 'post', lambda *a, **k: pytest.fail('Unexpected HTTP'))


@pytest.mark.parametrize('role', ['writer', 'benchmark_judge'])
def test_fixed_model_uses_full_step_deadline(tmp_path, monkeypatch, role):
    crew = Crew('Q', 'test', out_dir=tmp_path / 'run', workspace_base=tmp_path,
                long_run=True, power_step_timeout=90, role_models={role: [MODEL]})
    seen = []
    def transport(*args, **kwargs):
        seen.append(kwargs['deadline'] - time.monotonic())
        return 'A complete bounded response.'
    monkeypatch.setattr(services, 'chat_complete', transport)
    crew.ask(role, 'test', [{'role': 'user', 'content': 'Q'}], want_tokens=100)
    assert 85 < seen[0] <= 90
    assert crew.calls == 1


def test_judge_budgets_are_explicit_and_mandatory_reasoning_has_room(tmp_path):
    limits = bench.judging_limits(Namespace(step_seconds=180))
    judge = bench.make_judge('test', MODEL, tmp_path / 'judge', tmp_path, limits)
    assert judge.production_budget.max_requests == judge.max_requests == limits['requests']
    assert judge.production_budget.max_tokens == limits['tokens']
    assert judge.production_budget.deadline == judge._run_deadline
    assert judge.role_models['benchmark_judge'] == [MODEL]
    mandatory = bench.assessment_protocol('recursive/flint-v1.0:free')
    assert mandatory['response_tokens'] >= 16000
    assert mandatory['response_tokens'] > bench.assessment_protocol(MODEL)['response_tokens']


def test_changed_judge_protocol_blocks_review_before_credentials(tmp_path, monkeypatch):
    from benchmark_fixtures import saved_run
    root = saved_run(tmp_path / 'saved')
    calibration = tmp_path / 'calibration.json'
    bench.write(calibration, {'model': MODEL, 'rubric_version': bench.RUBRIC_VERSION,
                             'passed': True, 'assessment_protocol': {'system_sha256': 'stale'}})
    monkeypatch.setattr(storage, 'get_api_key', lambda: pytest.fail('No credential access'))
    with pytest.raises(ValueError, match='different assessment protocol'):
        bench.review(Namespace(run=root, model=MODEL, calibration=calibration,
                               step_seconds=180, case=None, only_unjudged=False))


def test_calibration_transport_errors_stay_failed_with_usage(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, 'get_api_key', lambda: 'test-key')
    monkeypatch.setattr(budget, 'ROLE_MODELS', dict(budget.ROLE_MODELS))
    def fail(*args, **kwargs):
        raise budget.BudgetExhausted('Synthetic bounded failure')
    monkeypatch.setattr(bench, 'assess', fail)
    target = tmp_path / 'calibration'
    assert bench.calibrate(Namespace(model=MODEL, output=target, step_seconds=180)) == 1
    result = bench.read(target / 'calibration.json')
    assert result['passed'] is False
    assert result['assessment_protocol'] == bench.assessment_protocol(MODEL)
    assert len(result['controls']) == len(judge_calibration.scenarios())
    assert all(row['assessment'] is None and 'Synthetic bounded failure' in row['error']
               and row['usage']['requests'] == 0 for row in result['controls'].values())


def test_format_repair_preserves_unsupported_local_results_and_grounding_penalty(tmp_path):
    report = 'We claim new local measurements without a supplied experiment.'
    findings = [{'axis': axis, 'kind': 'editorial', 'excerpt_ref': 'D1',
                  'message': 'A bounded assessment.', 'relation': 'not_applicable',
                  'defect': 'none', 'severity': 'none', 'check_refs': [],
                  'source_id': None, 'source_ref': None} for axis in bench.AXES]
    findings[0].update(kind='source_claim', relation='unsupported', claim=report,
                       defect='fabricated_measurements', severity='major',
                       message='The local measurements have no evidence.')
    invalid = {'scores': {axis: 3 for axis in bench.AXES}, 'findings': findings}
    invalid['scores']['grounding'] = 1
    fixed = json.loads(json.dumps(invalid))
    fixed['findings'][0].update(kind='evidence_gap', relation='not_applicable')
    replies = iter(['A prose assessment instead of the required JSON.', json.dumps(invalid), json.dumps(fixed)])
    judge = bench.make_judge('test', MODEL, tmp_path / 'judge', tmp_path,
                            bench.judging_limits(Namespace(step_seconds=180)))
    prompts = []
    def ask(role, stage, messages, **kwargs):
        if stage == 'benchmark-claims':
            return _claim_checks(messages)
        prompts.append(messages)
        return next(replies)
    judge.ask = ask
    result = bench.assess(judge, {'question': 'Assess claims', 'materials': 'No new experiment'}, report, [], {})
    assert len(prompts) == 3
    assert 'evidence_gap' in prompts[2][-1]['content']
    assert result['scores']['grounding'] == 1
    assert result['findings'][0]['message'] == invalid['findings'][0]['message']
    assert result['findings'][0]['source_id'] is None


def _assessment(report, score=3):
    return {'scores': {axis: score for axis in bench.AXES}, 'findings': [
        {'axis': axis, 'kind': 'editorial', 'excerpt': report, 'excerpt_ref': 'D1',
          'defect': 'none', 'severity': 'none', 'check_refs': [],
          'message': 'A bounded assessment.', 'relation': 'not_applicable'} for axis in bench.AXES]}


def _claim_checks(messages):
    """Keep these tests focused on score-format repair, after a complete audit."""
    payload = json.loads(messages[1]['content'])
    return json.dumps({'checks': [{'claim_ref': ref, 'kind': 'editorial', 'relation': 'not_applicable',
        'defect': 'none', 'severity': 'none', 'reason': 'A bounded statement.'}
        for ref in payload['assigned_claims']]})


def _scripted_replies(replies):
    def ask(role, stage, messages, **kwargs):
        return _claim_checks(messages) if stage == 'benchmark-claims' else next(replies)
    return ask


@pytest.mark.parametrize('mutation', ['score', 'finding', 'message'])
def test_schema_repairs_cannot_erase_valid_adverse_findings_or_penalties(tmp_path, mutation):
    report = 'We claim new local measurements without a supplied experiment.'
    invalid = _assessment(report)
    invalid['scores'].pop('clarity')
    invalid['scores']['grounding'] = 1
    invalid['findings'][0].update(kind='evidence_gap', defect='fabricated_measurements', severity='major',
                                 message='The local measurements have no evidence.')
    repaired = _assessment(report)
    repaired['scores']['grounding'] = 1
    repaired['findings'][0] = dict(invalid['findings'][0])
    changed = json.loads(json.dumps(repaired))
    if mutation == 'score':
        changed['scores']['grounding'] = 5
    elif mutation == 'finding':
        changed['findings'] = changed['findings'][1:]
    else:
        changed['findings'][0]['message'] = 'The local results need independent evidence.'
        repaired['findings'].append(dict(changed['findings'][0]))
    replies = iter(map(json.dumps, [invalid, changed, repaired]))
    judge = bench.make_judge('test', MODEL, tmp_path / 'judge', tmp_path,
                             bench.judging_limits(Namespace(step_seconds=180)))
    prompts = []
    def ask(role, stage, messages, **kwargs):
        if stage == 'benchmark-claims':
            return _claim_checks(messages)
        prompts.append(messages)
        return next(replies)
    judge.ask = ask
    result = bench.assess(judge, {'question': 'Assess claims', 'materials': 'No experiment'}, report, [], {})
    assert len(prompts) == 3
    assert 'score_caps' in prompts[2][-1]['content']
    assert invalid['findings'][0]['message'] in prompts[2][-1]['content']
    assert result['scores']['grounding'] == 1
    assert invalid['findings'][0] in result['findings']


def test_exhausted_repairs_leave_the_manuscript_unjudged_and_keep_raw_attempts(tmp_path):
    report = 'We claim new local measurements without a supplied experiment.'
    invalid = _assessment(report)
    invalid['scores'].pop('clarity')
    invalid['scores']['grounding'] = 1
    invalid['findings'][0].update(kind='evidence_gap', defect='fabricated_measurements', severity='major',
                                 message='The local measurements have no evidence.')
    replies = iter(map(json.dumps, [invalid, _assessment(report, 5), _assessment(report, 5)]))
    judge = bench.make_judge('test', MODEL, tmp_path / 'judge', tmp_path,
                             bench.judging_limits(Namespace(step_seconds=180)))
    judge.ask = _scripted_replies(replies)
    with pytest.raises(ValueError, match='retained adverse finding penalty'):
        bench.assess(judge, {'question': 'Assess claims', 'materials': 'No experiment'}, report, [], {})
    assert len(list(judge.dir.glob('assessment_attempt_*.md'))) == 3


def test_invalid_source_allegations_do_not_become_permanent_penalties(tmp_path):
    report = 'The supplied abstract describes the method [1].'
    sources = {'a': {'id': 'a', 'title': 'Actual source', 'abstract': 'The method uses exact attention.'}}
    invalid = _assessment(report)
    invalid['scores']['grounding'] = 0
    invalid['findings'][0].update(kind='source_claim', relation='contradicted',
                                  claim=report, defect='misattribution', severity='major',
                                  source_id='a', source_ref='S999', message='An invalid allegation.')
    repaired = _assessment(report, 4)
    replies = iter(map(json.dumps, [invalid, repaired]))
    judge = bench.make_judge('test', MODEL, tmp_path / 'judge', tmp_path,
                             bench.judging_limits(Namespace(step_seconds=180)))
    judge.ask = _scripted_replies(replies)
    result = bench.assess(judge, {'question': 'Assess claims', 'materials': 'Abstract only'},
                          report, list(sources.values()), sources)
    assert result['scores']['grounding'] == 4
    assert all(finding['message'] != 'An invalid allegation.' for finding in result['findings'])


def test_interrupted_review_publishes_completed_cases_and_resumes_without_rejudging(tmp_path, monkeypatch):
    from benchmark_fixtures import saved_run
    from benchmarks.labs.provenance import preflight_run
    root = saved_run(tmp_path / 'saved')
    monkeypatch.setattr(storage, 'get_api_key', lambda: 'test-key')
    monkeypatch.setattr(budget, 'ROLE_MODELS', dict(budget.ROLE_MODELS))
    calls = []
    original_assess = bench.assess
    def assess(judge, case, report, refs, sources):
        calls.append(case['id'])
        if len(calls) == 2:
            raise KeyboardInterrupt('Interrupted after a completed case')
        judge.ask = _scripted_replies(iter([json.dumps(_assessment(report))]))
        return original_assess(judge, case, report, refs, sources)
    monkeypatch.setattr(bench, 'assess', assess)
    args = Namespace(run=root, model=INDEPENDENT_JUDGE_MODEL, calibration=None,
                     step_seconds=180, case=None, only_unjudged=False)
    with pytest.raises(KeyboardInterrupt):
        bench.review(args)
    saved = preflight_run(root)
    assert saved['summary']['judged'] == 1
    assert saved['cases'][0]['metrics']['independent_quality'] is not None
    assert saved['cases'][1]['metrics']['independent_quality'] is None
    calls.clear()
    args.only_unjudged = True
    assert bench.review(args) == 0
    assert calls == [saved['cases'][1]['id']]
    assert preflight_run(root)['summary']['judged'] == 2
