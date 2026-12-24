"""No provider, profile, original inputs or free-form output in the shared QA log."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from record_workflow_progress import END, append_once, receipt
from core import run_record, run_summary


def saved_run(folder, *, sequence=1):
    draft = b"PRIVATE original draft"
    (folder / "08_report.md").write_bytes(draft)
    manifest = {
        "id": "PRIVATE-id", "run_id": "PRIVATE-id", "attempt_id": "PRIVATE-attempt",
        "commit_sequence": sequence, "summary_version": run_summary.SUMMARY_VERSION,
        "has_report": True, "report_sha256": run_record.sha(draft),
        "execution_status": "complete", "status": "needs_review",
        "readiness": {"state": "needs_review", "reasons": ["PRIVATE concern"]},
        "article_audit": {"issues": 3}, "question": "PRIVATE question",
        "error": "PRIVATE error", "steps": [{"content": "PRIVATE results"}],
    }
    manifest["commit_id"] = run_record.commit_id_for(manifest)
    (folder / "run.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_log_is_aggregate_only_and_idempotent_per_receipt(tmp_path):
    saved_run(tmp_path)
    log = tmp_path / "progress.md"
    log.write_text("Kế hoạch\n" + END + "\nĐang làm\n", encoding="utf-8")
    row = receipt(tmp_path, "paper4", "56ce885")
    assert "complete | needs_review | — | — | 3" in row
    assert "PRIVATE" not in row
    assert append_once(row, log)
    before = log.read_bytes()
    assert not append_once(row, log)
    assert log.read_bytes() == before
    saved_run(tmp_path, sequence=2)
    assert append_once(receipt(tmp_path, "paper4", "56ce885"), log)
    text = log.read_text(encoding="utf-8")
    assert text.count("| paper4 |") == 2
    assert text.startswith("Kế hoạch\n") and text.endswith(END + "\nĐang làm\n")


def test_reject_changed_drafts_manifests_and_free_text(tmp_path):
    saved_run(tmp_path)
    with pytest.raises(ValueError, match="anonymous"):
        receipt(tmp_path, "private | data", "56ce885")
    with pytest.raises(ValueError, match="revision"):
        receipt(tmp_path, "qa1", "secret")
    (tmp_path / "08_report.md").write_bytes(b"edited")
    with pytest.raises(ValueError, match="changed"):
        receipt(tmp_path, "qa1", "56ce885")
    path = tmp_path / "run.json"
    path.write_text(path.read_text(encoding="utf-8").replace("complete", "paused"), encoding="utf-8")
    with pytest.raises(ValueError, match="commit"):
        receipt(tmp_path, "qa1", "56ce885")
    log = tmp_path / "progress.md"
    log.write_text("do not overwrite", encoding="utf-8")
    with pytest.raises(ValueError, match="QA table"):
        append_once("row <!-- receipt-marker -->", log)
    assert log.read_text(encoding="utf-8") == "do not overwrite"
