"""Offline catalog synchronization, persistence and role-routing regressions."""
import copy
from dataclasses import asdict
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, model_catalog as C, model_health as H, services, storage
from core.model_policy import require_free_model

KNOWN = "nvidia/nemotron-3.5-super-vl:free"
OLD = "vendor/retired:free"
NEW = "vendor/new:free"
BLOCKED = "baidu/ernie-5.5-flash-preview:free"


def row(mid=KNOWN, **overrides):
    return {"id": mid, "name": mid, "context_length": 32000,
            "top_provider": {"max_completion_tokens": 12000},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            "supported_parameters": ["max_tokens", "temperature"],
            "pricing": {"prompt": "0", "completion": "0"}, **overrides}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "FREE_MODELS", {
        KNOWN: B.ModelInfo(KNOWN, "Known", 16000, 8000, vision=True),
        OLD: B.ModelInfo(OLD, "Retired", 16000, 8000)})
    monkeypatch.setattr(B, "ROLE_MODELS", {"writer": [KNOWN, OLD], "coder": [OLD, KNOWN]})
    monkeypatch.setattr(B, "_DEFAULT_ROLE_MODELS", copy.deepcopy(B.ROLE_MODELS))
    monkeypatch.setattr(requests, "get", Mock(side_effect=AssertionError("Live HTTP forbidden")))
    monkeypatch.setattr(requests, "post", Mock(side_effect=AssertionError("Inference forbidden")))
    monkeypatch.setattr(storage, "get_openrouter_api_key", lambda: "offline-account-only")
    monkeypatch.setattr(H, "probe_model", lambda info, key, **kw: {"ok": True, "milliseconds": 5, "error": ""})


def sync(rows=None, now=1_000_000):
    return C.sync_catalog(lambda: {"data": rows if rows is not None else [row(), row(NEW)]}, now=now)


def test_sync_updates_existing_specs_and_removes_retired_models_everywhere():
    storage.set_settings({C.ROLE_KEY: {"writer": OLD, "coder": KNOWN}, "openrouter_model": OLD})
    result = sync()
    assert result["added"] == [NEW] and result["removed"] == [OLD]
    assert set(B.FREE_MODELS) == {KNOWN, NEW}
    assert B.FREE_MODELS[KNOWN].context == 32000 and B.FREE_MODELS[KNOWN].max_out == 12000
    assert B.FREE_MODELS[KNOWN].vision is False
    assert B.ROLE_MODELS == {"writer": [KNOWN], "coder": [KNOWN]}
    assert storage.get_setting(C.ROLE_KEY) == {"coder": KNOWN}
    assert storage.get_model() == KNOWN
    # Discovering a model does not assign it to all roles.
    assert all(NEW not in models for models in B.ROLE_MODELS.values())
    again = sync()
    assert again["added"] == again["removed"] == []


def test_models_that_stop_being_free_are_removed():
    sync([row(KNOWN, pricing={"prompt": "0.001", "completion": "0"}), row(NEW)])
    assert set(B.FREE_MODELS) == {NEW}
    assert all(models == [NEW] for models in B.ROLE_MODELS.values())


@pytest.mark.parametrize("payload", [None, {}, {"error": {"message": "rate limited"}},
                                     {"data": {}}, {"data": []}, {"data": [None]},
                                     {"data": [row(pricing={"prompt": None, "completion": "0"})]}])
def test_bad_or_empty_response_never_erases_catalog_or_preferences(payload):
    sync()
    C.set_assignment("writer", NEW)
    before = (dict(B.FREE_MODELS), copy.deepcopy(B.ROLE_MODELS),
              storage.get_setting(C.CATALOG_KEY), storage.get_setting(C.ROLE_KEY))
    with pytest.raises(ValueError):
        C.sync_catalog(lambda: payload)
    assert (B.FREE_MODELS, B.ROLE_MODELS, storage.get_setting(C.CATALOG_KEY),
            storage.get_setting(C.ROLE_KEY)) == before
    assert storage.get_setting("models_scan_error")


def test_http_errors_are_checked_before_reading_json(monkeypatch):
    response = Mock()
    response.raise_for_status.side_effect = requests.HTTPError("503 unavailable")
    monkeypatch.setattr(requests, "get", Mock(return_value=response))
    before = dict(B.FREE_MODELS)
    with pytest.raises(requests.HTTPError):
        C.sync_catalog()
    response.json.assert_not_called()
    assert B.FREE_MODELS == before


def test_role_preference_can_save_while_a_scan_is_waiting_for_the_network():
    saved = []

    def fetcher():
        writer = threading.Thread(target=lambda: (C.set_assignment("writer", KNOWN), saved.append(True)))
        writer.start()
        writer.join(timeout=1)
        assert not writer.is_alive(), "Network discovery blocked a role-picker save"
        return {"data": [row()]}

    C.sync_catalog(fetcher)
    assert saved == [True] and C.assignments() == {"writer": KNOWN}


def test_persisted_catalog_restores_removals_and_specs_without_network(monkeypatch):
    sync()
    C.set_assignment("writer", NEW)
    monkeypatch.setattr(B, "FREE_MODELS", {OLD: B.ModelInfo(OLD, OLD, 1000, 500)})
    assert C.restore_catalog()
    assert set(B.FREE_MODELS) == {KNOWN, NEW} and B.FREE_MODELS[KNOWN].context == 32000
    assert C.assignments() == {"writer": NEW}


def test_invalid_saved_catalog_does_not_replace_bundled_list():
    before = dict(B.FREE_MODELS)
    storage.set_setting(C.CATALOG_KEY, {"schema": 1, "models": [{"id": "vendor/paid"}]})
    assert not C.restore_catalog()
    assert B.FREE_MODELS == before


def test_role_assignment_is_validated_persistent_and_copied_per_run():
    sync()
    C.set_assignment("writer", NEW)
    assert storage.get_setting(C.ROLE_KEY) == {"writer": NEW}
    plan = C.role_plan()
    assert plan["writer"] == [NEW, KNOWN] and plan["coder"] == [KNOWN]
    plan["writer"].clear()
    assert C.role_plan()["writer"] == [NEW, KNOWN]
    assert B.ROLE_MODELS["writer"] == [KNOWN]
    for role, model in [("unknown", NEW), ("writer", "vendor/paid"), ("writer", OLD)]:
        with pytest.raises(ValueError):
            C.set_assignment(role, model)
    C.set_assignment("writer")
    assert C.assignments() == {} and C.role_plan()["writer"] == [KNOWN]


def test_aliases_tool_only_and_nontext_models_cannot_fill_text_roles():
    alias = "~vendor/latest:free"
    tool = "vendor/toolcall:free"
    image = "vendor/image:free"
    sync([row(), row(alias, alias_target={"slug": "vendor/new"}),
          row(tool, supported_parameters=["tools", "tool_choice"]),
          row(image, architecture={"output_modalities": ["image"]})])
    assert all(mid not in B.FREE_MODELS for mid in (alias, tool, image))
    for mid in (alias, tool, image):
        with pytest.raises(ValueError):
            C.set_assignment("writer", mid)
        with pytest.raises(ValueError):
            require_free_model(mid)
    assert all(models == [KNOWN] for models in C.role_plan().values())


def test_blocked_models_stay_blocked_but_curated_ultra_can_refresh():
    ultra = "nvidia/nemotron-3-ultra-550b-a55b:free"
    found = B.discover_free_models(lambda: {"data": [row(ultra), row("minimax/new:free"),
        row("google/gemma-4-31b-it:free"), row("thinkingmachines/inkling:free"),
        row("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")]}, include_existing=True)
    assert set(found) == {ultra}


@pytest.mark.parametrize("BLOCKED", [BLOCKED, "particle-ai/particle-1:free"])
def test_removed_model_cannot_return_through_discovery_or_legacy_merge(monkeypatch, BLOCKED):
    stale = B.ModelInfo(BLOCKED, "Removed", 1024000, 921600)
    monkeypatch.setitem(B._BUNDLED_FREE_MODELS, BLOCKED, stale)
    assert B.model_is_blocked(BLOCKED)
    sync([row(), row(BLOCKED)])
    assert BLOCKED not in B.FREE_MODELS
    assert all(BLOCKED not in pool for pool in B.ROLE_MODELS.values())
    assert all(info["id"] != BLOCKED for info in storage.get_setting(C.CATALOG_KEY)["models"])
    assert B.merge_discovered({BLOCKED: stale}) == []
    assert BLOCKED not in B.FREE_MODELS


@pytest.mark.parametrize("BLOCKED", [BLOCKED, "particle-ai/particle-1:free"])
def test_transport_rejects_removed_model_even_if_stale_catalog_is_injected(monkeypatch, BLOCKED):
    monkeypatch.setitem(B.FREE_MODELS, BLOCKED, B.ModelInfo(BLOCKED, "Removed", 1024000, 921600))
    with pytest.raises(ValueError, match="permitted"):
        services.chat_complete([{"role": "user", "content": "Probe"}], "offline", BLOCKED)
    services.requests.post.assert_not_called()


@pytest.mark.parametrize("BLOCKED", [BLOCKED, "particle-ai/particle-1:free"])
def test_restore_prunes_blocked_cache_and_migrates_saved_preferences(BLOCKED):
    storage.set_settings({C.CATALOG_KEY: {"schema": 1, "checked_at": 123,
        "models": [asdict(B.FREE_MODELS[KNOWN]),
                   asdict(B.ModelInfo(BLOCKED, "Removed", 1024000, 921600))]},
        C.ROLE_KEY: {"writer": BLOCKED, "coder": KNOWN}, "openrouter_model": BLOCKED})
    assert C.restore_catalog()
    assert set(B.FREE_MODELS) == {KNOWN}
    assert storage.get_setting(C.ROLE_KEY) == {"coder": KNOWN}
    assert storage.get_setting("openrouter_model") == storage.get_model() == KNOWN
    assert [info["id"] for info in storage.get_setting(C.CATALOG_KEY)["models"]] == [KNOWN]
    assert C.available_role_plan({"writer": [BLOCKED, KNOWN], "coder": [BLOCKED]}) == {
        "writer": [KNOWN], "coder": [KNOWN]}
    assert C.restore_catalog()
    assert BLOCKED not in B.FREE_MODELS


@pytest.mark.parametrize("record", [{}, {"schema": 1, "models": [{"id": "invalid"}]},
    {"schema": 1, "models": [asdict(B.ModelInfo(BLOCKED, "Removed", 1024000, 921600))]}])
def test_blocked_selection_is_migrated_even_without_a_usable_saved_catalog(record):
    before = dict(B.FREE_MODELS)
    storage.set_settings({C.CATALOG_KEY: record, C.ROLE_KEY: {"writer": BLOCKED},
                          "openrouter_model": BLOCKED})
    assert storage.get_model() == KNOWN
    assert not C.restore_catalog()
    assert B.FREE_MODELS == before
    assert storage.get_setting(C.ROLE_KEY) == {}
    assert storage.get_setting("openrouter_model") == KNOWN


def test_blocked_environment_selection_uses_current_default(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", BLOCKED)
    assert storage.get_model() == KNOWN


def test_discovery_keeps_legacy_new_only_mode_and_full_sync_mode():
    assert set(B.discover_free_models(lambda: {"data": [row(), row(NEW)]})) == {NEW}
    assert set(B.discover_free_models(lambda: {"data": [row(), row(NEW)]}, include_existing=True)) == {KNOWN, NEW}


def test_scan_schedule_respects_interval_disable_and_error_backoff(monkeypatch):
    monkeypatch.delenv("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", raising=False)
    assert C.automatic_scan_due(now=1_000_000)
    sync(now=1_000_000)
    assert not C.automatic_scan_due(now=1_000_001)
    assert C.automatic_scan_due(now=1_000_000 + 6 * 3600)
    storage.set_setting("models_scan_hours", 1)
    assert C.automatic_scan_due(now=1_000_000 + 3600)
    storage.set_setting("models_scan_attempted_at", 1_000_000 + 3600)
    assert not C.automatic_scan_due(now=1_000_000 + 3650)
    storage.set_setting("models_auto_refresh", False)
    assert not C.automatic_scan_due(now=2_000_000)
    storage.set_setting("models_auto_refresh", True)
    monkeypatch.setenv("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
    assert not C.automatic_scan_due(now=2_000_000)


def test_auto_refresh_really_calls_sync_when_enabled(monkeypatch):
    monkeypatch.delenv("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", raising=False)
    monkeypatch.setattr(B, "discover_free_models", lambda *a, **kw: {
        NEW: B.ModelInfo(NEW, "New", 32000, 12000)})
    assert B.auto_refresh_models() == [NEW]
    assert B.FREE_MODELS == {}
    assert [row["id"] for row in C.catalog_rows()] == [NEW]
    assert C.pool_rows() == []


def test_saved_role_plan_can_resume_after_a_model_is_removed():
    sync()
    assert C.available_role_plan({"writer": [OLD, KNOWN], "coder": [OLD]}) == {
        "writer": [KNOWN], "coder": [KNOWN]}


def test_new_model_uses_discovered_mandatory_reasoning_without_an_error_retry():
    sync([row(NEW, reasoning={"mandatory": True, "supported_efforts": ["high"]})])
    assert services._reasoning_field(NEW, "none") == {"reasoning": {"effort": "high", "exclude": True}}
    assert C.restore_catalog()
    assert B.FREE_MODELS[NEW].reasoning_efforts == ("high",)


def test_ensemble_uses_assigned_models_without_reordering_global_roles():
    from core.crew_ensemble import ask_ensemble
    sync()
    C.set_assignment("writer", NEW)
    plan = C.role_plan()
    before = copy.deepcopy(B.ROLE_MODELS)
    calls = []

    def ask(role, stage, messages, **kwargs):
        calls.append(kwargs["model_override"])
        return '{"result": "same"}'

    crew = SimpleNamespace(role_models=plan, ask=ask)
    _, meta = ask_ensemble(crew, "writer", "test", [], voters=2)
    assert calls == meta["voters"] == [NEW, KNOWN]
    assert B.ROLE_MODELS == before and crew.role_models["writer"] == [NEW, KNOWN]


def test_checkpoint_resume_prunes_removed_models_and_keeps_available_order(tmp_path, monkeypatch):
    from core.crew import Crew
    from core import crew_state
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    crew = Crew("Offline catalog resume question", "offline", workspace_base=tmp_path,
                out_dir=tmp_path / "run", long_run=True,
                role_models={"writer": [OLD, KNOWN], "coder": [OLD]})
    crew_state.checkpoint(crew, {}, phase="layers")
    sync()
    restored = crew_state.resume(crew.dir, "offline")
    assert restored.role_models == {"writer": [KNOWN], "coder": [KNOWN]}
    assert any("unavailable models" in step.title for step in restored.steps)


def test_duplicate_scan_returns_without_waiting_for_first():
    with C._SCAN_LOCK:
        with pytest.raises(RuntimeError, match="already in progress"):
            sync()


def test_metadata_wait_cancels_promptly_without_waiting_for_transport(monkeypatch):
    started, stopped, release, transport_done = (threading.Event() for _ in range(4))
    result = []
    response = Mock()
    response.json.return_value = {"data": [row()]}

    def blocking_get(*a, **kw):
        started.set()
        try:
            assert release.wait(4.0)
            return response
        finally:
            transport_done.set()

    def run():
        try:
            C.sync_catalog(should_stop=stopped.is_set)
        except B.OpenRouterOperationStopped:
            result.append("stopped")

    get = Mock(side_effect=blocking_get)
    monkeypatch.setattr(requests, "get", get)
    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert started.wait(2)
        stopped.set()
        thread.join(1.5)
        assert not thread.is_alive() and not transport_done.is_set()
        assert result == ["stopped"]
    finally:
        release.set()
        assert transport_done.wait(2)
        thread.join(2)
    get.assert_called_once_with(B.MODELS_ENDPOINT, timeout=(5, 10), allow_redirects=False)


def test_metadata_deadline_is_wall_clock_not_socket_inactivity(monkeypatch):
    import time
    release, ended = threading.Event(), threading.Event()
    def blocking_get(*a, **kw):
        try:
            release.wait(4)
            return Mock()
        finally:
            ended.set()
    monkeypatch.setattr(requests, "get", blocking_get)
    try:
        with pytest.raises(TimeoutError, match="time limit"):
            B.discover_free_models(deadline=time.monotonic() + 0.15)
        assert not ended.is_set()
    finally:
        release.set()
        assert ended.wait(2)
