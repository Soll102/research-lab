from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark_fixtures import BENCH, saved_run


def test_packets_include_numbered_registries_and_counterbalance(tmp_path):
    from benchmarks.labs.comparison import compare_runs
    a, b = saved_run(tmp_path / 'a'), saved_run(tmp_path / 'b', variant='single-pass')
    out = tmp_path / 'comparison'
    result = compare_runs(a, b, out)
    assert result['controlled_ablation_verified'] and not result['matched_engine_study_verified']
    assert result['actual_token_matched'] is True
    for sid in ['attention-sparse', 'attention-dense']:
        for label in ['A', 'B']:
            assert (out / f'review/{sid}/{label}.md').is_file()
            assert BENCH.read(out / f'review/{sid}/{label}.sources.json')
    sparse = BENCH.read(out / 'private/attention-sparse.json')
    dense = BENCH.read(out / 'private/attention-dense.json')
    assert sparse['A'] != dense['A']
    for path in (out / 'review').rglob('*'):
        if path.is_file():
            text = path.read_text(encoding='utf8')
            assert str(a) not in text and str(b) not in text and 'particle-ai/' not in text
    with pytest.raises(ValueError, match='human decisions'):
        compare_runs(a, b, out)


@pytest.mark.parametrize('variant', ['labs', 'single-pass'])
def test_controlled_comparison_requires_different_variants(tmp_path, variant):
    from benchmarks.labs.comparison import compare_runs

    left = saved_run(tmp_path / 'a', variant=variant)
    right = saved_run(tmp_path / 'b', variant=variant)
    for other in (left, right):
        with pytest.raises(ValueError, match='same_variant'):
            compare_runs(left, other, tmp_path / 'strict')
        assert not (tmp_path / 'strict').exists()
    result = compare_runs(left, right, tmp_path / 'descriptive', profile='descriptive')
    assert 'same_variant' in result['mismatch_codes']
    assert not result['controlled_ablation_verified']


def test_generation_mismatch_requires_explicit_descriptive(tmp_path):
    from benchmarks.labs.comparison import compare_runs
    from benchmarks.labs.provenance import identity_sha256
    a, b = saved_run(tmp_path / 'a'), saved_run(tmp_path / 'b')
    result = BENCH.read(b / 'results.json')
    manifest = result['manifest']
    manifest['generation']['environment']['python'] = 'different'
    manifest['generation_sha256'] = identity_sha256(manifest['generation'])
    for row in result['cases']:
        row['generation_sha256'] = manifest['generation_sha256']
        row['execution_receipt']['generation_sha256'] = manifest['generation_sha256']
        row['execution_receipt_sha256'] = identity_sha256(row['execution_receipt'])
        BENCH.write(b / row['attempt_rel'] / 'execution_receipt.json', row['execution_receipt'])
    BENCH.write(b / 'manifest.json', manifest)
    BENCH.write(b / 'results.json', result)
    with pytest.raises(ValueError, match='generation'):
        compare_runs(a, b, tmp_path / 'strict')
    assert not (tmp_path / 'strict').exists()
    descriptive = compare_runs(a, b, tmp_path / 'descriptive', profile='descriptive')
    assert not descriptive['controlled_ablation_verified']
    assert 'generation' in descriptive['mismatch_codes']


def test_even_descriptive_refuses_changed_artifact(tmp_path):
    from benchmarks.labs.comparison import compare_runs
    a, b = saved_run(tmp_path / 'a'), saved_run(tmp_path / 'b')
    (b / 'cases/attention-dense/benchmark_report.md').write_text('changed', encoding='utf8')
    with pytest.raises(ValueError, match='report'):
        compare_runs(a, b, tmp_path / 'out', profile='descriptive')
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('right,matched', [(94000, False), (95000, True), (100000, True), (0, False), (None, False)])
def test_resource_match_uses_actual_positive_complete_usage(right, matched):
    from benchmarks.labs.comparison import resource_match, _paired_token_match
    def usage(n):
        return {'max_tokens': 100000, 'usage_complete': n is not None, 'over_budget': False, 'actual_tokens': n}
    assert resource_match(usage(100000), usage(right))['actual_token_matched'] is matched
    pairs = [{'resources': resource_match(usage(100000), usage(n))} for n in (100000, right)]
    assert _paired_token_match(pairs) is (matched if right else None)
    assert _paired_token_match([*pairs, {'status': 'pending_pair'}]) is None
    bad = {**usage(99000), 'over_budget': True}
    assert not resource_match(usage(100000), bad)['equal_production_token_budget']


def test_engine_study_cannot_be_falsely_certified(tmp_path):
    from benchmarks.labs.comparison import compare_runs
    with pytest.raises(ValueError, match='Release 4'):
        compare_runs(tmp_path / 'a', tmp_path / 'b', tmp_path / 'out', profile='matched_engine_study')


def test_same_model_and_rubric_with_changed_judge_prompt_is_not_matched(tmp_path):
    from benchmarks.labs.comparison import compare_runs
    a, b = saved_run(tmp_path / 'a'), saved_run(tmp_path / 'b')
    for root, prompt_hash in ((a, 'first-prompt'), (b, 'changed-prompt')):
        result = BENCH.read(root / 'results.json')
        for row in result['cases']:
            row['metrics']['independent_quality'] = {'rubric_version': 3, 'total': 60,
                'assessment_protocol': {'system_sha256': prompt_hash}}
            row['judge_provenance'] = {'model': 'same-evaluator:free'}
            BENCH.write(root / 'cases' / row['id'] / 'evaluation.json', row)
        BENCH.write(root / 'results.json', result)
    with pytest.raises(ValueError, match='review_protocol'):
        compare_runs(a, b, tmp_path / 'strict')
    descriptive = compare_runs(a, b, tmp_path / 'descriptive', profile='descriptive')
    assert not descriptive['controlled_ablation_verified']
