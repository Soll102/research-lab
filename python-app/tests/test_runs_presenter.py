"""ARC-01: Qt-free RunsPresenter tests — 250 runs, filtering, pagination, workspace switch and stale callbacks."""
from __future__ import annotations

import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.runs_presenter import RunsPresenter


def _synthetic_rows(count: int = 250) -> list[dict]:
    rows = []
    for idx in range(1, count + 1):
        rows.append(
            {
                "run_id": f"run-{idx:03d}",
                "attempt_id": f"att-{idx:03d}",
                "dir": f"/ws/runs/run-{idx:03d}",
                "question": f"Long research question {idx}…",
                "search_question": f"Long research question {idx} with tail keyword TAIL_{idx:03d}",
                "execution_status": "complete" if idx % 2 == 0 else "awaiting_approval",
                "project_id": "proj-a" if idx <= 125 else "proj-b",
            }
        )
    return rows


def test_runs_presenter_finds_1_101_250_paginates_and_guards_stale_callbacks(tmp_path):
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()

    presenter = RunsPresenter(page_size=25)
    epoch_a = presenter.set_workspace(ws_a)
    assert presenter.apply_catalog(epoch_a, _synthetic_rows(250)) is True
    assert presenter.total_pages() == 10
    assert len(presenter.page_rows()) == 25

    # Find positions 1, 101, 250 by tail keyword in long question.
    for pos in (1, 101, 250):
        presenter.set_filters(query=f"TAIL_{pos:03d}")
        found = presenter.filtered_rows()
        assert len(found) == 1 and found[0]["run_id"] == f"run-{pos:03d}"

    # Filter by project & status, preserve filters across in-workspace refresh.
    presenter.set_filters(query="", status="awaiting_approval", project_id="proj-b")
    assert all(r["project_id"] == "proj-b" and r["execution_status"] == "awaiting_approval" for r in presenter.filtered_rows())
    epoch_refresh = presenter.begin_refresh()
    assert presenter.status_filter == "awaiting_approval"
    assert presenter.project_filter == "proj-b"
    # Late callback from old epoch is rejected.
    assert presenter.apply_catalog(epoch_a, _synthetic_rows(10)) is False
    assert presenter.apply_catalog(epoch_refresh, _synthetic_rows(250)) is True

    # Selection A -> B rejects late callback from A.
    tok_a = presenter.select_run("run-001", "att-001")
    tok_b = presenter.select_run("run-002", "att-002")
    assert presenter.is_selection_current(tok_a) is False
    assert presenter.is_selection_current(tok_b) is True

    # Attempt mismatch in lazy detail update is rejected.
    assert presenter.update_row_detail(epoch_refresh, "/ws/runs/run-001", {"run_id": "run-001", "attempt_id": "att-WRONG", "question": "Bad"}) is False
    assert presenter.update_row_detail(epoch_refresh, "/ws/runs/run-001", {"run_id": "run-001", "attempt_id": "att-001", "question": "Updated"}) is True

    # Switching to workspace B clears filters, query, rows, and invalidates selection B.
    epoch_b = presenter.set_workspace(ws_b)
    assert presenter.query == ""
    assert presenter.status_filter == "all"
    assert presenter.project_filter == "all"
    assert presenter.filtered_rows() == []
    assert presenter.is_selection_current(tok_b) is False
    assert presenter.apply_catalog(epoch_refresh, _synthetic_rows(5)) is False
    assert presenter.apply_catalog(epoch_b, _synthetic_rows(3)) is True
    assert len(presenter.filtered_rows()) == 3


def test_runs_presenter_has_no_qt_http_or_benchmark_imports():
    path = ROOT / "core" / "runs_presenter.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"PySide6", "PyQt5", "PyQt6", "qtpy", "httpx", "requests", "urllib", "benchmarks", "providers", "services"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
