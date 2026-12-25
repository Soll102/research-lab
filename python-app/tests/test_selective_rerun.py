"""R4: Selective rerun planner tests — impact analysis, dry-run DAG preview, permissions and budget."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import crew_graph as G
from core import crew_protocol as PROTOCOL
from core.selective_rerun import analyze_change_impact, preview_selective_rerun


def _make_checkpoint(
    run_dir: Path,
    *,
    task_kind: str = "survey",
    completed_nodes: list[str] | None = None,
    max_requests: int = 20,
    confirmed_http: int = 10,
    corrupt_receipt_for: str = "",
) -> Path:
    nodes = G.nodes_for_kind(task_kind, allow_code=False, research_mode=None, autonomous=False)
    sig = PROTOCOL.digest([(n.name, n.deps) for n in nodes])
    if completed_nodes is None:
        completed_nodes = [n.name for n in nodes]
    receipts = {}
    for n in nodes:
        if n.name not in completed_nodes:
            continue
        out = {"ok": True, "node": n.name}
        digest = "0" * 64 if n.name == corrupt_receipt_for else PROTOCOL.digest(out)
        receipts[n.name] = {
            "state": "complete",
            "workflow_version": PROTOCOL.WORKFLOW_VERSION,
            "output": out,
            "output_sha256": digest,
        }
    ckpt = {
        "schema": 1,
        "options": {
            "task_kind": task_kind,
            "run_experiments": False,
            "autonomous_web": False,
            "question": "Compare retrieval latency across systems",
        },
        "max_requests": max_requests,
        "production_budget": {
            "max_requests": max_requests,
            "confirmed_http_attempts": confirmed_http,
            "actual_tokens": 12000,
            "usage_complete": True,
        },
        "progress": {
            "graph_signature": sig,
            "completed_nodes": completed_nodes,
        },
        "context": {
            "node_receipts": receipts,
        },
    }
    ctx = run_dir / "context"
    ctx.mkdir(parents=True, exist_ok=True)
    (ctx / "checkpoint.json").write_text(json.dumps(ckpt, indent=2), encoding="utf-8")
    return ctx / "checkpoint.json"


def test_analyze_change_impact_covers_r4_matrix():
    prose = analyze_change_impact("prose_edit")
    assert prose.recommended_node == "reviewer"
    assert "sources" in prose.retained
    assert prose.requires_reconsent is False

    meas = analyze_change_impact("measurement_change")
    assert meas.recommended_node == "writer"
    assert meas.requires_data_reapproval is True
    assert meas.requires_reconsent is True

    rev = analyze_change_impact("review_only")
    assert rev.recommended_node == "reviewer"
    assert "selected_manuscript" in rev.retained

    consent = analyze_change_impact("recipient_or_consent_change")
    assert consent.recommended_node == ""
    assert consent.requires_reconsent is True

    unknown = analyze_change_impact("something_unusual")
    assert unknown.uncertainty_notice != ""


def test_preview_selective_rerun_retains_discovery_and_does_not_mutate_disk(tmp_path):
    run_dir = tmp_path / "run-1"
    ckpt_path = _make_checkpoint(run_dir, max_requests=20, confirmed_http=12)
    before_bytes = ckpt_path.read_bytes()

    # Rerun from reviewer keeps writer and all discovery/planning nodes.
    rev_plan = preview_selective_rerun(run_dir, "reviewer")
    assert rev_plan["can_rerun"] is True
    assert "writer" in rev_plan["retained_nodes"]
    assert "reviewer" in rev_plan["rerun_nodes"]
    assert "writer" not in rev_plan["rerun_nodes"]
    assert rev_plan["budget"]["remaining_requests"] == 8

    # Rerun from writer keeps discovery/planning nodes and invalidates writer + reviewer.
    write_plan = preview_selective_rerun(run_dir, "writer")
    assert write_plan["can_rerun"] is True
    assert "writer" in write_plan["rerun_nodes"]
    assert "reviewer" in write_plan["rerun_nodes"]
    assert "manager" in write_plan["retained_nodes"]

    # Legacy experiment node is rejected in R4.
    exp_plan = preview_selective_rerun(run_dir, "experiment")
    assert exp_plan["can_rerun"] is False

    # Read-only guarantee: checkpoint bytes untouched.
    assert ckpt_path.read_bytes() == before_bytes


def test_preview_selective_rerun_blocks_exhausted_budget_and_corrupt_receipt(tmp_path):
    run_zero = tmp_path / "run-zero"
    _make_checkpoint(run_zero, max_requests=20, confirmed_http=20)
    plan_zero = preview_selective_rerun(run_zero, "reviewer")
    assert plan_zero["can_rerun"] is False
    assert any("limit reached" in b.lower() for b in plan_zero["blockers"])

    run_bad = tmp_path / "run-bad"
    _make_checkpoint(run_bad, max_requests=20, confirmed_http=5, corrupt_receipt_for="manager")
    plan_bad = preview_selective_rerun(run_bad, "writer")
    assert plan_bad["can_rerun"] is False
    assert any("manager" in b for b in plan_bad["blockers"])


def test_selective_rerun_has_no_qt_http_or_benchmark_imports():
    path = ROOT / "core" / "selective_rerun.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"PySide6", "PyQt5", "PyQt6", "qtpy", "httpx", "requests", "urllib", "benchmarks", "providers", "services"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
