"""Offline tests for exact OpenRouter metadata, manual enrollment and routing."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
from unittest.mock import Mock

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, config, model_catalog as C, model_health as H, services, storage
from core.model_policy import require_free_model

FREE = "vendor/example-free:free"
OTHER = "vendor/second-choice:free"
PAID = "vendor/paid-endpoint"


def row(mid=FREE, **overrides):
    return {"id": mid, "name": "Synthetic " + mid, "context_length": 32000,
            "canonical_slug": mid.replace(":free", "-build-1"),
            "top_provider": {"max_completion_tokens": 8192},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            "pricing": {"prompt": "0", "completion": "0", "request": "0"}, **overrides}


@pytest.fixture(autouse=True)
def fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(storage, "get_openrouter_api_key", lambda: "offline-test-key")
    monkeypatch.setattr(B, "FREE_MODELS", dict(B._BUNDLED_FREE_MODELS))
    monkeypatch.setattr(B, "ROLE_MODELS", deepcopy(B._DEFAULT_ROLE_MODELS))
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(requests, "get", Mock(side_effect=AssertionError("Unexpected network GET")))
    monkeypatch.setattr(requests, "post", Mock(side_effect=AssertionError("Unexpected network POST")))


def catalog(*rows, **kw):
    return C.scan_available_models(lambda: {"data": list(rows) or [row()]}, **kw)


def verify(mid=FREE):
    return C.verify_pool_model(mid, prober=lambda info, key: {"ok": True, "requests": 1})


def runtime_fixture():
    value = requests.Response()
    value.status_code = 200
    value._content_consumed = True
    value._content = json.dumps({"choices": [{"message": {"content": "synthetic OK"},
                                             "finish_reason": "stop"}],
                                 "usage": {"prompt_tokens": 12, "completion_tokens": 2}}).encode()
    return value


def test_metadata_get_only_never_reads_key_or_enrolls(monkeypatch):
    guard = Mock(side_effect=AssertionError("Catalog scan must not read credentials"))
    monkeypatch.setattr(storage, "get_openrouter_api_key", guard)
    monkeypatch.setattr(storage, "get_api_key", guard)
    response = Mock(status_code=200)
    response.json.return_value = {"data": [row(), row(PAID), row(OTHER)]}
    monkeypatch.setattr(requests, "get", Mock(return_value=response))
    result = C.scan_available_models()
    requests.get.assert_called_once_with(B.MODELS_ENDPOINT, timeout=(5, 10), allow_redirects=False)
    requests.post.assert_not_called()
    guard.assert_not_called()
    assert result["metadata_only"] is True
    assert result["known_count"] == 2 and result["count"] == 0
    assert result["tested"] == [] and C.pool_rows() == [] and B.FREE_MODELS == {}
    assert {r["id"] for r in result["rows"]} == {FREE, OTHER}
    assert all(r["eligible"] and not r["selected"] and r["verification"] == "pending"
               for r in result["rows"])
    assert C.available_role_plan({"writer": [FREE, OTHER, PAID]}) == {}


@pytest.mark.parametrize("fee", ["request", "image", "image_output", "audio", "audio_output",
                                 "input_cache_read", "input_cache_write", "web_search",
                                 "internal_reasoning", "new_provider_fee"])
def test_nonzero_or_unknown_advertised_fees_are_not_eligible(fee):
    result = catalog(row(pricing={**row()["pricing"], fee: "0.00001"}), row(OTHER))
    assert [r["id"] for r in result["rows"]] == [OTHER]
    with pytest.raises(ValueError, match="eligible"):
        C.set_pool_model(FREE)


@pytest.mark.parametrize("value",[None, True, "unknown", "NaN", "-0.000", "-1","Infinity"])
def test_optional_fee_must_explicitly_be_finite_unsigned_zero(value):
    assert not B._price_is_free({"prompt": "0", "completion": "0", "request":value})


def test_conflicting_duplicate_nested_price_alias_and_nontext_never_appear():
    outside = catalog(
        row(), row(pricing={"prompt": "1", "completion": "0"}),
        row("vendor/extra:free", top_provider={"pricing":{"prompt":"0","completion":"0","request":"1"}}),
        row("vendor/image:free", architecture={"output_modalities":["image"]}),
        row("vendor/input:free", architecture={"input_modalities":["image"],"output_modalities":["text"]}),
        row("~vendor/alias:free"), row("vendor/tagged-alias:free", alias_target={"slug": FREE}),
        row("openrouter/free"), row("baidu/ernie-5.5-flash-preview:free"), row(OTHER))
    assert {r["id"] for r in outside["rows"]} == {OTHER}


def test_add_toggle_remove_restart_and_exact_role_intersection():
    catalog(row(), row(OTHER))
    assert C.set_pool_model(FREE)["verification"] == "pending"
    assert C.set_pool_model(OTHER)["verification"] == "pending"
    assert C.role_plan() == {} and B.FREE_MODELS == {}
    assert verify()["usable"]
    assert C.pool_rows()[0]["usable"]
    C.set_assignment("writer", FREE)
    assert C.role_plan()["writer"] == [FREE]
    assert C.available_role_plan({"writer": [OTHER, PAID, FREE]}) == {"writer": [FREE]}
    assert B.BUDGET._usable_models("writer", set(), models=[OTHER, PAID, FREE]) == [FREE]
    disabled = C.set_pool_model(FREE, False)
    assert disabled["selected"] and not disabled["enabled"] and not disabled["usable"]
    assert C.role_plan() == {}
    assert C.restore_model_pool() and B.FREE_MODELS == {}
    assert C.set_pool_model(FREE)["usable"]  # same membership and verified receipt
    assert not C.remove_pool_model(FREE)["selected"]
    assert storage.get_setting(C.ROLE_KEY) == {}
    assert not C.remove_pool_model(OTHER)["selected"]
    catalog(row(), row(OTHER))
    assert C.restore_model_pool() and C.pool_rows() == [] and B.FREE_MODELS == {}
    assert C.available_role_plan({"writer":[FREE]}) == {}
    assert C.set_pool_model(FREE)["verification"] == "pending"  # new enrollment
    assert not C.pool_rows()[0]["usable"]


def test_transport_only_posts_for_enabled_verified_model(monkeypatch):
    catalog(row(), row(OTHER))
    C.set_pool_model(FREE)
    C.set_pool_model(OTHER)
    message = [{"role":"user","content":"Synthetic correctness test"}]
    post = Mock(return_value=runtime_fixture())
    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(ValueError):
        services.chat_complete(message, "offline-test-key", FREE)
    post.assert_not_called()
    verify()
    assert services.chat_complete(message, "offline-test-key", FREE) == "synthetic OK"
    assert post.call_args.args[0] == config.OPENROUTER_ENDPOINT
    assert post.call_args.kwargs["json"]["provider"]["max_price"] == {
        "prompt":0,"completion":0,"request":0,"image":0}
    formerly_allowed = B.FREE_MODELS[FREE]
    C.remove_pool_model(FREE)
    # Even a caller which retained old exact model metadata cannot route it.
    monkeypatch.setitem(B.FREE_MODELS,FREE,formerly_allowed)
    for mid in (FREE,OTHER,PAID,"openrouter/free"):
        with pytest.raises(ValueError):
            services.chat_complete(message, "offline-test-key", mid)
    assert post.call_count == 1


def test_explicit_verify_posts_at_most_one_and_only_for_added_enabled_model(monkeypatch):
    catalog(row(), row(OTHER))
    post = Mock(return_value=runtime_fixture())
    monkeypatch.setattr(requests,"post",post)
    with pytest.raises(C.PoolVerificationError) as exc:
        C.verify_pool_model(FREE)
    assert exc.value.category == "pool_changed"
    C.set_pool_model(FREE)
    try:
        assert C.verify_pool_model(FREE)["usable"]
    finally:
        assert post.call_count == 1
    assert post.call_args.kwargs["json"]["model"] == FREE
    assert B.BUDGET.snapshot()["calls"] == 1
    assert not C.pool_authorizes(B.ModelInfo(OTHER,OTHER,32000,8192),for_verification=True)


def test_key_or_canonical_identity_change_rechecks_health_without_enrollment_change():
    catalog(row())
    C.set_pool_model(FREE)
    verify()
    first = B.FREE_MODELS[FREE]
    storage.set_setting(storage._OPENROUTER_QUOTA_REVISION,"synthetic-account-B")
    assert C.pool_rows()[0]["verification"] == "pending"
    assert not C.pool_authorizes(first) and C.role_plan() == {}
    verify()
    changed = row(canonical_slug="vendor/new-build")
    catalog(changed)
    assert C.pool_rows()[0]["verification"] == "pending"
    assert C.pool_rows()[0]["selected"]
    assert B.FREE_MODELS == {}
    assert verify()["usable"]


def test_verified_unavailable_and_not_listed_are_distinct_and_recover():
    catalog(row())
    C.set_pool_model(FREE)
    verify()
    busy = C.verify_pool_model(FREE,prober=lambda *_:{"ok":False,"provider_error":{"code":429}})
    assert busy["verification"] == "temporarily_unavailable" and not busy["usable"]
    assert B.FREE_MODELS == {} and not C.role_plan()
    assert verify()["usable"]
    snapshot = catalog(row(pricing={"prompt":"0.01","completion":"0"}),row(PAID))
    assert snapshot["known_count"] == 0 and B.FREE_MODELS == {}
    old = C.pool_rows()[0]
    assert old["verification"] == "not_listed" and old["selected"] and not old["usable"]
    assert not C.set_pool_model(FREE,False)["enabled"]
    with pytest.raises(ValueError, match="eligible"):
        C.set_pool_model(FREE)
    assert C.restore_model_pool()


def test_failed_scan_keeps_previous_authoritative_snapshot():
    catalog(row(), row(OTHER))
    C.set_pool_model(FREE)
    verify()
    before = storage.get_setting(C.CATALOG_KEY)
    with pytest.raises(ValueError,match="valid catalog rows"):
        C.scan_available_models(lambda:{"data":[None,{}]})
    assert storage.get_setting(C.CATALOG_KEY)==before and C.pool_rows()[0]["usable"]


def test_remove_during_probe_cannot_admit_late_verified_result():
    catalog(row())
    C.set_pool_model(FREE)
    def late(info,key):
        C.remove_pool_model(info.id)
        return {"ok": True}
    with pytest.raises(C.PoolVerificationError) as exc:
        C.verify_pool_model(FREE,prober=late)
    assert exc.value.category == "pool_changed"
    assert C.pool_rows()==[] and H.records()=={} and B.FREE_MODELS=={}


def test_old_chat_and_role_choices_migrate_but_not_all_prior_discovery():
    from dataclasses import asdict
    bundled = B._BUNDLED_FREE_MODELS[config.DEFAULT_MODEL]
    old = B.ModelInfo(FREE, "Old model", 32000, 8192)
    missing = B.ModelInfo(OTHER, "Unchosen", 32000, 8192)
    storage.set_settings({C.CATALOG_KEY:{"schema":1, "models":[asdict(bundled),asdict(old),asdict(missing)]},
                          C.ROLE_KEY:{"writer":FREE, "coder":PAID}, "openrouter_model":bundled.id})
    assert C.restore_model_pool()
    assert {r["id"] for r in C.pool_rows()} == {bundled.id,FREE}
    assert all(r["verification"]=="not_listed" and not r["usable"] for r in C.pool_rows())
    assert B.FREE_MODELS == {}
    catalog(row(),row(OTHER),row(bundled.id))
    C.remove_pool_model(FREE)
    C.restore_model_pool()
    assert {r["id"] for r in C.pool_rows()} == {bundled.id}
    assert not C.pool_rows()[0]["usable"]


def test_unverified_compatibility_route_will_not_send_workspace_messages():
    catalog(row())
    C.set_pool_model(FREE)
    info=C._catalog_metadata()[FREE]
    with pytest.raises(ValueError,match="fixed compatibility probe"):
        services.chat_complete([{"role":"user","content":"Synthetic workspace draft"}],
                               "offline-test-key",FREE,_catalog_candidate=info,_record_health=False)
    requests.post.assert_not_called()


def test_bad_cached_metadata_fails_closed_and_new_public_scan_repairs_it():
    catalog(row(),row(OTHER))
    C.set_pool_model(FREE)
    C.set_pool_model(OTHER)
    verify()
    old=B.FREE_MODELS[FREE]
    bad=storage.get_setting(C.CATALOG_KEY)
    bad["known_models"]=[{"id":FREE,"unknown":"malformed"}]
    storage.set_setting(C.CATALOG_KEY,bad)
    assert not C.pool_authorizes(old) and not C.restore_model_pool()
    C.set_pool_model(FREE,False)
    C.remove_pool_model(OTHER)
    assert catalog(row(),row(OTHER))["known_count"]==2
    assert [r["id"] for r in C.pool_rows()]==[FREE]
    assert not C.pool_rows()[0]["enabled"] and B.FREE_MODELS=={}

def _provider_reply(status, nested_code=None, *, pool=False, description="synthetic transport response"):
    response = requests.Response()
    response.status_code = status
    response._content_consumed = True
    error = {"code": (status if nested_code is None else nested_code), "message": description}
    if pool:
        error["metadata"] = {"limit_source": "upstream_provider_shared_pool",
                             "private_route": "synthetic-private-route"}
    response._content = json.dumps({"error":error}).encode("utf-8")
    return response


@pytest.mark.parametrize(("http","code","category"), [
    (401, 401, "authentication"),
    (401, 403, "authentication"),
    (402, 402, "credit"),
    (200, 401, "authentication"),
])
def test_verified_account_rejections_count_one_but_are_not_model_failures(monkeypatch, http, code, category):
    catalog(row())
    C.set_pool_model(FREE)
    post = Mock(return_value=_provider_reply(http,code,description="Bearer offline-test-key synthetic-private-route"))
    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(C.PoolVerificationError) as error:
        C.verify_pool_model(FREE)
    assert error.value.category == category
    assert "offline-test-key" not in str(error.value) and "synthetic-private-route" not in str(error.value)
    assert post.call_count == 1 and B.BUDGET.snapshot()["calls"] == 1
    assert H.records() == {} and C.pool_rows()[0]["verification"] == "pending"
    assert not B.FREE_MODELS


@pytest.mark.parametrize(("http","body","shared","reason","state"), [
    (403, 401, False, "access", "temporarily_unavailable"),
    (429, 404, False, "rate_limited", "temporarily_unavailable"),
    (429, 429, True, "shared_pool_busy", "temporarily_unavailable"),
    (404, 404, False, "stale_catalog", "temporarily_unavailable"),
    (503, 503, False, "service", "temporarily_unavailable"),
    (422, 422, False, "incompatible", "incompatible"),
])
def test_provider_rejections_have_category_without_upstream_message(monkeypatch, http, body, shared, reason, state):
    catalog(row())
    C.set_pool_model(FREE)
    post=Mock(return_value=_provider_reply(http,body,pool=shared,description="Bearer offline-test-key synthetic-private-route"))
    monkeypatch.setattr(requests,"post",post)
    result=C.verify_pool_model(FREE)
    assert post.call_count == 1 and result["verification_reason"] == reason
    assert result["verification"] == state and not result["usable"] and not B.FREE_MODELS
    persisted = json.dumps(H.records())
    assert "offline-test-key" not in persisted and "synthetic-private-route" not in persisted
    assert C.pool_rows()[0]["verification_reason"] == reason


@pytest.mark.parametrize(("failure","reason"), [
    (requests.ConnectTimeout("synthetic internal-url bridge"),"timeout"),
    (requests.ReadTimeout("synthetic internal-url provider"),"timeout"),
    (requests.ConnectionError("synthetic user:private@proxy"),"network"),
])
def test_network_categories_do_not_record_raw_errors(monkeypatch,failure,reason):
    catalog(row())
    C.set_pool_model(FREE)
    post=Mock(side_effect=failure)
    monkeypatch.setattr(requests,"post",post)
    result=C.verify_pool_model(FREE)
    assert post.call_count == 1 and result["verification_reason"] == reason
    assert result["verification"] == "temporarily_unavailable" and not B.FREE_MODELS
    assert "internal-url" not in json.dumps(H.records()) and "private@proxy" not in json.dumps(H.records())


def test_quota_missing_key_and_stale_catalog_prevent_any_dispatch(monkeypatch):
    catalog(row(),now=time.time()-C.VERIFICATION_CATALOG_MAX_AGE-1)
    C.set_pool_model(FREE)
    with pytest.raises(C.PoolVerificationError) as error:
        C.verify_pool_model(FREE)
    assert error.value.category == "stale_catalog"
    catalog(row())
    with monkeypatch.context() as context:
        context.setattr(storage,"get_openrouter_api_key",lambda:"")
        with pytest.raises(C.PoolVerificationError) as error:
            C.verify_pool_model(FREE)
    assert error.value.category == "missing_key"
    B.BUDGET._day_cap = B.BUDGET._chat_reserve
    with pytest.raises(C.PoolVerificationError) as error:
        C.verify_pool_model(FREE)
    assert error.value.category == "quota"
    requests.post.assert_not_called()
    assert B.BUDGET.snapshot()["calls"] == 0 and H.records() == {}


def test_credential_store_error_is_not_missing_catalog(monkeypatch):
    from core import credentials
    catalog(row())
    C.set_pool_model(FREE)
    monkeypatch.setattr(storage, "get_openrouter_api_key",
                        Mock(side_effect=credentials.CredentialStoreError("synthetic vault internal")))
    with pytest.raises(C.PoolVerificationError) as error:
        C.verify_pool_model(FREE)
    assert error.value.category == "credential_store" and "internal" not in str(error.value)
    requests.post.assert_not_called()


def test_after_context_changes_late_probe_cannot_be_admitted():
    catalog(row())
    C.set_pool_model(FREE)
    def stale(*_):
        storage.set_setting(storage._OPENROUTER_QUOTA_REVISION, "fictional-second-key-revision")
        return {"ok":True}
    with pytest.raises(C.PoolVerificationError) as error:
        C.verify_pool_model(FREE,prober=stale)
    assert error.value.category == "context_changed" and H.records() == {}
    requests.post.assert_not_called()


def test_mandatory_reasoning_requires_new_user_test_no_retry(monkeypatch):
    catalog(row())
    C.set_pool_model(FREE)
    monkeypatch.setattr(services,"_NO_DISABLE_REASONING", set(services._NO_DISABLE_REASONING)-{FREE})
    post=Mock(side_effect=[_provider_reply(400,description="Reasoning is mandatory."),
                           runtime_fixture()])
    monkeypatch.setattr(requests,"post",post)
    first=C.verify_pool_model(FREE)
    assert first["verification_reason"] == "reasoning_required"
    assert post.call_count == 1 and first["verification"] == "temporarily_unavailable"
    assert C.verify_pool_model(FREE)["usable"]
    assert post.call_count == 2
    assert post.call_args.kwargs["json"]["reasoning"]["effort"] == "low"
    assert post.call_args.kwargs["json"]["max_tokens"] == 4096
