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
    assert "unit_mismatch" in panel.rev_inspector.toPlainText()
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
    panel.w_proposed_text.setText("The baseline latency measured 14.2 ms under load [1].")
    panel.w_reason.setText("Fix unit mismatch")
    panel.btn_w_compare.click()
    assert "units_changed=True" in panel.w_diff.toPlainText()
    panel.btn_w_accept.click()
    assert panel.w_versions.count() == 2
    panel.btn_w_undo.click()
    assert panel.w_versions.count() == 3

    # --- R4: Preview selective rerun on run-demo ---
    assert panel.r_run_combo.count() == 1
    panel.r_node_combo.setCurrentText("reviewer")
    panel.btn_r_preview.click()
    preview_text = panel.r_preview_out.toPlainText()
    assert "Can rerun: True" in preview_text
    assert "writer" in preview_text

    # --- R5: Build & approve bounded agent pilot plan ---
    panel.a_sources.setText("source1.csv")
    panel.a_reviewer.setText("dr-lin")
    panel.btn_a_plan.click()
    assert "awaiting_plan_approval" in panel.a_status.text()
    assert "Outside web search: False" in panel.a_plan_out.toPlainText()
    panel.btn_a_approve.click()
    assert "Status: ready" in panel.a_status.text()

    # --- Workspace switch to ws_b clears state cleanly ---
    panel.set_workspace(ws_b)
    assert panel.rev_findings.count() == 0
    assert panel.w_versions.count() == 0
    assert panel.r_run_combo.count() == 0
    assert panel.a_status.text() == "No plan created."
    panel.close()
