"""Offline tests for the sealed-result-to-existing-results writing handoff."""
import base64
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import fixed_regression_handoff as F, research_project as P, crew_research as CR
from core import manuscript_contract as M, research_results as R, research_sharing as S
from core import experiment_profiles as Profiles, venue_profiles as V


def packed(value):
    data = value if isinstance(value, bytes) else P.canonical(value)
    return base64.b64encode(data).decode('ascii')


def unpacked(value):
    return json.loads(base64.b64decode(value))


def rehash(packet):
    packet.pop('sha256', None)
    packet['sha256'] = P.sha(packet)
    return packet


@pytest.fixture
def package():
    data = b'x,y\n' + b''.join(f'{i},{2*i+1}\n'.encode() for i in range(16))
    parameters = {'feature': 'x', 'target': 'y', 'seed': 42, 'test_percent': 25}
    metrics = F._replay(data, parameters)
    manifest = {'schema': 1, 'status': 'completed', 'returncode': 0,
                'runtime_observation': {'uid': 65534, 'gid': 65534, 'network_interfaces': ['lo']},
                'artifacts': [{'path': 'metrics.json', 'sha256': P.sha(P.canonical(metrics)),
                               'bytes': len(P.canonical(metrics))}]}
    return rehash({
        'schema': 1, 'kind': F.KIND, 'job_id': 'experiment-' + 'a' * 32,
        'image_digest': Profiles.STDLIB_IMAGE, 'job_result_sha256': 'c' * 64,
        'dataset_label': 'Synthetic line test fixture', 'target_unit': 'cm',
        'snapshots': {
            'dataset': packed(data), 'parameters': packed(parameters), 'metrics': packed(metrics),
            'input_manifest': packed({'schema': 1, 'files': {
                'experiment.py': F.Seal.CSV_RECIPE_SHA256,
                'data/dataset.csv': P.sha(data), 'data/parameters.json': P.sha(P.canonical(parameters)),
            }}),
            'output_manifest': packed(manifest),
        },
    })


def bundle(tmp_path, package, role='measurements'):
    (tmp_path/'metrics.json').write_bytes(P.canonical(package))
    project = P.validate_project({
        'schema': 1, 'project_id': 'fixed-fixture', 'question': 'What were the recorded holdout errors?',
        'mode': 'paper_from_existing_results', 'materials': [{'id': 'fixed-metrics', 'role': role, 'path': 'metrics.json'}],
    })
    inventory, registry = CR.prepare_bundle(project, tmp_path, tmp_path/'run')
    return project, inventory, registry


def test_fixed_bundle_reaches_existing_results_without_grants(tmp_path, package):
    project, inventory, registry = bundle(tmp_path, package)
    rows = registry['observations']
    assert len(rows) == 5 and all(r['origin'] == 'user_reported' for r in rows)
    assert [r['unit'] for r in rows] == ['cm^2', 'cm', 'dimensionless', 'cm^2', 'cm']
    assert {r['run_id'] for r in rows} == {package['job_id']}
    for row in rows:
        assert row['binding']['sha256'] == inventory['materials'][0]['sha256']
        binding = row['binding']['location']['fixed_regression']
        assert binding['handoff_sha256'] == package['sha256']
        assert binding['historical_execution_attested'] is False
    table = R.render_observations(registry, [r['id'] for r in rows])
    assert 'Metrics SHA-256' in table and package['job_id'] in table
    assert 'historical execution is not attested' in table
    with pytest.raises(PermissionError):
        S.provider_projection(project, inventory, registry, None, S.empty_store(), recipient='openrouter')
    assert not (tmp_path/'research_approval.json').exists()


@pytest.mark.parametrize('mutation', ['metrics', 'same_hash_metrics', 'same_hash_forged', 'input', 'recipe', 'nonzero'])
def test_malformed_or_rehashed_incorrect_values_do_not_import(tmp_path, package, mutation):
    p = copy.deepcopy(package); s = p['snapshots']
    metrics = unpacked(s['metrics']); output = unpacked(s['output_manifest'])
    if mutation in ('metrics', 'same_hash_metrics', 'same_hash_forged'):
        metrics['mse'] = 123.0
        s['metrics'] = packed(metrics)
    if mutation == 'same_hash_forged':
        output['artifacts'][0].update(bytes=len(P.canonical(metrics)), sha256=P.sha(P.canonical(metrics)))
        s['output_manifest'] = packed(output)
    if mutation == 'input':
        s['dataset'] = packed(b'x,y\n8,9\n')
    if mutation == 'recipe':
        inputs = unpacked(s['input_manifest'])
        inputs['files']['experiment.py'] = 'f' * 64
        s['input_manifest'] = packed(inputs)
    if mutation == 'nonzero':
        output['returncode'] = 1
        s['output_manifest'] = packed(output)
    if mutation != 'metrics':
        rehash(p)
    _, _, registry = bundle(tmp_path, p)
    assert not registry['observations']
    assert any(i['code'] == 'parse_error' and i['severity'] == 'error' for i in registry['issues'])
    if mutation == 'same_hash_forged':
        assert any('deterministic local replay' in i['message'] for i in registry['issues'])


def test_fixed_package_requires_measurement_role(tmp_path, package):
    _, _, registry = bundle(tmp_path, package, role='experiment_log')
    assert not registry['observations'] and registry['issues'][0]['code'] == 'parse_error'


def test_canonical_table_and_exact_number_policy(tmp_path, package):
    _, inventory, registry = bundle(tmp_path, package)
    rows = registry['observations']
    chosen = [r['id'] for r in rows]
    # Unit-test-only approval structure; never saved or attributed to a user.
    test_approval = R.approve_registry(registry, chosen, reviewer='Offline test fixture only',
        approved_at='2026-12-20T00:00:00+00:00', inventory_sha256=inventory['sha256'])
    contributions = M.validate_contributions([], set(), set(chosen))
    c = M.bind_sections({'sections': []}, contributions, registry, test_approval, V.resolve_profile('generic'))
    marker = '<!-- labs-table:results -->'
    sid, val = rows[0]['id'], rows[0]['value']
    exact = f'One-feature ordinary least squares had held-out MSE {val} cm^2 [observation:{sid}].'
    report = M.replace_bound_tables('# Offline test draft\n\n## Results\n\n'+marker+'\n\n'+exact, c['tables'])
    findings = M.check_numeric_bindings(report, registry, c)
    assert findings['passed'] and findings['checked'] == 2
    for wrong, code in [
        (exact.replace(val, '0.5', 1), 'unresolved_fixed_experiment_value'),
        (exact.replace('MSE', 'MAE'), 'fixed_experiment_metric_mismatch'),
        (exact.replace('cm^2', 'cm'), 'fixed_experiment_unit_mismatch'),
        (exact.replace('One-feature ordinary least squares', 'Train-mean baseline'), 'fixed_experiment_method_mismatch'),
        ('The experiment achieved 95% accuracy.', 'unresolved_fixed_experiment_value'),
        ('The experiment improved by 20%.', 'unresolved_fixed_experiment_value'),
    ]:
        changed = report.replace(exact, wrong)
        found = M.check_numeric_bindings(changed, registry, c)
        assert not found['passed'] and code in {i['code'] for i in found['issues']}


def test_regular_unverified_json_stays_reported_without_fixed_binding(tmp_path):
    from research_fixtures import observation
    raw = observation()
    raw.pop('binding')
    _, _, registry = bundle(tmp_path, {'observations': [raw]})
    row, = registry['observations']
    assert row['origin'] == 'user_reported'
    assert row['binding']['location'] == {'json_pointer': '/observations/0'}
