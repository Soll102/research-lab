"""Daily quota reconciliation and reset regressions; isolated and offline."""
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, storage


@pytest.fixture
def quota(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-06")
    monkeypatch.setattr(storage, "get_openrouter_api_key", lambda: "offline")
    instance = budget.Budget()
    instance._day_cap = 1000
    instance._chat_reserve = 60
    return instance


def reply(monkeypatch, used=0, limit=1000, data=None):
    import requests
    response = Mock()
    response.json.return_value = {"data": data if data is not None else {
        "free_model_daily_requests": {"used": used, "limit": limit}}}
    get = Mock(return_value=response)
    monkeypatch.setattr(requests, "get", get)
    return get


def test_explicit_model_pool_keeps_order_skip_and_cooldown(quota, monkeypatch):
    first,second,third=list(budget.FREE_MODELS)[:3]
    monkeypatch.setitem(budget.ROLE_MODELS,'manager',[third])
    assert quota._usable_models('manager',set(),models=[second,first])==[second,first]
    assert quota._usable_models('manager',{second},models=[second,first])==[first]
    quota._cooldown[first]=quota._clock()+60
    assert quota._usable_models('manager',set(),models=[second,first])==[second]
    assert quota._usable_models('manager',set())==[third]
    assert quota._usable_models('manager',set(),models=[])==[]


def test_full_daily_quota_is_distinct_from_labs_reserve(quota, monkeypatch):
    reply(monkeypatch)
    snapshot = quota.refresh_quota()
    assert snapshot["day_remaining"] == 1000
    assert snapshot["crew_remaining"] == 940


def test_requests_decrement_server_based_remaining_immediately(quota, monkeypatch):
    quota._local["calls"] = 10
    reply(monkeypatch, used=300)
    quota.refresh_quota()
    quota.wait_slot("crew", "test-model", "test")
    snapshot = quota.snapshot()
    assert snapshot["calls"] == 11
    assert snapshot["day_used"] == 301
    assert snapshot["day_remaining"] == 699
    assert snapshot["crew_remaining"] == 639
    assert snapshot["used_pct"] == 30
    # Re-reading the server must not add the same local request twice.
    reply(monkeypatch, used=301)
    quota.refresh_quota()
    assert quota.day_used == 301


def test_server_based_quota_stops_at_reserved_cap(quota, monkeypatch):
    reply(monkeypatch, used=939)
    quota.refresh_quota()
    quota.wait_slot("crew", "test-model", "test")
    with pytest.raises(budget.BudgetExhausted):
        quota.wait_slot("crew", "test-model", "test")
    assert quota.remaining("chat") == 60


def test_daily_rollover_clears_previous_server_usage(quota, monkeypatch):
    reply(monkeypatch, used=950)
    quota.refresh_quota()
    monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-07")
    snapshot = quota.snapshot()
    assert snapshot["date_utc"] == "2026-11-07"
    assert snapshot["day_used"] == 0
    assert snapshot["day_remaining"] == 1000
    assert snapshot["crew_remaining"] == 940


def test_refresh_after_idle_rollover_keeps_new_server_reading(quota, monkeypatch):
    monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-07")
    reply(monkeypatch, used=120)
    snapshot = quota.refresh_quota()
    assert snapshot["day_used"] == 120
    assert snapshot["day_remaining"] == 880


def test_refresh_crossing_midnight_cannot_restore_old_day_usage(quota, monkeypatch):
    get = reply(monkeypatch, used=950)
    def respond(*args, **kwargs):
        monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-07")
        return get.return_value
    get.side_effect = respond
    with pytest.raises(RuntimeError, match="reset during refresh"):
        quota.refresh_quota()
    assert quota.snapshot()["day_remaining"] == 1000


@pytest.mark.parametrize("data", [{}, {"free_model_daily_requests": {"used": "12", "limit": 1000}},
                                 {"free_model_daily_requests": {"used": -1, "limit": 1000}}])
def test_missing_or_invalid_server_counts_do_not_erase_previous_reading(quota, monkeypatch, data):
    reply(monkeypatch, used=120)
    quota.refresh_quota()
    reply(monkeypatch, data=data)
    with pytest.raises(ValueError, match="valid daily request count"):
        quota.refresh_quota()
    assert quota.day_used == 120


def test_refresh_never_reads_any_key_or_calls_transport_for_custom(quota, monkeypatch):
    monkeypatch.setattr(storage, "get_api_provider", lambda: "custom")
    key = Mock(side_effect=AssertionError("Provider guard must run before any credential read"))
    monkeypatch.setattr(storage, "get_openrouter_api_key", key)
    monkeypatch.setattr(storage, "get_api_key", key)
    get = reply(monkeypatch)
    with pytest.raises(ValueError, match="OpenRouter only"):
        quota.refresh_quota()
    key.assert_not_called()
    get.assert_not_called()
    assert quota.snapshot()["quota_source"] == "unavailable"


def test_refresh_uses_only_openrouter_key_and_fixed_no_redirect_route(quota, monkeypatch):
    monkeypatch.setattr(storage, "get_api_key", Mock(side_effect=AssertionError("generic key must not be read")))
    get = reply(monkeypatch, used=37)
    assert quota.refresh_quota()["server_used"] == 37
    get.assert_called_once_with(budget.QUOTA_ENDPOINT, headers={"Authorization": "Bearer offline"},
                                timeout=(5, 10), allow_redirects=False)


def test_redirect_rejected_before_body_decode(quota, monkeypatch):
    get = reply(monkeypatch, used=31)
    get.return_value.status_code = 302
    with pytest.raises(ValueError, match="redirected"):
        quota.refresh_quota()
    get.return_value.json.assert_not_called()
    get.return_value.close.assert_called_once()


def test_replacement_changes_opaque_scope_but_noop_does_not(quota, monkeypatch):
    class FakeVault:
        fields = {}
        def get(self, name):
            return self.fields.get(name, "")
        def set(self, name, value):
            self.fields[name] = value
        def delete(self, name):
            self.fields.pop(name, None)
    monkeypatch.setattr(storage, "_CREDENTIAL_BACKEND", FakeVault())
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    storage.set_settings({"openrouter_key": "fake-credential-A"})
    scope_a = storage.openrouter_quota_scope()
    assert scope_a != "legacy"
    storage.set_settings({"openrouter_key": "fake-credential-A", "models_auto_refresh": False})
    assert storage.openrouter_quota_scope() == scope_a
    reply(monkeypatch, used=94, limit=100)
    quota.refresh_quota()
    quota.wait_slot("chat", "demo-model", "test")
    storage.set_settings({"openrouter_key": "fake-credential-B"})
    scope_b = storage.openrouter_quota_scope()
    assert scope_b != scope_a
    assert quota.snapshot()["calls"] == 0
    assert quota.snapshot()["cap"] == 1000
    reply(monkeypatch, used=5, limit=99)
    quota.refresh_quota()
    quota.wait_slot("chat", "demo-model", "test")
    assert quota.snapshot()["day_used"] == 6
    assert storage.get_usage(budget.utc_date(), scope=scope_a)["calls"] == 1
    assert storage.get_usage(budget.utc_date(), scope=scope_b)["calls"] == 1
    assert budget.Budget().snapshot()["calls"] == 1
    assert "fake-credential-" not in storage._db_path().read_text(encoding="utf-8")
    assert "offline" not in repr(storage.openrouter_quota_credential())


def test_old_credential_response_cannot_replace_current_account_state(quota, monkeypatch):
    get = reply(monkeypatch, used=900)
    old_response = get.return_value
    def response(*_a, **_kw):
        storage.set_settings({storage._OPENROUTER_QUOTA_REVISION: "fake-scope-B"})
        return old_response
    get.side_effect = response
    with pytest.raises(RuntimeError, match="changed during quota refresh"):
        quota.refresh_quota()
    assert quota.snapshot()["server_used"] is None
    reply(monkeypatch, used=62)
    assert quota.refresh_quota()["day_used"] == 62


def test_older_quota_request_cannot_overwrite_newer_reading(quota, monkeypatch):
    started, release = threading.Event(), threading.Event()
    errors = []
    get = reply(monkeypatch, used=99)
    old = reply(monkeypatch, used=4).return_value
    newer = get.return_value
    def send():
        try:
            quota.refresh_quota()
        except RuntimeError as exc:
            errors.append(str(exc))
    def response(*_a, **_kw):
        if not started.is_set():
            started.set()
            assert release.wait(3)
            return old
        return newer
    get = reply(monkeypatch)
    get.side_effect = response
    worker = threading.Thread(target=send)
    worker.start()
    try:
        assert started.wait(3)
        assert quota.refresh_quota()["server_used"] == 99
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive()
    assert errors == ["A newer OpenRouter quota reading is already applied."]
    assert quota.snapshot()["server_used"] == 99


def test_delayed_server_count_cannot_unrefund_spent_local_request(quota, monkeypatch):
    reply(monkeypatch, used=299, limit=360)
    quota.refresh_quota()
    quota.wait_slot("chat", "demo-model", "test")
    reply(monkeypatch, used=299, limit=360)
    snapshot = quota.refresh_quota()
    assert snapshot["server_used"] == 299
    assert snapshot["day_used"] == 300
    monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-07")
    assert quota.remaining("chat") == 1000
