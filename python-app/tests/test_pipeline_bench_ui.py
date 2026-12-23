"""Offline benchmark controls and results never invent a manuscript grade."""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def panel():
    from PySide6.QtWidgets import QApplication, QWidget
    from benchmarks.labs.pipeline_bench_ui import PipelineBenchmarkPanel
    app = QApplication.instance() or QApplication([])
    class Window(QWidget):
        def _workspace_busy(self):
            return False
        def _set_workspace_busy(self, busy):
            self.busy = busy
    window = Window()
    widget = PipelineBenchmarkPanel(window)
    yield widget
    widget.close()
    app.processEvents()


def test_suite_and_ablation_controls_use_current_cli_budgets(panel):
    assert panel.case.currentData() is None and panel.case.count() == 11
    assert panel.track.currentData() == "pipeline"
    assert {panel.variant.itemData(i) for i in range(panel.variant.count())} == {"labs", "single-pass"}
    assert panel.requests.value() == 80 and panel.tokens.value() == 250000 and panel.minutes.value() == 20


def test_verified_results_display_pending_and_unassessed_quality(panel, tmp_path):
    from benchmark_fixtures import saved_run
    from benchmarks.labs.inspection import inspect_benchmark
    record = inspect_benchmark(saved_run(tmp_path / "suite"))
    record["cases"].append({"id": "not-yet-run", "status": "pending", "completed": None})
    record["summary"].update(selected=3, pending=1)
    panel.set_benchmark(record)
    assert panel.results_model.rowCount() == 3
    assert "Completed 2/3" in panel.summary.text() and "pending 1" in panel.summary.text()
    assert "unassessed" in panel.summary.text() and "/100" not in panel.summary.text()
    assert panel.results_model.item(2, 3).text() == "—"
    assert panel.results_model.item(0, 4).text() == "0.000"


def test_invalid_saved_result_clears_previous_metrics(panel):
    panel.results_model.insertRow(0)
    panel._on_done({"output": "missing", "error": "Assessed report changed"})
    panel._finished()
    assert panel.results_model.rowCount() == 0
    assert "unavailable" in panel.summary.text() and "report changed" in panel.status.text()


def test_live_run_needs_explicit_selection_in_ui(panel):
    panel._start()
    assert "Confirm" in panel.status.text() and panel.worker is None
