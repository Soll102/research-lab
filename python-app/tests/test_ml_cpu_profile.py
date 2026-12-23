"""Offline package-profile policy tests. No Docker/network/model invocation."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]/'tools'/'experiment_worker'/'ml_cpu'
spec=importlib.util.spec_from_file_location('ml_profile_prepare',ROOT/'prepare.py')
P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)

def manifest():return json.loads((ROOT/'wheel-manifest.json').read_text())

def test_frozen_complete_cpu_wheel_profile():
    m=manifest();rows=P.validate_manifest(m)
    assert len(rows)==10 and m['total_bytes']==81148608
    assert {r['name'] for r in rows}=={'numpy','scipy','scikit-learn','pandas','python-dateutil','pytz','tzdata','six','joblib','threadpoolctl'}
    for r in rows:
        assert ('cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64' in r['filename'] or '-none-any.whl' in r['filename'])
        assert f"{r['name']}=={r['version']} --hash=sha256:{r['sha256']}" in (ROOT/'requirements.lock').read_text()

@pytest.mark.parametrize('field,value',[('schema',2),('platform','linux/arm64'),('python_abi','cp314'),('base_image','python:latest'),('total_bytes',1)])
def test_wrong_profile_is_rejected(field,value):
    m=manifest();m[field]=value
    with pytest.raises(ValueError):P.validate_manifest(m)

@pytest.mark.parametrize('field,value',[('url','https://example.invalid/package.whl'),('sha256','unknown'),('bytes',0),('filename','not-a-wheel.txt')])
def test_invalid_wheel_metadata_is_rejected(field,value):
    m=manifest();m['wheels'][0][field]=value
    with pytest.raises(ValueError):P.validate_manifest(m)

def test_duplicate_wheel_is_rejected():
    m=manifest();m['wheels'].append(deepcopy(m['wheels'][0]))
    with pytest.raises(ValueError):P.validate_manifest(m)

def test_exact_file_identity(tmp_path):
    data=b'fixed harmless byte fixture';path=tmp_path/'fixture.whl';path.write_bytes(data)
    record={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
    assert P.verified(path,record)
    path.write_bytes(b'changed');assert not P.verified(path,record)

def test_build_is_pinned_and_binary_offline():
    text=(ROOT/'Dockerfile').read_text();base=manifest()['base_image']
    assert text.count('FROM '+base)==2
    for token in ('--no-index','--require-hashes','--only-binary=:all:','--no-compile','--no-cache-dir','USER 65534:65534'):
        assert token in text
    assert 'apt-get' not in text
    assert 'COPY --from=deps' in text
    assert 'org.ailabs.runtime="experiment-v1"' in text

def test_synthetic_source_passes_existing_preflight():
    from core.sandbox import scan_code
    text=(ROOT.parent/'examples'/'ml_cpu_smoke.py').read_text()
    assert scan_code(text)==[]
    assert "'is_benchmark': False" in text


def test_profile_catalog_is_fixed_and_matches_lock():
    from dataclasses import FrozenInstanceError
    from core.experiment_profiles import EXPERIMENT_PROFILES, ML_CPU_IMAGE
    assert len(EXPERIMENT_PROFILES)==2
    ml=next(p for p in EXPERIMENT_PROFILES if p.key=='ml-cpu')
    assert ml.image_digest==ML_CPU_IMAGE and len(ML_CPU_IMAGE)==71
    assert dict(ml.packages)=={r['name']:r['version'] for r in manifest()['wheels']}
    with pytest.raises(FrozenInstanceError):ml.key='changed'


def test_unrelated_context_data_refused_before_download(tmp_path):
    (tmp_path/'unrelated.txt').write_text('not a build input')
    with pytest.raises(ValueError, match='Unexpected build-context'):
        P.prepare(tmp_path,download=False)

def test_context_ignore_is_allowlisted():
    lines=(ROOT/'.dockerignore').read_text().splitlines()
    assert lines==['*','!Dockerfile','!requirements.lock','!runner.py','!wheelhouse/','!wheelhouse/*.whl']
