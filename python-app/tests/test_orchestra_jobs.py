from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

@pytest.fixture(autouse=True)
def isolated_model_catalog(tmp_path, monkeypatch):
    # These are offline staging/denial tests, not compatibility tests of the
    # operator's current model pool. Do not read or mutate their settings.
    from core import storage, budget, services
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(budget, "FREE_MODELS", dict(budget._BUNDLED_FREE_MODELS))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected provider request"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected provider request"))


def test_direct_provider_engine_rejected():
    from core.research_engines import validate_engine_request
    with pytest.raises(ValueError,match='engine'):
        validate_engine_request({'schema':1,'engine':'paper_orchestra_native'})

def test_consent_and_fresh_staging(tmp_path):
    from orchestra_fixtures import orchestra_request
    from core.orchestra_jobs import stage_orchestra_inputs
    request=orchestra_request(tmp_path)
    with pytest.raises(PermissionError):stage_orchestra_inputs(request,tmp_path,tmp_path/'denied')
    request['execution_consent']=True
    output=tmp_path/'staged';record=stage_orchestra_inputs(request,tmp_path,output)
    assert 'raw_materials/experimental_log.md' in record['files']
    assert not any('gold' in p or '.env' in p for p in record['files'])
    assert '0.125' in (output/'raw_materials/experimental_log.md').read_text()
    with pytest.raises(ValueError):stage_orchestra_inputs(request,tmp_path,output)

@pytest.mark.parametrize('bad',['paid','mode','gold','hash'])
def test_invalid_request_denied_before_staging(tmp_path,bad):
    from orchestra_fixtures import orchestra_request
    from core.research_engines import validate_engine_request
    r=orchestra_request(tmp_path)
    if bad=='paid':r['models']['writer']='openai/gpt-4o'
    if bad=='mode':r['mode']='new_experiment'
    if bad=='gold':r['artifacts'].append({'path':'gold/original_paper.pdf','sha256':'0'*64,'kind':'raw'})
    if bad=='hash':r['registry_sha256']='0'*64
    with pytest.raises((ValueError,PermissionError)):validate_engine_request(r)
