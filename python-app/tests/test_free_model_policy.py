"""The actual HTTP boundary must reject unsafe selections before sending data."""
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, config, services

MODEL = 'nvidia/nemotron-3.5-super-vl:free'
MESSAGES = [{'role': 'user', 'content': 'offline test'}]


@pytest.mark.parametrize('value', [None, '', True, False, 'NaN', 'Infinity', '-1', '0.01', [], {}])
def test_unknown_or_nonzero_prices_are_not_free(value):
    assert not budget._price_is_free({'prompt': value, 'completion': '0'})
    assert not budget._price_is_free({'prompt': '0', 'completion': value})


@pytest.mark.parametrize('pricing', [{}, None, {'prompt': '0'}, {'prompt': '0', 'completion': '0', 'request': '1'}])
def test_missing_or_extra_nonzero_prices_fail(pricing):
    assert not budget._price_is_free(pricing)


@pytest.mark.parametrize('value', ['0', '0.000000', 0, 0.0, '0e5'])
def test_explicit_zero_prices_are_free(value):
    assert budget._price_is_free({'prompt': value, 'completion': value})


@pytest.mark.parametrize('model', ['particle-ai/particle-1', 'openrouter/free', 'made-up/model:free',
                                  ' ' + MODEL, MODEL + ' ', MODEL + ':nitro',
                                  'minimax/minimax-m3.1-flash:free', None])
@pytest.mark.parametrize('stream', [False, True])
def test_invalid_selection_never_reaches_http(monkeypatch, model, stream):
    post = Mock()
    monkeypatch.setattr(services.requests, 'post', post)
    with pytest.raises(ValueError):
        services._post(MESSAGES, 'offline', model, 64, stream)
    post.assert_not_called()


@pytest.mark.parametrize('endpoint', ['https://example.test/api/v1/chat/completions',
                                     'http://openrouter.ai/api/v1/chat/completions',
                                     config.OPENROUTER_ENDPOINT + '?redirect=1'])
def test_changed_endpoint_never_receives_credentials(monkeypatch, endpoint):
    monkeypatch.setattr(config, 'OPENROUTER_ENDPOINT', endpoint)
    post = Mock()
    monkeypatch.setattr(services.requests, 'post', post)
    with pytest.raises(ValueError, match='endpoint'):
        services._post(MESSAGES, 'offline', MODEL, 64, False)
    post.assert_not_called()


def test_vision_capability_is_required():
    from core.model_policy import require_free_model
    assert require_free_model(MODEL, vision=True) is budget.FREE_MODELS[MODEL]
    with pytest.raises(ValueError, match='vision'):
        require_free_model('cohere/north-mini-code:free', vision=True)


@pytest.mark.parametrize('stream', [True, False])
def test_accepted_request_caps_all_provider_prices_and_redirects(monkeypatch, stream):
    post = Mock()
    monkeypatch.setattr(services.requests, 'post', post)
    services._post(MESSAGES, 'offline', MODEL, 64, stream)
    body = post.call_args.kwargs['json']
    assert body['model'] == MODEL and 'models' not in body
    assert body['provider']['max_price'] == {'prompt': 0, 'completion': 0, 'request': 0, 'image': 0}
    assert post.call_args.kwargs['allow_redirects'] is False


def test_discovery_rejects_minimax_and_bad_pricing():
    rows = [{'id': 'minimax/new:free', 'context_length': 10000, 'pricing': {'prompt': '0', 'completion': '0'}},
            {'id': 'vendor/bad:free', 'context_length': 10000, 'pricing': {'prompt': None, 'completion': '0'}},
            {'id': 'vendor/good:free', 'context_length': 10000, 'pricing': {'prompt': '0', 'completion': '0'}}]
    assert set(budget.discover_free_models(lambda: {'data': rows})) == {'vendor/good:free'}


def test_vision_message_cannot_bypass_capability_check(monkeypatch):
    post = Mock()
    monkeypatch.setattr(services.requests, 'post', post)
    with pytest.raises(ValueError, match='vision'):
        services._post([{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AA=='}}]}],
                       'offline', 'cohere/north-mini-code:free', 64, False)
    post.assert_not_called()


def test_decisions_obeys_same_policy(monkeypatch):
    post = Mock()
    monkeypatch.setattr(services.requests, 'post', post)
    with pytest.raises(ValueError):
        services.decide_call('minimax/anything:free', {}, {}, 'offline')
    post.assert_not_called()
    post.return_value.status_code = 200
    post.return_value.json.return_value = {'answers': {}}
    services.decide_call(MODEL, {}, {}, 'offline')
    assert post.call_args.kwargs['json']['provider']['max_price']['request'] == 0
    assert post.call_args.kwargs['allow_redirects'] is False
