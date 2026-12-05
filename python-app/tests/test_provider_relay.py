"""Relay failures stop a run without inventing model failures or extra requests."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, services, storage
from core.crew import Crew, CrewError
from core.run_budget import RunBudget


def test_relay_diagnostic_excludes_raw_provider_metadata():
    body=json.dumps({'error':{'message':'Request path cannot be relayed','metadata':{'secret':'private'}}})
    with pytest.raises(services.ProviderRelayError,match='relay unavailable') as error:
        services._raise_http_error(400,body)
    assert 'private' not in str(error.value)


@pytest.mark.parametrize('status,body',[(400,'invalid JSON'),(400,'{"error":{"message":"Invalid parameter"}}'),
                                      (401,'{"error":{"message":"Request path cannot be relayed"}}')])
def test_other_errors_keep_their_existing_classification(status,body):
    with pytest.raises(RuntimeError) as error:
        services._raise_http_error(status,body)
    assert not isinstance(error.value,services.ProviderRelayError)


def test_real_transport_relay_stops_fallback_and_later_stage(tmp_path,monkeypatch):
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json')
    monkeypatch.setattr(budget,'BUDGET',budget.Budget())
    models=['nvidia/nemotron-3.5-super-vl:free','nvidia/nemotron-3.5-lightning:free']
    sent=[]
    def post(*args,**kwargs):
        sent.append(kwargs['json']['model'])
        r=services.requests.Response();r.status_code=400;r._content_consumed=True
        r._content=b'{"error":{"message":"Request path cannot be relayed","code":400}}'
        return r
    monkeypatch.setattr(services.requests,'post',post)
    crew=Crew('A relay fixture','fixture-key',out_dir=tmp_path/'run',workspace_base=tmp_path,
              long_run=True,role_models={'writer':models,'reviewer':models},
              production_budget=RunBudget(100000,4))
    for role in ('writer','reviewer'):
        with pytest.raises(CrewError,match='OpenRouter relay unavailable'):
            crew.ask(role,'benchmark',[{'role':'user','content':'Reply READY'}],want_tokens=100,
                     include_run_memory=False,include_workspace_context=False)
    assert sent==models[:1]
    usage=crew.production_budget.snapshot()
    assert usage['requests']==1 and usage['actual_tokens'] is None
    assert not crew._blocked_models and not crew._blocked_roles
    assert all(budget.BUDGET._cooldown_left(model)==0 for model in models)
