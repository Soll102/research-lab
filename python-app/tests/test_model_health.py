"""Sequential scan admission, persistent skips, runtime invalidation and recovery."""
import copy
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, config, model_catalog as C, model_health as H, services, storage
from core.run_budget import RunBudget

MODEL = config.DEFAULT_MODEL
NEW = "vendor/new:free"


def row(mid):
    return {"id": mid, "name": mid, "context_length": 32000,
            "top_provider": {"max_completion_tokens": 8192},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            "pricing": {"prompt": "0", "completion": "0"}}


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "FREE_MODELS", {MODEL: B.ModelInfo(MODEL, "Default", 32000, 8192)})
    monkeypatch.setattr(B, "ROLE_MODELS", {"writer": [MODEL], "coder": [MODEL]})
    monkeypatch.setattr(B, "_DEFAULT_ROLE_MODELS", copy.deepcopy(B.ROLE_MODELS))
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "get", Mock(side_effect=AssertionError("Unexpected HTTP")))
    monkeypatch.setattr(services.requests, "post", Mock(side_effect=AssertionError("Unexpected HTTP")))
    storage.set_setting("openrouter_key", "offline-private-key")


def sync(prober, rows=None):
    return C.sync_catalog(lambda: {"data": rows or [row(MODEL), row(NEW)]}, prober=prober)


def passed(info, key):
    return {"ok": True, "milliseconds": 20, "requests": 1}


def test_scan_tests_in_order_before_publication_and_skips_previous_passes():
    seen = []
    def probe(info, key):
        assert NEW not in B.FREE_MODELS
        seen.append(info.id)
        return passed(info, key)
    first = sync(probe)
    assert seen == first["tested"] == [MODEL, NEW]
    assert first["skipped"] == first["failed"] == []
    again = sync(lambda *a: pytest.fail("A previous healthy pass was tested again"))
    assert again["tested"] == [] and again["skipped"] == [MODEL, NEW]
    assert H.records()[NEW]["status"] == "passed"
    assert [event["event"] for event in H.records()[NEW]["history"]] == ["probe_passed", "scan_skipped"]
    assert NEW in H.log_text() and "scan_skipped" in H.log_text()


def test_failed_candidate_is_excluded_persists_and_is_tested_again_after_restart(monkeypatch):
    def probe(info, key):
        return {"ok": info.id == MODEL, "error": "upstream busy"}
    result = sync(probe)
    assert result["failed"] == [NEW] and NEW not in B.FREE_MODELS
    assert H.records()[NEW]["status"] == "failed"
    monkeypatch.setattr(B, "FREE_MODELS", {NEW: B.ModelInfo(NEW, "Stale", 32000, 8192)})
    assert C.restore_catalog() and set(B.FREE_MODELS) == {MODEL}
    seen = []
    result = sync(lambda info, key: (seen.append(info.id), passed(info, key))[1])
    assert seen == result["tested"] == [NEW]
    assert result["skipped"] == [MODEL] and NEW in B.FREE_MODELS


def test_all_failed_scan_stays_empty_on_restart_and_can_recover():
    result = sync(lambda *a: {"ok": False, "error": "busy"})
    assert result["count"] == 0 and B.FREE_MODELS == {}
    assert C.restore_catalog() and B.FREE_MODELS == {}
    assert all(not pool for pool in B.ROLE_MODELS.values())
    result = sync(passed)
    assert set(result["tested"]) == {MODEL, NEW} and set(B.FREE_MODELS) == {MODEL, NEW}


def test_runtime_error_marks_prior_pass_for_retest_and_success_does_not_erase_it(monkeypatch):
    sync(passed)
    body = {"error": {"code": 429, "message": "Busy", "metadata": {"limit_source": "upstream_provider_shared_pool"}}}
    response = services.requests.Response()
    response.status_code = 429
    response._content = json.dumps(body).encode()
    response._content_consumed = True
    monkeypatch.setattr(services.requests, "post", Mock(return_value=response))
    with pytest.raises(services.ProviderRateLimitError):
        services.chat_complete([{"role": "user", "content": "Q"}], "offline-private-key", MODEL)
    record = H.records()[MODEL]
    assert record["status"] == "needs_retest"
    assert record["last_runtime_error"]["provider_error"]["limit_source"] == "upstream_provider_shared_pool"
    assert not H.can_skip(B.FREE_MODELS[MODEL])
    result = sync(passed)
    assert result["tested"] == [MODEL] and result["skipped"] == [NEW]
    assert H.can_skip(B.FREE_MODELS[MODEL])


def test_changed_model_capabilities_require_a_new_probe():
    sync(passed)
    changed = row(NEW)
    changed["context_length"] = 64000
    result = sync(passed, [row(MODEL), changed])
    assert result["tested"] == [NEW] and result["skipped"] == [MODEL]


def test_failure_arriving_during_probe_cannot_be_overwritten_by_pass():
    sync(passed)
    H.record_runtime_failure(MODEL, RuntimeError("First failure"))
    def racing_probe(info, key):
        H.record_runtime_failure(info.id, RuntimeError("New failure during scan"))
        return passed(info, key)
    result = sync(racing_probe)
    assert result["failed"] == [MODEL]
    assert H.records()[MODEL]["status"] == "needs_retest" and MODEL not in B.FREE_MODELS


def test_quota_exhaustion_aborts_without_erasing_previous_catalog():
    before = dict(B.FREE_MODELS)
    def no_quota(info, key):
        raise B.BudgetExhausted("Daily quota exhausted")
    with pytest.raises(B.BudgetExhausted):
        sync(no_quota)
    assert B.FREE_MODELS == before
    assert H.records() == {} and storage.get_setting("models_scan_error")


def test_real_new_candidate_probe_uses_policy_and_one_counted_request_without_publication(monkeypatch):
    info = B.ModelInfo(NEW, "New", 32000, 8192)
    def post(*args, **kwargs):
        assert NEW not in B.FREE_MODELS
        assert kwargs["json"]["model"] == NEW
        assert kwargs["json"]["provider"]["max_price"]["completion"] == 0
        response = services.requests.Response()
        response.status_code = 200
        response._content_consumed = True
        response._content = json.dumps({"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 2}}).encode()
        return response
    monkeypatch.setattr(services.requests, "post", Mock(side_effect=post))
    result = H.probe_model(info, "offline-private-key")
    assert result["ok"] and result["requests"] == 1 and result["actual_tokens"] == 14
    assert B.BUDGET.snapshot()["calls"] == 1
    assert NEW not in B.FREE_MODELS and H.records() == {}


def test_blocked_candidate_cannot_use_probe_path(monkeypatch):
    info = B.ModelInfo("particle-ai/particle-1:free", "Removed", 32000, 8192)
    with pytest.raises(ValueError, match="permitted"):
        H.probe_model(info, "offline-private-key")
    services.requests.post.assert_not_called()


def test_admission_quota_and_cancellation_do_not_mark_model_unhealthy():
    with pytest.raises(B.BudgetExhausted):
        services.chat_complete([{"role": "user", "content": "Q"}], "offline", MODEL,
                              production_budget=RunBudget(1, 1))
    with pytest.raises(services.RequestCancelled):
        services.chat_complete([{"role": "user", "content": "Q"}], "offline", MODEL, should_stop=lambda: True)
    assert H.records() == {}


def test_runtime_failure_history_redacts_credentials_and_retains_prior_probe():
    sync(passed)
    H.record_runtime_failure(MODEL, RuntimeError("Bearer offline-private-key; api_key=secret-value"),
                             api_key="offline-private-key")
    record = H.records()[MODEL]
    assert record["last_probe"]["ok"]
    assert "offline-private-key" not in json.dumps(record) and "secret-value" not in H.log_text()
