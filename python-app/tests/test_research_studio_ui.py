"""R2-R5: End-to-end Qt tests for ResearchStudioPanel (Reviewer, Writing Assistant, Selective Rerun, Bounded Agent)."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import crew_graph as G
from core import crew_protocol as PROTOCOL
from core.research_studio_ui import ResearchStudioPanel


def _app():
    return QApplication.instance() or QApplication([])


def test_studio_end_to_end_demo_flow_and_workspace_isolation(tmp_path):
    _app()
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()

    # Seed ws_a with a manuscript containing a unit mismatch, a source CSV, and a saved run checkpoint.
    (ws_a / "source1.csv").write_text("trial,metric,value\ntrial-1,latency,14.2 ms\n", encoding="utf-8")
    (ws_a / "draft.md").write_text(
        "# Results\n\n"
        "| Trial | Value |\n|---|---|\n| T1 | 14.2 ms |\n\n"
        "The baseline latency measured 14.2 s under load [1].\n",
        encoding="utf-8",
    )

    nodes = G.nodes_for_kind("survey", allow_code=False, research_mode=None, autonomous=False)
    sig = PROTOCOL.digest([(n.name, n.deps) for n in nodes])
    receipts = {
        n.name: {
            "state": "complete",
            "workflow_version": PROTOCOL.WORKFLOW_VERSION,
            "output": {"ok": True},
            "output_sha256": PROTOCOL.digest({"ok": True}),
        }
        for n in nodes
    }
    ckpt_dir = ws_a / "runs" / "run-demo" / "context"
    ckpt_dir.mkdir(parents=True)
    (ckpt_dir / "checkpoint.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "options": {"task_kind": "survey", "run_experiments": False, "autonomous_web": False, "question": "Demo"},
                "max_requests": 20,
                "production_budget": {"max_requests": 20, "confirmed_http_attempts": 10, "actual_tokens": 5000, "usage_complete": True},
                "progress": {"graph_signature": sig, "completed_nodes": [n.name for n in nodes]},
                "context": {"node_receipts": receipts},
            }
        ),
        encoding="utf-8",
    )

    panel = ResearchStudioPanel(recipient_fn=lambda: "openrouter")
    panel.set_workspace(ws_a)

    # --- R2: Check locally, inspect unit mismatch, save human decision, export report ---
    panel.rev_ms_path.setText("draft.md")
    panel.rev_sources_path.setText("source1.csv")
    panel.btn_check_locally.click()
    assert panel.rev_findings.count() >= 1
    panel.rev_filter.setCurrentText("contradicted")
    assert panel.rev_findings.count() == 1
    assert "unit_mismatch" in panel.rev_inspector.toolTip()
    assert "Unit mismatch" in panel.rev_findings.currentItem().text()
    assert "14.2 ms" in panel.rev_inspector.toPlainText()

    panel.rev_reviewer_name.setText("dr-lin")
    panel.rev_decision_reason.setText("Correct unit s -> ms")
    panel.btn_rev_request.click()
    assert "request_revision" in panel.rev_inspector.toPlainText()
    panel.btn_export_review_md.click()
    assert (ws_a / "review_report.md").is_file()

    # --- R3: Load draft, compare scoped edit, accept, undo ---
    panel.w_ms_path.setText("draft.md")
    panel.btn_w_load.click()
    assert panel.w_versions.count() == 1
    panel.w_target_text.setText("The baseline latency measured 14.2 s under load [1].")
    panel.w_proposed_text.setPlainText("The baseline latency measured 14.2 ms under load [1].")
    panel.w_reason.setText("Fix unit mismatch")
    panel.btn_w_compare.click()
    assert "Units changed" in panel.w_diff.toPlainText()
    assert "− The baseline latency measured 14.2 s" in panel.w_diff.toPlainText()
    assert "+ The baseline latency measured 14.2 ms" in panel.w_diff.toPlainText()
    panel.btn_w_accept.click()
    assert panel.w_versions.count() == 2
    panel.btn_w_undo.click()
    assert panel.w_versions.count() == 3

    # --- R4: Preview selective rerun on run-demo ---
    assert panel.r_run_combo.count() == 0  # Other tools do not scan the history.
    panel.tabs.setCurrentIndex(2)
    assert panel.r_run_combo.count() == 1
    assert panel.r_change_kind.currentData() == "review_only"
    panel.btn_r_preview.click()
    preview_text = panel.r_preview_out.toPlainText()
    assert "Before you continue" in preview_text
    assert not panel.btn_r_start.isEnabled()  # Minimal fixture has no durable workspace or quota binding.
    assert "writer" in preview_text

    # --- R5: Build & approve bounded agent pilot plan ---
    panel.tabs.setCurrentIndex(3)
    panel.a_sources.setText("source1.csv")
    panel.a_reviewer.setText("dr-lin")
    panel.btn_a_plan.click()
    assert panel._agent_runner.state["status"] == "awaiting_plan_approval"
    assert "Awaiting approval" in panel.a_status.text()
    assert "No web search" in panel.a_plan_out.toPlainText()
    panel.btn_a_approve.click()
    assert "Ready to run" in panel.a_status.text()

    # --- Workspace switch to ws_b clears state cleanly ---
    panel.set_workspace(ws_b)
    assert panel.rev_findings.count() == 0
    assert panel.w_versions.count() == 0
    assert panel.r_run_combo.count() == 0
    assert panel.a_status.text() == "No plan created."
    panel.close()


def test_review_to_edit_tracks_duplicate_unicode_and_rechecks_saved_version(tmp_path):
    _app()
    claim = "The measured delay was 12 s [1]."
    original = f"# 🔎 Results\n\n{claim}\n\n{claim}\n"
    path = tmp_path / "draft.md"
    path.write_text(original, encoding="utf-8")
    (tmp_path / "source.csv").write_text("time\n12 ms")
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.rev_sources_path.setText("source.csv")
    panel.btn_check_locally.click()
    assert panel.rev_findings.count() == 2
    panel.rev_findings.setCurrentRow(1)
    panel.btn_rev_edit.click()
    assert panel.w_reader.textCursor().selectedText() == claim
    panel.w_proposed_text.setPlainText(claim.replace("12 s", "12 ms"))
    panel.btn_w_compare.click()
    panel.w_reason.setText("Use source unit")
    assert not panel.btn_w_accept.isEnabled()
    panel.btn_w_compare.click()
    panel.btn_w_accept.click()
    assert not panel.rev_findings.count()
    expected = original[:original.rindex(claim)] + claim.replace("12 s", "12 ms") + "\n"
    assert panel.w_reader.toPlainText() == expected
    assert path.read_text(encoding="utf-8") == original
    panel.btn_w_recheck.click()
    assert panel._review_report["summary"]["counts"]["contradicted"] == 1
    assert panel._review_report["summary"]["counts"]["supported"] == 1
    panel.close()

    reopened = ResearchStudioPanel()
    reopened.set_workspace(tmp_path)
    reopened.btn_w_load.click()
    assert reopened.w_reader.toPlainText() == expected
    reopened.w_versions.setCurrentRow(1)
    assert not reopened.btn_w_compare.isEnabled()
    reopened.btn_w_export.click()
    assert (tmp_path / "exports/draft-v1.md").read_text(encoding="utf-8") == original
    reopened.w_versions.setCurrentRow(0)
    reopened.btn_w_undo.click()
    assert reopened.w_versions.count() == 3
    assert reopened.w_reader.toPlainText() == original
    reopened.close()


def test_changed_evidence_blocks_review_and_workspace_switch_scrubs_inputs(tmp_path):
    _app()
    (tmp_path / "draft.md").write_text("The result was 20 ms [1].")
    source = tmp_path / "data.txt"
    source.write_text("20 s")
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.rev_sources_path.setText("data.txt")
    panel.btn_check_locally.click()
    panel.btn_rev_request.click()
    source.write_text("20 ms")
    panel.btn_export_review_json.click()
    assert not (tmp_path / "review_report.json").exists()
    assert not panel.btn_rev_request.isEnabled()
    panel.btn_check_locally.click()
    assert "request_revision" not in panel.rev_inspector.toPlainText()
    panel.btn_rev_edit.click()
    panel.w_proposed_text.setPlainText("The result was 22 ms [1].")
    panel.btn_w_compare.click()
    source.write_text("22 ms")
    panel.btn_w_accept.click()
    assert panel.w_versions.count() == 1
    panel.a_sources.setText("data.txt")
    panel.rev_decision_reason.setText("private")
    panel.set_workspace(None)
    for field in (panel.a_sources, panel.rev_decision_reason, panel.rev_sources_path, panel.w_target_text, panel.w_reason):
        assert not field.text()
    assert not panel.w_proposed_text.toPlainText()
    assert not panel.w_reader.toPlainText()
    panel.close()


def test_review_respects_library_selection_and_external_copy_consent(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from core.research_project import sha

    _app()
    base = tmp_path / "project"
    base.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("The result was 12 ms [1].")
    panel = ResearchStudioPanel()
    panel.set_workspace(base)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(outside), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Cancel)
    panel._browse(panel.rev_ms_path)
    assert not (base / "notes").exists()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    panel._browse(panel.rev_ms_path)
    assert (base / panel.rev_ms_path.text()).read_bytes() == outside.read_bytes()
    (base / "input,a.csv").write_text("12 ms")
    panel.add_library_source("input,a.csv", sha(b"12 ms"))
    panel.btn_check_locally.click()
    assert panel._review_report["summary"]["counts"]["supported"] == 1
    (base / "input,a.csv").write_text("12 s")
    panel.btn_check_locally.click()
    assert panel._review_report is None
    assert "Library source changed" in panel.rev_status.text()
    panel.close()


def test_pilot_approval_is_bound_to_source_contents_and_limits(tmp_path):
    _app()
    source = tmp_path / "source.txt"
    source.write_text("First")
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.a_sources.setText("source.txt")
    panel.btn_a_plan.click()
    panel.a_max_req.setValue(10)
    assert not panel.btn_a_approve.isEnabled()
    panel.btn_a_plan.click()
    source.write_text("Changed")
    panel.btn_a_approve.click()
    assert not panel.btn_a_approve.isEnabled()
    assert "changed" in panel.a_status.text()
    panel.btn_a_plan.click()
    panel.btn_a_stop.click()
    assert not panel.btn_a_approve.isEnabled()
    panel.close()


def test_writing_compare_citation_only_edit_does_not_flag_number_changes(tmp_path):
    _app()
    original = "Observed latency was 14.2 ms across 6 trials."
    amended = "Observed latency was 14.2 ms across 6 trials [1]."
    (tmp_path / "draft.md").write_text(original, encoding="utf-8")
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.w_ms_path.setText("draft.md")
    panel.btn_w_load.click()
    panel.w_target_text.setText(original)
    panel.w_proposed_text.setPlainText(amended)
    panel.btn_w_compare.click()
    shown = panel.w_diff.toPlainText()
    assert "Citations changed" in shown
    assert "Numbers changed" not in shown and "Units changed" not in shown
    assert "[1]" in shown
    panel.w_proposed_text.setPlainText(amended.replace("14.2", "24.2"))
    panel.btn_w_compare.click()
    assert "Numbers changed" in panel.w_diff.toPlainText()


def test_pdf_inspector_is_read_only_and_checks_the_physical_file(tmp_path):
    import fitz
    _app()

    def write_document(name, width):
        with fitz.open() as doc:
            doc.new_page(width=width)
            doc.new_page(width=width).insert_text((72, 72), "Response latency was 25 ms [1].")
            doc.save(tmp_path / name)

    write_document("draft.pdf", 550)
    write_document("source.pdf", 600)
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.rev_ms_path.setText("draft.pdf")
    panel.rev_sources_path.setText("source.pdf")
    panel.btn_check_locally.click()
    assert "Read-only PDF" in panel.rev_status.text()
    assert "Page 2" in panel.rev_findings.currentItem().text()
    assert panel.rev_inspector.toPlainText().count("Page 2") == 2
    assert not panel.btn_rev_edit.isEnabled() and not panel.btn_export_checked.isEnabled()
    assert panel.btn_export_review_json.isEnabled()
    panel.w_ms_path.setText("draft.pdf")
    panel.btn_w_load.click()
    assert "read-only" in panel.w_status.text()
    assert not list(tmp_path.glob(".labs-draft*"))
    # A new layout with identical extracted text cannot inherit the previous review.
    (tmp_path / "draft.pdf").unlink()
    write_document("draft.pdf", 650)
    assert not panel._review_current()
    panel.close()


def test_inspector_jumps_to_second_claim_and_exact_csv_cell_and_disables_changed_source(tmp_path):
    _app()
    claim = "The delay was 11 ms [1]."
    draft = "🧭 Context.\n\n" + claim + "\n\n" + claim
    (tmp_path / "draft.md").write_bytes(draft.encode())
    csv = 'label,value,unit\n"🏷️, trial",11,ms\n'
    (tmp_path / "evidence.csv").write_bytes(csv.encode())
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.rev_sources_path.setText("evidence.csv")
    panel.btn_check_locally.click()
    panel.rev_findings.setCurrentRow(panel.rev_findings.count() - 1)
    panel.rev_location.setCurrentIndex(1)
    cursor = panel.rev_inspector.textCursor()
    assert cursor.selectedText() == claim
    assert cursor.selectionStart() == len(draft[:draft.rindex(claim)].encode("utf-16-le")) // 2
    panel.rev_location.setCurrentIndex(2)
    assert "Row 2" in panel.rev_location.currentText()
    assert "value" in panel.rev_location.currentText()
    assert panel.rev_inspector.textCursor().selectedText() == "11"
    panel.rev_location.setCurrentIndex(0)
    assert "Number and unit match" in panel.rev_inspector.toPlainText()
    (tmp_path / "evidence.csv").write_text("label,value,unit\ntrial,11,s\n")
    panel.rev_location.setCurrentIndex(2)
    assert not panel._review_report and not panel.btn_rev_confirm.isEnabled()
    assert "out of date" in panel.rev_status.text()
    panel.close()
