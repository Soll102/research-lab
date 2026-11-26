"""Preflight must fail before mutating any frozen or historical artifact."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark_fixtures import saved_run, APP, BENCH
from benchmarks.labs.provenance import generation_identity, preflight_run


def directory_bytes(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}


@pytest.mark.parametrize('target,value,error', [
    ('cases/attention-sparse/benchmark_papers.json', '[]', 'registry'),
    ('cases/attention-sparse/benchmark_report.md', '# Changed', 'report'),
    ('cases/attention-sparse/execution_receipt.json', '{}', 'receipt'),
    ('inputs/corpus.json', '{}', ''),
])
def test_changed_artifact_is_rejected_without_writes(tmp_path, target, value, error):
    root = saved_run(tmp_path / 'run')
    (root / target).write_text(value, encoding='utf8')
    before = directory_bytes(root)
    with pytest.raises(ValueError, match=error or None):
        preflight_run(root)
    assert before == directory_bytes(root)


@pytest.mark.parametrize('mutation', ['duplicate', 'unknown', 'missing', 'absolute', 'escape', 'generation', 'execution'])
def test_invalid_identity_or_attempt_is_rejected(tmp_path, mutation):
    root = saved_run(tmp_path / 'run', track='pipeline')
    result = BENCH.read(root / 'results.json')
    row = result['cases'][0]
    if mutation == 'duplicate':
        result['cases'].append(row)
    elif mutation == 'unknown':
        row['id'] = 'unknown'
    elif mutation == 'missing':
        result['cases'].pop()
    elif mutation == 'absolute':
        row['attempt_rel'] = str(tmp_path.absolute())
    elif mutation == 'escape':
        row['attempt_rel'] = '../outside'
    elif mutation == 'generation':
        row['generation_sha256'] = '0' * 64
    else:
        row['metrics']['execution_status'] = 'unknown'
    BENCH.write(root / 'results.json', result)
    before = directory_bytes(root)
    with pytest.raises(ValueError):
        preflight_run(root)
    assert before == directory_bytes(root)


def test_pending_is_only_valid_for_interrupted_suite(tmp_path):
    root = saved_run(tmp_path / 'run')
    result = BENCH.read(root / 'results.json')
    result['cases'].pop()
    result['manifest']['suite_status'] = 'in_progress'
    BENCH.write(root / 'results.json', result)
    BENCH.write(root / 'manifest.json', result['manifest'])
    assert preflight_run(root)['_preflight']['pending_case_ids'] == ['attention-dense']


def test_generation_excludes_credentials_and_judge(tmp_path):
    for field in ['api_key', 'judge_model', 'token', 'engine', 'variant']:
        with pytest.raises(ValueError):
            generation_identity(APP, Path(BENCH.__file__), {field: 'not-allowed'})
    identity = generation_identity(APP, Path(BENCH.__file__), {'model': 'catalog:free'})
    assert identity['core'] and identity['environment']['dependencies']


def test_legacy_requires_explicit_inspection_and_stays_unknown(tmp_path):
    root = saved_run(tmp_path / 'run')
    result = BENCH.read(root / 'results.json')
    result['manifest']['schema'] = 1
    BENCH.write(root / 'manifest.json', result['manifest'])
    BENCH.write(root / 'results.json', result)
    with pytest.raises(ValueError, match='Legacy'):
        preflight_run(root)
    assert preflight_run(root, allow_legacy=True)['_preflight']['legacy_execution'] == 'unknown'


def resume_args(root):
    from types import SimpleNamespace
    return SimpleNamespace(output=root, data=BENCH.DATA, case=['attention-sparse', 'attention-dense'],
                           model='particle-ai/particle-1:free', judge_model=None, words=3000,
                           requests=80, tokens=100000, step_seconds=90, minutes=15,
                           track='writing', variant='labs', resume=True)


@pytest.mark.parametrize('drift', ['core', 'harness', 'environment'])
def test_resume_rejects_current_generation_drift_before_key_or_writes(tmp_path, monkeypatch, drift):
    from core import storage
    from benchmarks.labs import provenance as P
    root = saved_run(tmp_path / 'run')
    before = directory_bytes(root)
    original = P.generation_identity
    def changed(*args):
        result = original(*args)
        result[drift]['changed'] = 'new'
        return result
    monkeypatch.setattr(P, 'generation_identity', changed)
    monkeypatch.setattr(storage, 'get_api_key', lambda: pytest.fail('Key accessed before generation validation'))
    with pytest.raises(ValueError, match='generation_sha256'):
        BENCH.run(resume_args(root))
    assert before == directory_bytes(root)


def test_complete_resume_needs_no_key_and_writes_nothing(tmp_path, monkeypatch):
    from core import storage
    root = saved_run(tmp_path / 'run')
    before = directory_bytes(root)
    monkeypatch.setattr(storage, 'get_api_key', lambda: pytest.fail('Complete suite needs no API key'))
    assert BENCH.run(resume_args(root)) == 0
    assert before == directory_bytes(root)
