"""Local fixed-regression measurement handoff. Data validation, not attestation.

The imported bytes are never executed. A portable receipt verifies field
and byte consistency plus a deterministic numeric replay. Its unkeyed digests
cannot authenticate the host, dataset author, or historical container run.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import csv
from decimal import Decimal
import io
import json
import math
from pathlib import Path
import random
import re
from statistics import fmean

from . import _sealed_experiment_inputs as Seal
from . import research_project as P

KIND = 'ai-labs-fixed-csv-regression-result-v1'
RECIPE = 'csv-linear-regression-v1'
CAPS = {'dataset': Seal.DATA_CAP, 'parameters': 4096, 'input_manifest': 4096,
        'output_manifest': 16384, 'metrics': 16384}
_METRIC_KEYS = ('mse', 'mae', 'r2', 'mean_baseline_mse', 'mean_baseline_mae')
_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')
_HEX = re.compile(r'[a-f0-9]{64}')
_JOB = re.compile(r'experiment-[a-f0-9]{32}')
_LABEL = re.compile(r'[\w .(),+\-/^]{1,100}')
_SPLIT = 'seeded random holdout, not suitable for time-ordered evaluation'


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _object(data):
    # Reuse the importer's strict duplicate-key/decimal parser. Delayed import
    # avoids the normal observation import creating a dependency cycle.
    from .research_import import _exact_json
    parsed = _exact_json(data.decode('utf-8', errors='strict'))
    _require(isinstance(parsed, dict), 'Expected a JSON object in the fixed result receipt.')
    return parsed


def _hash(value):
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _label(value, field):
    _require(isinstance(value, str) and value.strip() == value and _LABEL.fullmatch(value)
             and (field not in ('target unit', 'target_unit') or len(value) <= 32),
             f'Use a plain, bounded {field} label.')
    return value


def _blob(root: Path, rel: str, cap: int):
    with P.unlinked(root, rel).open('rb') as stream:
        data = stream.read(cap + 1)
    _require(0 < len(data) <= cap, f'Invalid fixed-run artifact size: {rel}')
    return data


def _metric_artifact(manifest, raw):
    artifacts = manifest.get('artifacts')
    _require(isinstance(artifacts, list) and all(isinstance(a, dict) for a in artifacts),
             'Invalid fixed-run artifact inventory.')
    matches = [a for a in artifacts if a.get('path') == 'metrics.json']
    _require(len(matches) == 1 and matches[0].get('sha256') == P.sha(raw)
             and type(matches[0].get('bytes')) is int and matches[0]['bytes'] == len(raw),
             'Fixed-run metrics.json does not match the artifact inventory.')
    return matches[0]


def _replay(data, parameters):
    _require(set(parameters) == {'feature', 'target', 'seed', 'test_percent'},
             'Unexpected fixed-run parameters.')
    seed, ratio = parameters['seed'], parameters['test_percent']
    _require(type(seed) is int and 0 <= seed <= 65535 and type(ratio) is int and 10 <= ratio <= 40,
             'Invalid seed or holdout percentage.')
    reader = csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
    headers = next(reader, [])
    x_name, y_name = parameters['feature'], parameters['target']
    _require(2 <= len(headers) <= 24 and len(set(headers)) == len(headers)
             and x_name != y_name and x_name in headers and y_name in headers,
             'Selected fixed-run CSV columns do not match.')
    x_col, y_col = headers.index(x_name), headers.index(y_name)
    rows = []
    for record in reader:
        _require(len(rows) < 10000 and len(record) == len(headers), 'Invalid fixed-run CSV shape.')
        fields = [record[x_col].strip(), record[y_col].strip()]
        _require(all(len(value) <= 64 and _NUMBER.fullmatch(value) for value in fields),
                 'Non-numeric value in the selected CSV columns.')
        x, y = map(float, fields)
        _require(all(math.isfinite(v) and abs(v) <= 1e12 for v in (x, y)),
                 'Out-of-bounds numeric value in the selected CSV columns.')
        rows.append((x, y))
    _require(len(rows) >= 8, 'Insufficient fixed-run CSV rows.')
    indices = list(range(len(rows)))
    random.Random(seed).shuffle(indices)
    n_test = max(2, len(rows) * ratio // 100)
    test, train = ([rows[i] for i in selection] for selection in (indices[:n_test], indices[n_test:]))
    x_bar, y_bar = (fmean(pair[column] for pair in train) for column in (0, 1))
    denominator = math.fsum((x - x_bar) ** 2 for x, _ in train)
    slope = math.fsum((x - x_bar) * (y - y_bar) for x, y in train) / denominator if denominator else 0.0
    intercept = y_bar - slope * x_bar
    errors = [slope * x + intercept - y for x, y in test]
    baseline = [y_bar - y for _, y in test]
    test_y_bar = fmean(y for _, y in test)
    spread = math.fsum((y - test_y_bar) ** 2 for _, y in test)
    residual = math.fsum(e ** 2 for e in errors)
    return {
        'schema': 1, 'recipe': RECIPE, 'seed': seed, 'test_percent': ratio,
        'train_rows': len(train), 'test_rows': n_test, 'row_order_split': _SPLIT,
        'slope': slope, 'intercept': intercept, 'constant_train_feature': denominator == 0,
        'mse': residual / n_test, 'mae': fmean(abs(e) for e in errors),
        'r2': 1.0 - residual / spread if spread else None,
        'mean_baseline_mse': fmean(e ** 2 for e in baseline),
        'mean_baseline_mae': fmean(abs(e) for e in baseline),
    }


def _validate(bundle):
    fields = {'kind', 'schema', 'job_id', 'image_digest', 'job_result_sha256',
              'dataset_label', 'target_unit', 'snapshots', 'sha256'}
    _require(isinstance(bundle, dict) and set(bundle) == fields
             and bundle['kind'] == KIND and type(bundle['schema']) is int and bundle['schema'] == 1,
             'Unknown fixed-regression handoff schema.')
    digest = bundle['sha256']
    _require(_hash(digest) and P.sha({k:v for k,v in bundle.items() if k != 'sha256'}) == digest,
             'Fixed-regression handoff digest mismatch.')
    from .experiment_profiles import EXPERIMENT_PROFILES
    _require(isinstance(bundle['job_id'], str) and _JOB.fullmatch(bundle['job_id'])
             and bundle['image_digest'] in {p.image_digest for p in EXPERIMENT_PROFILES}
             and _hash(bundle['job_result_sha256']), 'Unknown fixed-run identity or pinned image.')
    dataset, unit = (_label(bundle[key], key) for key in ('dataset_label', 'target_unit'))
    packed = bundle['snapshots']
    _require(isinstance(packed, dict) and set(packed) == set(CAPS), 'Unexpected fixed-run snapshot fields.')
    snapshots = {}
    for key, cap in CAPS.items():
        value = packed[key]
        _require(isinstance(value, str) and 0 < len(value) <= ((cap + 2) // 3) * 4,
                 f'Invalid encoded {key} size.')
        try:
            data = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f'Invalid encoded fixed-run {key}.') from exc
        _require(0 < len(data) <= cap, f'Invalid fixed-run {key} size.')
        snapshots[key] = data
    input_manifest = _object(snapshots['input_manifest'])
    _require(input_manifest.get('schema') == 1 and input_manifest.get('files') == {
        'experiment.py': Seal.CSV_RECIPE_SHA256,
        'data/dataset.csv': P.sha(snapshots['dataset']),
        'data/parameters.json': P.sha(snapshots['parameters']),
    }, 'Fixed-run input snapshot or recipe digest mismatch.')
    output_manifest = _object(snapshots['output_manifest'])
    runtime = output_manifest.get('runtime_observation')
    _require(output_manifest.get('schema') == 1 and output_manifest.get('status') == 'completed'
             and type(output_manifest.get('returncode')) is int and output_manifest['returncode'] == 0
             and isinstance(runtime, dict) and runtime.get('uid') == runtime.get('gid') == 65534
             and runtime.get('network_interfaces') == ['lo'],
             'Output receipt does not describe a completed unprivileged offline worker.')
    artifact = _metric_artifact(output_manifest, snapshots['metrics'])
    parameters = _object(snapshots['parameters'])
    actual = _object(snapshots['metrics'])
    replay = _replay(snapshots['dataset'], parameters)
    _require(set(actual) == set(replay), 'Missing or extra fixed metric fields.')
    for key, expected in replay.items():
        value = actual[key]
        if type(expected) is float:
            ok = (type(value) in (int, Decimal) and math.isfinite(float(value))
                  and math.isclose(float(value), expected, rel_tol=5e-13, abs_tol=1e-20))
        else:
            ok = type(value) is type(expected) and value == expected
        _require(ok, f'Fixed metric {key} does not match deterministic local replay.')
    provenance = {
        'kind': KIND, 'job_id': bundle['job_id'], 'image_digest': bundle['image_digest'],
        'job_result_sha256': bundle['job_result_sha256'], 'metrics_sha256': artifact['sha256'],
        'input_sha256': P.sha(snapshots['dataset']), 'parameters_sha256': P.sha(snapshots['parameters']),
        'output_manifest_sha256': P.sha(snapshots['output_manifest']),
        'recipe_sha256': Seal.CSV_RECIPE_SHA256, 'handoff_sha256': digest,
        'feature': parameters['feature'], 'target': parameters['target'],
        'seed': replay['seed'], 'test_percent': replay['test_percent'],
        'train_rows': replay['train_rows'], 'test_rows': replay['test_rows'],
        'verification': 'receipt_consistency_and_numeric_replay_only',
        'historical_execution_attested': False,
    }
    return dataset, unit, actual, provenance


def export_job(job_root, *, dataset_label, target_unit):
    """Read only a named local fixed job. Never starts a container or signs approval."""
    root = Path(job_root).absolute()
    spec = _object(_blob(root, 'spec.json', 16384))
    result_data = _blob(root, 'job_result.json', 65536)
    result = _object(result_data)
    _require(spec.get('schema') == result.get('schema') == 1 and spec.get('kind') == result.get('kind') == 'experiment'
             and spec.get('job_id') == result.get('job_id') == root.name
             and spec.get('image_digest') == result.get('image_digest') and result.get('status') == 'completed'
             and result.get('cleanup_verified') is True and result.get('network') == 'none'
             and result.get('host_fallback') is False and type(result.get('returncode')) is int
             and result['returncode'] == 0, 'Run is not an eligible completed isolated job.')
    _require(P.sha(_blob(root, 'inputs/experiment.py', Seal.SIZES['experiment.py'])) == Seal.CSV_RECIPE_SHA256,
             'Job code is not the built-in fixed regression recipe.')
    paths = {'dataset': 'inputs/data/dataset.csv', 'parameters': 'inputs/data/parameters.json',
             'input_manifest': 'inputs/job.json', 'output_manifest': 'outputs/manifest.json',
             'metrics': 'outputs/metrics.json'}
    raw = {key: _blob(root, path, CAPS[key]) for key, path in paths.items()}
    _metric_artifact(result, raw['metrics'])
    bundle = {
        'schema': 1, 'kind': KIND, 'job_id': root.name, 'image_digest': spec['image_digest'],
        'job_result_sha256': P.sha(result_data), 'dataset_label': _label(dataset_label, 'dataset'),
        'target_unit': _label(target_unit, 'target unit'),
        'snapshots': {key: base64.b64encode(value).decode('ascii') for key, value in raw.items()},
    }
    bundle['sha256'] = P.sha(bundle)
    _validate(bundle)
    return bundle


def observations(bundle):
    """Produce canonical typed rows with metric-byte provenance, not trusted origin."""
    dataset, unit, metrics, provenance = _validate(bundle)
    units = {'mse': unit + '^2', 'mae': unit, 'r2': 'dimensionless'}
    result = []
    for name in _METRIC_KEYS:
        baseline = name.startswith('mean_baseline_')
        metric = name.removeprefix('mean_baseline_')
        value = metrics[name]
        model = 'Train-mean baseline' if baseline else 'One-feature ordinary least squares'
        result.append(({
            'id': bundle['job_id'] + '-' + ('base-' if baseline else '') + metric,
            'experiment_id': RECIPE, 'run_id': bundle['job_id'], 'method': model,
            'dataset': dataset, 'split': 'held-out random split',
            'metric': metric.upper() if metric != 'r2' else 'R²',
            'value': None if value is None else str(value), 'unit': units[metric],
            'direction': 'higher' if metric == 'r2' else 'lower',
            'conditions': {'software': RECIPE, 'model': model, 'precision': 'Python float', 'seed': metrics['seed']},
            'trial_status': 'excluded' if value is None else 'succeeded',
            'reason': 'Held-out target is constant; R² is undefined.' if value is None else None,
            'aggregation': 'raw',
        }, {'json_pointer': '/snapshots/metrics', 'decoded_metric_pointer': '/' + name,
             'fixed_regression': provenance}))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--dataset-label', required=True)
    parser.add_argument('--target-unit', required=True)
    args = parser.parse_args(argv)
    try:
        packet = export_job(args.job_root, dataset_label=args.dataset_label, target_unit=args.target_unit)
        destination = P.unlinked(args.output.absolute().parent, args.output.name)
        _require(destination.suffix.lower() == '.json', 'Handoff output must be a new .json file.')
        with destination.open('xb') as stream:
            stream.write(P.canonical(packet))
    except (OSError, ValueError, TypeError, KeyError, csv.Error, OverflowError) as error:
        parser.exit(2, f'Fixed regression handoff blocked: {error}\n')
    print('Handoff SHA-256:', packet['sha256'])
    print('Historical execution is not attested; observation review and sharing remain separate.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
