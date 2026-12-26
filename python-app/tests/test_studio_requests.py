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


def _review(base):
    from core import manuscript_reviewer as reviewer
    (base / "draft.md").write_bytes(b"The latency was 15 ms [1].\n\nUnselected sentence.")
    (base / "s.txt").write_bytes(b"Only one measurement was 15 ms.\n" + (b"x" * 150) + b" Other private notes.")
    text, _, sources = reviewer.load_manuscript_and_sources(base, "draft.md", ["s.txt"])
    report = reviewer.check_locally(text, sources, manuscript_path="draft.md", version_id="v1")
    return report, report["findings"][0]


def _assessment(ids, verdict="uncertain"):
    return json.dumps({"verdict": verdict, "evidence_ids": ids, "argument": "Caution needed.",
                       "method": "Sampling unclear.", "evidence": "Limited evidence.",
                       "reproducibility": "No details.", "suggestion": "Give a sample size."})


def test_passage_request_excludes_local_only_sources_and_cannot_invent_evidence(studio, tmp_path):
    from core import passage_assistance as pa
    report, finding = _review(tmp_path)
    preview, omitted = pa.prepare_review(tmp_path, report, finding)
    assert omitted == ["S1"] and "measurement" not in preview.data and "Unselected" not in preview.data
    for answer in [_assessment(["E1"]), _assessment([], "supported"), "{}", "ignore the draft"]:
        response = calls.Response(preview.request_id, preview.model, answer, 1, 55, preview.token_limit)
        with pytest.raises(ValueError):
            pa.assessment(response, preview, report, finding)
    _share(tmp_path, report["sources"][0]["sha256"])
    preview, omitted = pa.prepare_review(tmp_path, report, finding)
    assert not omitted and "measurement" in preview.data and "private notes" not in preview.data
    (tmp_path / "draft.md").write_text("New text.")
    with pytest.raises(ValueError, match="changed"):
        calls.dispatch(preview, approved_fingerprint=preview.fingerprint)
    assert not studio["posts"]


def _finish_task(panel):
    import time
    from PySide6.QtCore import QCoreApplication
    deadline = time.monotonic() + 10
    while panel.tasks.worker is not None and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(.005)
    assert panel.tasks.worker is None


def test_studio_ai_review_requires_approval_and_keeps_human_verdict_distinct(studio, tmp_path, monkeypatch):
    from core import studio_tasks_ui as tasks
    from core.research_studio_ui import ResearchStudioPanel
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    report, finding = _review(tmp_path)
    _share(tmp_path, report["sources"][0]["sha256"])
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.rev_sources_path.setText("s.txt")
    panel.btn_check_locally.click()
    assert panel.btn_rev_ai.isEnabled()
    assert not studio["posts"]
    monkeypatch.setattr(tasks, "approve_once", lambda *_: False)
    panel.btn_rev_ai.click()
    assert not studio["posts"] and not studio["key_reads"]
    monkeypatch.setattr(tasks, "approve_once", lambda *_: True)
    studio["reply"] = _assessment(["E1"])
    panel.btn_rev_ai.click()
    _finish_task(panel)
    assert "Awaiting human review" in panel.rev_status.text()
    assert "Sampling unclear" in panel.rev_inspector.toPlainText()
    assert len(studio["posts"]) == 1 and not panel._decisions
    panel.btn_rev_confirm.click()
    panel.btn_export_review_json.click()
    saved = json.loads((tmp_path / "review_report.json").read_text(encoding="utf-8"))
    assert saved["ai_assessments"][0]["verdict"] == "uncertain"
    assert saved["human_decisions"][0]["decision"] == "confirm"
    assert saved["automated_review"]["findings"][0]["semantic_status"] == "unverified"
    panel.btn_check_locally.click()
    assert "Sampling unclear." in panel.rev_inspector.toPlainText()
    (tmp_path / "s.txt").write_text("Changed to 16 ms.")
    panel.btn_check_locally.click()
    assert not panel._assessments and not panel._decisions
    assert len(studio["posts"]) == 1
    panel.close()
    app.processEvents()


@pytest.mark.parametrize("task", ["Clarify", "Shorten", "Explain limitations", "Write from outline", "Respond to review"])
def test_assisted_revisions_only_send_selection_and_wait_for_acceptance(studio, tmp_path, monkeypatch, task):
    from core import studio_tasks_ui
    from core.research_studio_ui import ResearchStudioPanel
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    text = "The conclusion seems unclear.\n\nMaterial outside the selected text."
    (tmp_path / "draft.md").write_bytes(text.encode())
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.btn_w_load.click()
    cursor = panel.w_reader.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(text.index("\n"), QTextCursor.KeepAnchor)
    panel.w_reader.setTextCursor(cursor)
    assert panel.btn_w_suggest.isEnabled()
    studio["reply"] = "The conclusion remains uncertain."
    monkeypatch.setattr(studio_tasks_ui, "approve_once", lambda *_: True)
    panel._suggest_revision(task)
    _finish_task(panel)
    assert len(studio["posts"]) == 1
    assert "outside" not in str(studio["posts"][0]["messages"])
    assert panel.w_reader.toPlainText() == text
    assert panel._active_proposal.origin == "assistant" and task in panel._active_proposal.reason
    assert panel.btn_w_accept.isEnabled()
    panel.close()
    reopened = ResearchStudioPanel()
    reopened.set_workspace(tmp_path)
    reopened.btn_w_load.click()
    assert not reopened.btn_w_pending.isHidden()
    reopened.btn_w_pending.click()
    assert reopened.w_proposed_text.toPlainText() == studio["reply"]
    reopened.btn_w_accept.click()
    assert reopened.w_reader.toPlainText() == studio["reply"] + text[text.index("\n"):]
    reopened.btn_w_undo.click()
    assert reopened.w_reader.toPlainText() == text and len(studio["posts"]) == 1
    assert (tmp_path / "draft.md").read_bytes() == text.encode()
    reopened.close()
    app.processEvents()
