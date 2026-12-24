"""PRIV-02: retention inventory, safe cleanup and allowlisted local support bundle."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["NEWSREPORTS_NO_AUTO_MODEL_REFRESH"] = "1"
_TEMP = tempfile.TemporaryDirectory(prefix="privacy-retention-tests-")
_ROOT = Path(_TEMP.name)
for _name, _sub in (("LOCALAPPDATA", "local"), ("APPDATA", "roaming"),
                    ("USERPROFILE", "home"), ("HOME", "home"), ("TEMP", "temp"), ("TMP", "temp")):
    os.environ[_name] = str(_ROOT / _sub)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import privacy_retention as PR  # noqa: E402
from core import run_spec as RS  # noqa: E402
from core.workers import CrewWorker  # noqa: E402

CANARY_QUESTION = "CANARY-QUESTION-9321 private topic"
CANARY_CONTENT = "CANARY-CONTENT-7742 secret findings"
CANARY_ENDPOINT = "https://canary-endpoint.invalid/private"
CANARY_KEY = "sk-canary-4401-secret"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_run(run_dir: Path, *, mode: str = "minimal", canary: bool = False) -> Path:
    PR.write_retention_policy(run_dir, mode=mode)
    _write(run_dir / "notes/attached/attach1-idea.md", "Source attachment copy")
    _write(run_dir / "research/material-review-1.json", '{"approval": "yes"}')
    _write(run_dir / "inputs/notes.md", "Frozen input snapshot")
    _write(run_dir / "00_workspace_inputs.json", '[{"snapshot": "inputs/notes.md"}]')
    _write(run_dir / "00_workspace_context.md", "Workspace context")
    _write(run_dir / "context/request-0001-0.json", json.dumps({
        "messages": [{"role": "user", "content": CANARY_QUESTION if canary else "prompt"}],
    }))
    _write(run_dir / "context/checkpoint.json", '{"status": "paused", "state": {"step": 1}}')
    _write(run_dir / "context/resume.json", '{"schema": 1, "status": "paused"}')
    _write(run_dir / "context/revision-1.json", '{"revision": 1}')
    _write(run_dir / "research/08_report.md", "Report")
    _write(run_dir / "exports/out.zip", "PK-fake")
    _write(run_dir / "unrecognized.bin", "opaque")
    _write(run_dir / "run.json", json.dumps({
        "id": run_dir.name, "status": "complete", "steps": [
            {"stage": "read", "title": "Read inputs/notes.md", "ok": True},
        ],
        "error": ("ValueError: CANARY-ERROR-5588 at " + CANARY_ENDPOINT) if canary else "",
    }))
    return run_dir


def test_retention_modes_have_explicit_expiry_and_no_retroactive_overwrite(tmp_path):
    run = tmp_path / "run-minimal"
    run.mkdir()
    policy = PR.write_retention_policy(run, mode="minimal")
    assert policy.mode == "minimal"
    assert policy.ttl_days == 7
    assert not policy.raw_prompt_allowed
    assert len(policy.expires_at) == 10
    assert "checkpoint" in policy.kept_summary.lower()
    assert "run.json" in policy.kept_summary
    PR.write_retention_policy(run, mode="full_log")
    assert PR.retention_for(run).mode == "minimal"

    other = tmp_path / "run-full"
    other.mkdir()
    full = PR.write_retention_policy(other, mode="full_log")
    assert full.ttl_days == 30
    assert full.raw_prompt_allowed
    assert "prompt logs" in full.kept_summary.lower()

    legacy = tmp_path / "run-legacy"
    legacy.mkdir()
    assert PR.retention_for(legacy) == PR.RetentionPolicy()

    with pytest.raises(PR.RetentionError):
        PR.RetentionPolicy(mode="standard")


def test_inventory_documents_location_size_references_and_keep_reasons(tmp_path):
    base = tmp_path / "ws"
    base.mkdir()
    run = _make_run(base / "runs" / "run-1", canary=True)
    items = PR.inventory_run(run, workspace_base=base)
    by_rel = {item.rel: item for item in items}
    assert {item.category for item in items} >= {
        "attachment", "material_review", "input_snapshot", "workspace_context",
        "request_log", "checkpoint", "run_manifest", "revision_history", "export", "other",
    }
    assert all(item.path_safe and item.bytes > 0 and item.recheck_digest for item in items)
    assert by_rel["notes/attached/attach1-idea.md"].keep_reason == PR.KEEP_REASON_ATTACHMENT
    assert by_rel["inputs/notes.md"].references == ("run.json", "00_workspace_inputs.json")
    assert by_rel["context/checkpoint.json"].keep_reason == PR.KEEP_REASON_CHECKPOINT
    assert "checkpoint" in by_rel["context/request-0001-0.json"].keep_reason.lower() or by_rel[
        "context/request-0001-0.json"].eligible
    assert [item.rel for item in PR.preview_cleanup(items)] == ["context/request-0001-0.json"]
    text = PR.describe_inventory(items, PR.retention_for(run))
    assert "minimal" in text and "no automatic deletion" in text


def test_acceptance_chain_attach_uncheck_validate_cancel_confirm_resume(tmp_path):
    """Attach -> uncheck -> validate repeat -> cancel cleanup -> confirm -> reopen."""
    base = tmp_path / "ws"
    base.mkdir()
    source = tmp_path / "source-idea.md"
    source.write_text("Original source file", encoding="utf-8")
    run = _make_run(base / "runs" / "run-2")
    attached = _write(run / "notes/attached/attach2-source-idea.md", source.read_text(encoding="utf-8"))
    selected_inputs = ["notes/attached/attach2-source-idea.md"]
    # Uncheck from this run: only the selection changes, source and attached copy stay.
    selected_inputs = [rel for rel in selected_inputs if rel != "notes/attached/attach2-source-idea.md"]
    assert selected_inputs == []
    assert source.is_file() and attached.is_file()

    first = PR.inventory_run(run, workspace_base=base)
    candidates = PR.preview_cleanup(first)
    assert len(candidates) == 1
    # Validate repeat + cancel cleanup: nothing is deleted.
    assert [item.rel for item in PR.preview_cleanup(PR.inventory_run(run, workspace_base=base))] == [
        "context/request-0001-0.json"]
    cancelled = PR.execute_cleanup(candidates, set(), run_dir=run, workspace_base=base)
    assert cancelled["deleted"] == []
    assert (run / "context/request-0001-0.json").is_file()

    # Confirm cleanup of the rechecked eligible artifact.
    digests = {item.recheck_digest for item in candidates}
    result = PR.execute_cleanup(candidates, digests, run_dir=run, workspace_base=base)
    assert result["deleted"] == ["context/request-0001-0.json"]
    assert not (run / "context/request-0001-0.json").exists()
    assert source.is_file() and attached.is_file()
    assert (run / "inputs/notes.md").is_file()
    assert (run / "context/checkpoint.json").is_file()
    assert (run / "run.json").is_file()
    assert PR.preview_cleanup(PR.inventory_run(run, workspace_base=base)) == []


def test_cleanup_rechecks_digest_references_and_never_touches_other_runs(tmp_path):
    base = tmp_path / "ws"
    base.mkdir()
    run_a = _make_run(base / "runs" / "run-a")
    run_b = _make_run(base / "runs" / "run-b")
    candidates = PR.preview_cleanup(PR.inventory_run(run_a, workspace_base=base))
    assert len(candidates) == 1
    stale = candidates[0]
    # Content changed after preview: recheck refuses deletion.
    _write(run_a / "context/request-0001-0.json", "different prompt")
    result = PR.execute_cleanup(candidates, {stale.recheck_digest}, run_dir=run_a, workspace_base=base)
    assert result["deleted"] == []
    assert (run_a / "context/request-0001-0.json").is_file()

    # Reference appears in run.json: now ineligible and kept.
    manifest = json.loads((run_a / "run.json").read_text(encoding="utf-8"))
    manifest["steps"].append({"title": "Uses context/request-0001-0.json", "ok": True})
    _write(run_a / "run.json", json.dumps(manifest))
    assert PR.preview_cleanup(PR.inventory_run(run_a, workspace_base=base)) == []
    assert (run_a / "context/request-0001-0.json").is_file()

    # Full_log mode offers no cleanup candidates.
    full = _make_run(base / "runs" / "run-full", mode="full_log")
    assert PR.preview_cleanup(PR.inventory_run(full, workspace_base=base)) == []
    assert (full / "context/request-0001-0.json").is_file()
    assert (run_b / "context/request-0001-0.json").is_file()

    # Even a forged confirmed digest cannot delete a source attachment.
    attached = PR.classify("notes/attached/attach1-idea.md")
    assert attached[0] == "attachment"
    forged = PR.RetentionItem(
        rel="notes/attached/attach1-idea.md", bytes=10, path_safe=True,
        references=(), keep_reason="", eligible=True,
        recheck_digest=PR._bounded_digest(run_a / "notes/attached/attach1-idea.md"),
        category="attachment")
    result = PR.execute_cleanup([forged], {forged.recheck_digest}, run_dir=run_a, workspace_base=base)
    assert result["deleted"] == []
    assert (run_a / "notes/attached/attach1-idea.md").is_file()


def test_support_bundle_allowlist_has_no_canaries_and_needs_no_key(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    base = tmp_path / "ws"
    base.mkdir()
    run = _make_run(base / "runs" / "run-canary", canary=True)
    _write(run / ".env", "OPENROUTER_API_KEY=" + CANARY_KEY)
    items = PR.inventory_run(run, workspace_base=base)
    bundle = PR.build_support_bundle(
        app_version="1.2.3", retention_mode=PR.retention_for(run).mode,
        error_codes=PR.error_codes_from_run(run), counts=PR.counts_from_items(items),
        surrogate_ids=(PR.surrogate_id(str(run)), CANARY_ENDPOINT))
    assert set(bundle) == set(PR.SUPPORT_BUNDLE_FIELDS)
    assert bundle["app_version"] == "1.2.3"
    assert bundle["error_codes"] == ["CANARY-ERROR-5588"]
    assert bundle["counts"]["request_logs"] == 1
    assert bundle["counts"]["attachments"] == 1
    assert all(id.startswith("id-") for id in bundle["surrogate_ids"])
    raw = PR.describe_support_bundle(bundle)
    for canary in (CANARY_QUESTION, CANARY_CONTENT, CANARY_ENDPOINT, CANARY_KEY,
                   str(run), "messages", "prompt"):
        assert canary not in raw
    target = PR.export_support_bundle(bundle, tmp_path / "support.json")
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved == bundle
    with pytest.raises(PR.RetentionError):
        PR.export_support_bundle(bundle, tmp_path / "support.json")


def test_run_spec_and_worker_carry_retention_consistently(tmp_path):
    spec = RS.build_run_spec(
        workspace_base=tmp_path, workflow="literature_synthesis",
        question="How does retention affect local storage?", words=3000, requests=40,
        retention="full_log")
    assert spec.retention == "full_log"
    assert spec.to_dict()["retention"] == "full_log"
    common = dict(max_requests=40, article_words=3000, gates_enabled=True,
                  task_kind=spec.task_kind, run_experiments=False)
    worker = CrewWorker(spec.question, "offline", {}, retention="full_log",
                        run_spec=spec, **common)
    assert worker.args["retention"] == "full_log"
    with pytest.raises(RS.RunSpecChanged):
        CrewWorker(spec.question, "offline", {}, retention="minimal",
                   run_spec=spec, **common)


def test_ui_retention_dialog_and_remove_from_this_run_label(tmp_path):
    from PySide6.QtWidgets import QApplication
    from core import labs_ui, privacy_retention_ui as PRUI

    app = QApplication.instance() or QApplication([])
    assert app is not None
    base = tmp_path / "ws"
    base.mkdir()
    run = _make_run(base / "runs" / "run-ui")
    dialog = PRUI.RetentionDialog(None, run_dir=run, workspace_base=base)
    assert dialog.inventory.rowCount() == len(PR.inventory_run(run, workspace_base=base))
    dialog._preview_cleanup()
    assert len(dialog.cleanup_candidates) == 1
    dialog._cancel_cleanup()
    assert (run / "context/request-0001-0.json").is_file()
    dialog._preview_cleanup()
    dialog.confirm_cleanup.setChecked(True)
    dialog._execute_cleanup()
    assert not (run / "context/request-0001-0.json").exists()
    assert (run / "notes/attached/attach1-idea.md").is_file()
    assert set(dialog.refresh_bundle()) == set(PR.SUPPORT_BUNDLE_FIELDS)
    dialog.close()

    from PySide6.QtWidgets import QLineEdit
    setup = labs_ui.LabsSetup(QLineEdit())
    setup.show_files(["notes/attached/attach1-idea.md"])
    buttons = [setup.files_layout.itemAt(i).widget().findChildren(type(setup.attach))[0]
               for i in range(setup.files_layout.count())]
    assert all(button.text() == "Remove from this run" for button in buttons)
