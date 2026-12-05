"""Retain the actual rate-limit layer without secrets or invented quota causes."""
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, services, storage
from core.crew import Crew, CrewError
from core.run_budget import RunBudget

MODEL = "nvidia/nemotron-3.5-super-vl:free"
KEY = "offline-private-credential"
MESSAGES = [{"role": "user", "content": "Reply OK"}]


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "BUDGET", budget.Budget())
    monkeypatch.setattr(services.requests, "get", Mock(side_effect=AssertionError("Unexpected HTTP")))
    monkeypatch.setattr(services.requests, "post", Mock(side_effect=AssertionError("Unexpected HTTP")))


def response(body, status=429, **headers):
    result = services.requests.Response()
    result.status_code = status
    result._content = json.dumps(body).encode()
    result._content_consumed = True
    result.headers.update(headers)
    return result


def shared_pool_error():
    return {"error": {"code": 429, "message": "Provider returned error", "metadata": {
        "provider_name": "Particle AI", "provider_error_code": "rate_limited",
        "limit_source": "upstream_provider_shared_pool", "is_byok": False,
        "raw": "private-upstream-body " + KEY,
        "headers": {"Authorization": "Bearer " + KEY}, "secret": "private-value"}}}


@pytest.mark.parametrize("name", ["Retry-After", "retry-after", "RETRY-AFTER"])
def test_retry_delay_survives_header_case_in_saved_diagnostics(name):
    with pytest.raises(services.ProviderRateLimitError) as raised:
        services._raise_http_error(429, json.dumps(shared_pool_error()), headers={name: "1"})
    assert raised.value.retry_after == raised.value.diagnostic["retry_after_seconds"] == 1


def test_upstream_429_keeps_source_retry_delay_and_unknown_usage(monkeypatch):
    post = Mock(return_value=response(shared_pool_error(), **{"Retry-After": "1", "X-Request-ID": "req-123"}))
    monkeypatch.setattr(services.requests, "post", post)
    stats = {}
    ledger = RunBudget(10000, 1)
    with pytest.raises(services.ProviderRateLimitError) as raised:
        services.chat_complete(MESSAGES, KEY, MODEL, max_tokens=64, stats=stats,
                               production_budget=ledger)
    diagnostic = stats["provider_error"]
    assert diagnostic["http_status"] == diagnostic["code"] == 429
    assert diagnostic["message"] == "Provider returned error"
    assert diagnostic["provider"] == "Particle AI"
    assert diagnostic["provider_error_code"] == "rate_limited"
    assert diagnostic["limit_source"] == "upstream_provider_shared_pool"
    assert diagnostic["request_id"] == "req-123"
    assert raised.value.retry_after == diagnostic["retry_after_seconds"] == 1
    assert raised.value.diagnostic == diagnostic
    assert "shared free pool" in str(raised.value) and "out of quota" not in str(raised.value)
    assert post.call_count == ledger.snapshot()["requests"] == 1
    assert ledger.snapshot()["actual_tokens"] is None
    assert ledger.snapshot()["remaining_tokens"] < ledger.max_tokens
    saved = json.dumps(stats) + str(raised.value)
    for secret in (KEY, "private-upstream-body", "private-value", "Authorization"):
        assert secret not in saved


def test_gateway_headers_survive_without_guessing_the_limiting_period(monkeypatch):
    headers = {"retry-after": "45", "x-ratelimit-limit": "20", "x-ratelimit-remaining": "0",
               "x-ratelimit-reset": "1796396000000"}
    post = Mock(return_value=response({"error": {"code": 429, "message": "Rate limit exceeded",
        "metadata": {"error_type": "rate_limit_exceeded"}}}, **headers))
    monkeypatch.setattr(services.requests, "post", post)
    stats = {}
    with pytest.raises(services.ProviderRateLimitError) as raised:
        services.chat_complete(MESSAGES, KEY, MODEL, stats=stats)
    assert stats["provider_error"]["rate_limit"] == {"limit": "20", "remaining": "0", "reset": "1796396000000"}
    assert raised.value.retry_after == 45
    assert "provider" not in stats["provider_error"]
    assert "upstream" not in str(raised.value) and "daily" not in str(raised.value)


def test_error_messages_and_allowlisted_metadata_are_bounded_and_redacted(monkeypatch):
    body = shared_pool_error()
    body["error"]["message"] = f"Bearer {KEY}; api_key=another-private; " + "x" * 3000
    body["error"]["metadata"]["provider_code"] = "sk-provider-secret"
    monkeypatch.setattr(services.requests, "post", Mock(return_value=response(body)))
    stats = {}
    with pytest.raises(services.ProviderRateLimitError) as raised:
        services.chat_complete(MESSAGES, KEY, MODEL, stats=stats)
    assert len(stats["provider_error"]["message"]) <= 240
    saved = json.dumps(stats) + str(raised.value)
    for secret in (KEY, "another-private", "sk-provider-secret", "private-upstream-body", "private-value"):
        assert secret not in saved
    assert "[redacted]" in saved


def test_choice_level_error_cannot_promote_partial_content_to_success(monkeypatch):
    error = shared_pool_error()["error"]
    body = {"id": "gen-choice-error", "provider": "Particle AI", "choices": [{
        "message": {"content": "Partial answer"}, "finish_reason": "error", "error": error}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 2}}
    monkeypatch.setattr(services.requests, "post", Mock(return_value=response(body, status=200)))
    ledger = RunBudget(10000, 1)
    stats = {}
    with pytest.raises(services.ProviderRateLimitError):
        services.chat_complete(MESSAGES, KEY, MODEL, stats=stats, production_budget=ledger)
    assert stats["provider_error"]["http_status"] == 200
    assert stats["provider_error"]["code"] == 429
    assert stats["provider_error"]["request_id"] == "gen-choice-error"
    assert ledger.snapshot()["actual_tokens"] == 14


def test_crew_persists_error_layer_without_retrying_beyond_its_cap(tmp_path, monkeypatch):
    post = Mock(return_value=response(shared_pool_error(), **{"Retry-After": "120"}))
    monkeypatch.setattr(services.requests, "post", post)
    crew = Crew("A bounded provider diagnostic", KEY, out_dir=tmp_path / "run", workspace_base=tmp_path,
                long_run=True, role_models={"writer": [MODEL]}, power_step_timeout=5,
                production_budget=RunBudget(10000, 1))
    with pytest.raises(CrewError, match="rate-limit retry"):
        crew.ask("writer", "test", MESSAGES, want_tokens=64, max_try=1)
    records = list((crew.dir / "context").glob("response-*.json"))
    assert len(records) == post.call_count == crew.calls == 1
    record = json.loads(records[0].read_text(encoding="utf8"))
    assert record["outcome"] == "provider_busy"
    assert record["provider_error"]["limit_source"] == "upstream_provider_shared_pool"
    assert record["usage_complete"] is False
    assert "private-upstream-body" not in json.dumps(record)
