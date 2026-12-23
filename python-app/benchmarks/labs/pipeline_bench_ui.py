"""Frozen benchmark runs and verifiable diagnostics inside Labs."""
from __future__ import annotations

from argparse import Namespace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSpinBox, QVBoxLayout, QWidget, QTableView, QHeaderView,
)


class PipelineBenchmarkWorker(QThread):
    event = Signal(object)
    done = Signal(object)

    def __init__(self, args):
        super().__init__()
        self.args = args
        self.stop_requested = False

    def stop(self):
        self.stop_requested = True

    def run(self):
        from benchmarks.labs import benchmark
        from .inspection import inspect_benchmark
        try:
            code = benchmark.run(
                self.args,
                should_stop=lambda: self.stop_requested,
                on_event=self.event.emit,
            )
            record = inspect_benchmark(self.args.output)
            self.done.emit({"exit_code": code, "output": str(self.args.output),
                            "stopped": self.stop_requested, "benchmark": record})
        except Exception as exc:  # keep provider details visible, never credentials
            self.done.emit({"error": f"{type(exc).__name__}: {exc}"[:800],
                            "output": str(self.args.output),
                            "stopped": self.stop_requested})


class BenchmarkInspectionWorker(QThread):
    done = Signal(object)

    def __init__(self, path):
        super().__init__()
        self.path = Path(path)
        self.stop_requested = False

    def stop(self):
        self.stop_requested = True

    def run(self):
        from .inspection import inspect_benchmark
        try:
            record = inspect_benchmark(self.path, should_stop=lambda: self.stop_requested)
            self.done.emit({"output": str(self.path), "benchmark": record, "stopped": self.stop_requested})
        except (ValueError, OSError, KeyError, TypeError, InterruptedError) as exc:
            self.done.emit({"output": str(self.path), "error": str(exc), "stopped": self.stop_requested})


class PipelineBenchmarkPanel(QWidget):
    """Run or inspect a frozen suite; never display an internal self-score."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.worker = None
        self.close_when_done = False
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 14)
        root.setSpacing(12)

        title = QLabel("Labs benchmark")
        title.setObjectName("pagehead")
        root.addWidget(title)
        intro = QLabel(
            "Measure Labs on frozen cases with known reference targets. Compare the Labs writer "
            "with a single-pass baseline using the same inputs, model and budgets. "
            "Citation metrics describe source selection; blinded review assesses writing quality."
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        root.addWidget(intro)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.case = QComboBox()
        self.case.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.case.setMinimumContentsLength(18)
        from benchmarks.labs.benchmark import dataset
        suite, _, _ = dataset()
        self.case.addItem(f"Full suite — {len(suite['cases'])} cases", None)
        for row in suite["cases"]:
            self.case.addItem(f"{row['id']} — {row['question'][:94]}", row["id"])
        form.addRow("Frozen test case", self.case)

        self.track = QComboBox()
        for label, value in (("Full production pipeline", "pipeline"), ("Writing only", "writing"),
                             ("Source discovery", "discovery")):
            self.track.addItem(label, value)
        form.addRow("Track", self.track)
        self.variant = QComboBox()
        self.variant.addItem("Labs section writer", "labs")
        self.variant.addItem("Single-pass baseline", "single-pass")
        form.addRow("Variant", self.variant)

        self.requests = QSpinBox()
        self.requests.setRange(4, 200)
        self.requests.setValue(80)
        self.requests.setSuffix(" requests per case")
        form.addRow("Request budget", self.requests)

        self.minutes = QSpinBox()
        self.minutes.setRange(1, 120)
        self.minutes.setValue(20)
        self.minutes.setSuffix(" minutes per case")
        form.addRow("Time limit", self.minutes)
        self.tokens = QSpinBox()
        self.tokens.setRange(10000, 2000000)
        self.tokens.setSingleStep(10000)
        self.tokens.setValue(250000)
        self.tokens.setSuffix(" tokens per case")
        form.addRow("Token budget", self.tokens)
        provider = QLabel()
        provider.setWordWrap(True)
        provider.setObjectName("meta")
        provider.setTextFormat(Qt.PlainText)
        from core import storage
        provider.setText(f"{storage.get_api_provider()} · {storage.get_model()}")
        form.addRow("Selected model", provider)
        self.provider_label = provider
        root.addLayout(form)

        self.confirm = QCheckBox("Allow live model requests")
        self.confirm.setToolTip("Run the selected cases with the provider and save benchmark artifacts.")
        root.addWidget(self.confirm)

        actions = QHBoxLayout()
        self.start = QPushButton("Run benchmark")
        self.start.setObjectName("primary")
        self.start.clicked.connect(self._start)
        actions.addWidget(self.start)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("danger")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop)
        actions.addWidget(self.stop_button)
        actions.addStretch(1)
        root.addLayout(actions)

        self.status = QLabel("No run started.")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.status)
        self.open_output = QPushButton("Open last run folder")
        self.open_output.setEnabled(False)
        self.open_output.clicked.connect(self._open_output)
        root.addWidget(self.open_output, 0, Qt.AlignLeft)
        self.output_path = ""

        saved = QHBoxLayout()
        self.saved_path = QLineEdit()
        self.saved_path.setPlaceholderText("Saved LabsPaperBench run folder")
        self.saved_path.setAccessibleName("Saved benchmark folder")
        self.load = QPushButton("Inspect saved benchmark…")
        self.load.clicked.connect(self._inspect)
        saved.addWidget(self.saved_path, 1)
        saved.addWidget(self.load)
        root.addLayout(saved)
        self.summary = QLabel("No benchmark loaded. Independent writing quality: unassessed.")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)
        root.addWidget(self.summary)
        self.results = QTableView()
        self.results.setMinimumHeight(140)
        self.results.setAccessibleName("Measured benchmark results")
        self.results.setEditTriggers(QTableView.NoEditTriggers)
        self.results.setSelectionBehavior(QTableView.SelectRows)
        self.results_model = QStandardItemModel(0, 13, self)
        self.results_model.setHorizontalHeaderLabels([
            "Case", "Status", "Words", "Citation precision", "Must-cite recall", "Invalid refs",
            "Missing sources", "Structure findings", "Language findings", "Repeated paragraphs", "Requests", "Actual tokens", "Seconds",
        ])
        self.results.setModel(self.results_model)
        self.results.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.results.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        root.addWidget(self.results, 1)
        for control in (self.case,self.track,self.variant,self.requests,self.minutes,self.tokens,self.confirm,
                        self.start,self.stop_button,self.open_output,self.saved_path,self.load):
            control.setMinimumHeight(34)

    def set_benchmark(self, record):
        self.results_model.removeRows(0, self.results_model.rowCount())
        stats = record["summary"]
        config = record["config"]
        self.summary.setText(
            f"{record['suite']} · {record['track']} · {record['variant']} · {config['model']}\n"
            f"Completed {stats['completed']}/{stats['selected']} · failed {stats['failed']} · "
            f"pending {stats['pending']}. Independent writing quality: unassessed.\n"
            + record["scope"]
        )
        def cell(value):
            if value is None:
                return "—"
            return f"{value:.3f}" if type(value) is float else str(value)
        for row in record["cases"]:
            citation = row.get("citation") or {}
            validation = row.get("article_validation")
            structure = ([*validation.get("missing_sections", []), *validation.get("duplicate_sections", []),
                          *validation.get("editorial_issues", [])] if isinstance(validation, dict) else None)
            values = [row["id"], row["status"], row.get("words"), citation.get("precision"),
                      citation.get("must_cite_recall"), row.get("bad_citation_indices"), citation.get("missing"),
                      structure, row.get("language_issues"), row.get("duplicate_paragraphs"),
                      row.get("calls"), row.get("tokens"), row.get("elapsed_seconds")]
            self.results_model.appendRow([QStandardItem(cell(v)) for v in values])

    def set_busy(self, busy):
        for control in (self.start, self.case, self.track, self.variant, self.requests, self.minutes,
                        self.tokens, self.confirm, self.load, self.saved_path):
            control.setEnabled(not busy)
        self.stop_button.setEnabled(busy and self.worker is not None)

    def _launch(self, worker):
        self.worker = worker
        self._result = None
        worker.done.connect(self._on_done)
        worker.finished.connect(self._finished)
        self.set_busy(True)
        self.window._set_workspace_busy(True)
        worker.start()

    def _inspect(self):
        if self.window._workspace_busy():
            self.status.setText("Wait for the active workspace operation to finish.")
            return
        path = self.saved_path.text().strip() or QFileDialog.getExistingDirectory(self, "Choose saved benchmark")
        if path:
            self.saved_path.setText(path)
            self.status.setText("Verifying frozen inputs, receipts and manuscript hashes…")
            self._launch(BenchmarkInspectionWorker(path))

    def _start(self):
        from core import storage
        from core.workspace import active_base
        from benchmarks.labs import benchmark

        if self.window._workspace_busy():
            self.status.setText("Wait for the active workspace operation to finish.")
            return
        if not self.confirm.isChecked():
            self.status.setText("Confirm the live run before starting.")
            return
        if not storage.get_api_key():
            self.status.setText("The selected provider has no API key. Check Settings first.")
            return
        if storage.get_api_provider() != "custom":
            from core.model_policy import require_free_model
            try:
                require_free_model(storage.get_model())
            except ValueError as exc:
                self.status.setText(str(exc))
                return

        run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:6]
        output = active_base() / "benchmarks" / "app-pipeline" / run_id
        args = Namespace(
            data=benchmark.DATA,
            output=Path(output),
            case=[self.case.currentData()] if self.case.currentData() else None,
            resume=False,
            track=self.track.currentData(),
            variant=self.variant.currentData(),
            model=storage.get_model(),
            judge_model=None,
            words=3000,
            requests=self.requests.value(),
            tokens=self.tokens.value(),
            step_seconds=180,
            minutes=self.minutes.value(),
        )
        self.output_path = str(output)
        self.status.setText("Preparing frozen inputs and starting the selected test case…")
        self.open_output.setEnabled(False)
        self.provider_label.setText(f"{storage.get_api_provider()} · {storage.get_model()}")
        worker = PipelineBenchmarkWorker(args)
        worker.event.connect(self._on_event)
        self._launch(worker)

    def _on_event(self, event):
        if not isinstance(event, dict):
            return
        kind = event.get("event")
        if kind == "case_start":
            self.status.setText(f"Running {event.get('case')} through the Labs pipeline…")
        elif kind == "case_end":
            self.status.setText(
                f"Case {event.get('case')}: {event.get('status')} · "
                f"{event.get('calls', 0)} model requests. "
                f"{event.get('error') or ''}".strip()
            )

    def _on_done(self, result):
        self._result = result

    def _finished(self):
        result = self._result or {"error": "Benchmark worker ended without a result."}
        self.worker = None
        self.set_busy(False)
        self.window._set_workspace_busy(False)
        self.output_path = result.get("output", self.output_path)
        self.open_output.setEnabled(bool(self.output_path))
        if result.get("benchmark"):
            self.set_benchmark(result["benchmark"])
            self.saved_path.setText(self.output_path)
        if result.get("error"):
            self.results_model.removeRows(0, self.results_model.rowCount())
            self.summary.setText("Benchmark unavailable; no metrics or quality result inferred.")
            self.status.setText(f"Benchmark unavailable: {result['error']}\nArtifacts: {self.output_path}")
        else:
            code = result.get("exit_code")
            prefix = "Stopped" if result.get("stopped") else ("Verified saved results" if code is None else
                     "Completed" if code == 0 else "Finished with incomplete or failed cases")
            self.status.setText(f"{prefix}. Artifacts: {self.output_path}")
        if self.close_when_done:
            self.window.close()

    def can_close(self):
        if self.worker is None:
            return True
        self.close_when_done = True
        self._stop()
        return False

    def _stop(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.stop_button.setEnabled(False)
            self.status.setText("Stop requested; waiting for the current request to finish…")

    def _open_output(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if self.output_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.output_path))
