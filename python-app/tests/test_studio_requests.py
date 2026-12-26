"""Exercise the real studio admission path with a synthetic endpoint response."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import budget, services, sharing_store, storage, studio_requests as calls
from core import research_sharing as sharing
from core.research_project import sha
from core.run_budget import RunBudget
from core.model_gateway import GatewayCancelled


MODEL = "nvidia/nemotron-3.5-super-vl:free"


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "test-profile.json")
    monkeypatch.setattr(storage, "get_api_provider", lambda: "openrouter")
    monkeypatch.setattr(storage, "get_model", lambda: MODEL)
    seen = {"key_reads": 0, "posts": [], "status": 200, "usage": True,
            "reply": "The scoped assessment is ready."}

    def mock_credential():
        seen["key_reads"] += 1
        return "offline"

    monkeypatch.setattr(storage, "get_openrouter_api_key", mock_credential)
    monkeypatch.setattr(budget, "BUDGET", budget.Budget())
    monkeypatch.setattr(services, "_NO_DISABLE_REASONING", set())

    def post(*args, **kwargs):
        seen["posts"].append(kwargs["json"])
        r = services.requests.Response()
        r.status_code = seen["status"]
        obj = {"choices": [{"message": {"content": seen["reply"]}, "finish_reason": "stop"}]}
        if seen["usage"]:
            obj["usage"] = {"prompt_tokens": 22, "completion_tokens": 33}
        if seen["status"] == 400:
            obj = {"error": {"message": "Reasoning is mandatory"}}
        r._content = json.dumps(obj).encode()
        r._content_consumed = True
        if seen.get("after"):
            seen["after"]()
        return r

    monkeypatch.setattr(services.requests, "post", post)
    return seen


def _prepare(base, **kwargs):
    return calls.prepare(base, stage="passage_review", role="reviewer", instructions="Only the excerpt.",
                         data={"passage": "Synthetic draft."}, validate_input=lambda: None, **kwargs)


def test_preview_has_no_credential_or_http_and_only_the_approved_request_is_sent(studio, tmp_path):
    preview = _prepare(tmp_path)
    assert not studio["key_reads"] and not studio["posts"]
    for call in [replace(preview, data="changed"), replace(preview, max_output=8000)]:
        with pytest.raises(PermissionError):
            calls.dispatch(call, approved_fingerprint=preview.fingerprint)
    assert not studio["key_reads"] and not studio["posts"]
    result = calls.dispatch(preview, approved_fingerprint=preview.fingerprint)
    assert result.actual_tokens == 55 and result.http_attempts == 1
    assert studio["posts"][0]["messages"] == preview.messages
    receipt = tmp_path / ".labs-assist/requests" / (preview.request_id + ".json")
    assert "Synthetic draft" not in receipt.read_text() and "offline" not in receipt.read_text()
    assert json.loads(receipt.read_text())["receipts"][0]["actual_tokens"] == 55
    with pytest.raises(PermissionError, match="already"):
        calls.dispatch(preview, approved_fingerprint=preview.fingerprint)
    assert len(studio["posts"]) == 1 and budget.BUDGET.snapshot()["calls"] == 1


def _share(base, digest):
    return sharing_store.update_store(base, lambda s: sharing.grant(
        s, {"id": "S1", "kind": "material", "sha256": digest}, "provider", "openrouter",
        reviewer="researcher", granted_at="2026-12-26T00:00:00Z"))[0]["grants"][-1]["id"]


def test_revocation_at_last_admission_blocks_the_transport_and_releases_run_reservation(studio, tmp_path, monkeypatch):
    digest = sha(b"Source")
    with pytest.raises(PermissionError):
        _prepare(tmp_path, grants=(digest,))
    grant_id = _share(tmp_path, digest)
    preview = _prepare(tmp_path, grants=(digest,))

    def revoke(*args, **kwargs):
        sharing_store.update_store(tmp_path, lambda s: sharing.revoke(s, grant_id, revoked_at="2026-12-26T01:00:00Z"))

    monkeypatch.setattr(budget.BUDGET, "wait_slot", revoke)
    ledger = RunBudget(50000, 2)
    with pytest.raises(sharing_store.SharingConflict):
        calls.dispatch(preview, approved_fingerprint=preview.fingerprint, production=ledger)
    assert not studio["posts"] and ledger.snapshot()["requests"] == 0


@pytest.mark.parametrize("change", ["cancel", "daily", "account", "caps", "model"])
def test_stale_or_exhausted_request_never_reaches_transport(studio, tmp_path, monkeypatch, change):
    preview = _prepare(tmp_path)
    if change == "daily":
        monkeypatch.setattr(budget.BUDGET, "remaining", lambda *_: 0)
    if change == "model":
        monkeypatch.setattr(storage, "get_model", lambda: "not-free")
    if change == "account":
        monkeypatch.setattr(storage, "openrouter_quota_scope", lambda: "another")
    with pytest.raises((ValueError, PermissionError, budget.BudgetExhausted, GatewayCancelled)):
        calls.dispatch(preview, approved_fingerprint=preview.fingerprint,
                       production=RunBudget(10 if change == "caps" else 20000, 2),
                       should_stop=lambda: change == "cancel")
    assert not studio["posts"] and not studio["key_reads"]


@pytest.mark.parametrize("case", ["reasoning", "stop", "missing_usage"])
def test_one_attempt_only_preserves_incomplete_charge(studio, tmp_path, case):
    preview = _prepare(tmp_path)
    studio["usage"] = False
    studio["status"] = 400 if case == "reasoning" else 200
    ledger = RunBudget(10000, 2)
    args = dict(approved_fingerprint=preview.fingerprint, production=ledger,
                should_stop=lambda: bool(studio["posts"]) and case == "stop")
    if case == "missing_usage":
        answer = calls.dispatch(preview, **args)
        assert answer.actual_tokens is None
    else:
        with pytest.raises((RuntimeError, services.RequestCancelled, GatewayCancelled)):
            calls.dispatch(preview, **args)
    snap = ledger.snapshot()
    assert len(studio["posts"]) == snap["requests"] == 1
    assert snap["actual_tokens"] is None and snap["remaining_tokens"] < 10000
