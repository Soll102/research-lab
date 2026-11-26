"""Daily quota reconciliation and reset regressions; isolated and offline."""
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, storage


@pytest.fixture
def quota(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-06")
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
    snapshot = quota.refresh_quota("offline")
    assert snapshot["day_remaining"] == 1000
    assert snapshot["crew_remaining"] == 940


def test_requests_decrement_server_based_remaining_immediately(quota, monkeypatch):
    quota._local["calls"] = 10
    reply(monkeypatch, used=300)
    quota.refresh_quota("offline")
    quota.wait_slot("crew", "test-model", "test")
    snapshot = quota.snapshot()
    assert snapshot["calls"] == 11
    assert snapshot["day_used"] == 301
    assert snapshot["day_remaining"] == 699
    assert snapshot["crew_remaining"] == 639
    assert snapshot["used_pct"] == 30
    # Re-reading the server must not add the same local request twice.
    reply(monkeypatch, used=301)
    quota.refresh_quota("offline")
    assert quota.day_used == 301


def test_server_based_quota_stops_at_reserved_cap(quota, monkeypatch):
    reply(monkeypatch, used=939)
    quota.refresh_quota("offline")
    quota.wait_slot("crew", "test-model", "test")
    with pytest.raises(budget.BudgetExhausted):
        quota.wait_slot("crew", "test-model", "test")
    assert quota.remaining("chat") == 60


def test_daily_rollover_clears_previous_server_usage(quota, monkeypatch):
    reply(monkeypatch, used=950)
    quota.refresh_quota("offline")
    monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-07")
    snapshot = quota.snapshot()
    assert snapshot["date_utc"] == "2026-11-07"
    assert snapshot["day_used"] == 0
    assert snapshot["day_remaining"] == 1000
    assert snapshot["crew_remaining"] == 940


def test_refresh_after_idle_rollover_keeps_new_server_reading(quota, monkeypatch):
    monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-07")
    reply(monkeypatch, used=120)
    snapshot = quota.refresh_quota("offline")
    assert snapshot["day_used"] == 120
    assert snapshot["day_remaining"] == 880


def test_refresh_crossing_midnight_cannot_restore_old_day_usage(quota, monkeypatch):
    get = reply(monkeypatch, used=950)
    def respond(*args, **kwargs):
        monkeypatch.setattr(budget, "utc_date", lambda: "2026-11-07")
        return get.return_value
    get.side_effect = respond
    with pytest.raises(RuntimeError, match="reset during refresh"):
        quota.refresh_quota("offline")
    assert quota.snapshot()["day_remaining"] == 1000


@pytest.mark.parametrize("data", [{}, {"free_model_daily_requests": {"used": "12", "limit": 1000}},
                                 {"free_model_daily_requests": {"used": -1, "limit": 1000}}])
def test_missing_or_invalid_server_counts_do_not_erase_previous_reading(quota, monkeypatch, data):
    reply(monkeypatch, used=120)
    quota.refresh_quota("offline")
    reply(monkeypatch, data=data)
    with pytest.raises(ValueError, match="valid daily request count"):
        quota.refresh_quota("offline")
    assert quota.day_used == 120
