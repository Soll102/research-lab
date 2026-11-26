import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark_fixtures import BENCH, saved_run
from benchmarks.labs.provenance import identity_sha256, preflight_run


def test_invalid_citation_lowers_precision():
    from benchmarks.labs.scoring import citation_diagnostics
    score = citation_diagnostics({1, 99}, [{'id': 'a'}], ['a'], ['a'])
    assert score['precision'] == .5 and score['must_cite_recall'] == 1
    assert score['bad_indices'] == [99]
    assert citation_diagnostics(set(), [], [], [])['f1'] == 1


def test_invalid_grouped_citations_and_code_exclusion():
    case = {'kind': 'survey', 'must_cite': ['a'], 'relevant': ['a'], 'concepts': ['attention']}
    report = '# Draft\n\n## Introduction\n\nAttention [1, 99]. `a=[100]`\n\n## References\n\n[101] Ref'
    score = BENCH.evaluate(case, report, [{'id': 'a'}], 'draft_written')
    assert score['citation']['precision'] == .5
    assert score['bad_citation_indices'] == [99]


def test_rescore_never_upgrades_failed_nested_attempt(tmp_path):
    from benchmarks.labs.scoring import rescore_run
    root = saved_run(tmp_path / 'run', track='pipeline')
    result = BENCH.read(root / 'results.json')
    row = result['cases'][0]
    old = root / row['attempt_rel'] / 'execution_receipt.json'
    row['attempt_rel'] += '/attempt-failed'
    receipt = row['execution_receipt']
    receipt.update(attempt_rel=row['attempt_rel'], status='error', execution_status='failed')
    row['execution_receipt_sha256'] = identity_sha256(receipt)
    row['metrics'].update(status='error', execution_status='failed', completed=False)
    BENCH.write(root / row['attempt_rel'] / 'execution_receipt.json', receipt)
    BENCH.write(old.parent / 'run.json', {'execution_status': 'complete', 'error': ''})
    BENCH.write(root / 'results.json', result)
    rescored = rescore_run(root)
    assert rescored['cases'][0]['metrics']['execution_status'] == 'failed'
    assert not rescored['cases'][0]['metrics']['completed']
    assert preflight_run(root)['summary']['failed'] == 1
    history = list((root / 'assessments').glob('*/prior_results.json'))
    assert len(history) == 1 and BENCH.read(history[0]) == result


def test_legacy_pipeline_remains_unverified_when_later_run_succeeds(tmp_path):
    from benchmarks.labs.scoring import rescore_run
    root = saved_run(tmp_path / 'run', track='pipeline')
    result = BENCH.read(root / 'results.json')
    result['manifest']['schema'] = 1
    BENCH.write(root / 'results.json', result)
    BENCH.write(root / 'manifest.json', result['manifest'])
    BENCH.write(root / 'cases/attention-sparse/run.json', {'execution_status': 'complete'})
    assessed = rescore_run(root)
    assert all(not r['metrics']['completed'] for r in assessed['cases'])
    assert assessed['cases'][0]['metrics']['execution_status'] == 'unknown'


def test_pending_selected_cases_stay_in_denominator():
    rows = [{'metrics': {'completed': True, 'citation': {'f1': 1}, 'independent_quality': None}}]
    summary = BENCH.aggregate(rows, selected=3)
    assert summary['selected'] == 3 and summary['pending'] == 2
    assert summary['mean_citation_f1_all_cases'] == pytest.approx(1 / 3)


def test_rescore_changed_report_fails_without_assessments(tmp_path):
    from benchmarks.labs.scoring import rescore_run
    root = saved_run(tmp_path / 'run')
    (root / 'cases/attention-dense/benchmark_report.md').write_text('changed', encoding='utf8')
    with pytest.raises(ValueError, match='report'):
        rescore_run(root)
    assert not (root / 'assessments').exists()
