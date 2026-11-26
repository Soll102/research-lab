"""Small, explicit live pipeline benchmark panel inside Labs."""
from __future__ import annotations

from argparse import Namespace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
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
        try:
            code = benchmark.run(
                self.args,
                should_stop=lambda: self.stop_requested,
                on_event=self.event.emit,
            )
            self.done.emit({"exit_code": code, "output": str(self.args.output),
                            "stopped": self.stop_requested})
        except Exception as exc:  # keep provider details visible, never credentials
            self.done.emit({"error": f"{type(exc).__name__}: {exc}"[:800],
                            "output": str(self.args.output),
                            "stopped": self.stop_requested})


class PipelineBenchmarkPanel(QWidget):
    """Run exactly one frozen benchmark case through the actual Labs pipeline."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.worker = None
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 14)
        root.setSpacing(12)

        title = QLabel("Labs pipeline test")
        title.setObjectName("pagehead")
        root.addWidget(title)
        intro = QLabel(
            "Run one frozen LabsPaperBench case through the real retrieval, writing, "
            "and evaluation pipeline. This sends requests to the selected provider; "
            "results are saved as a separate run and do not change the main leaderboard."
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        root.addWidget(intro)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        self.case = QComboBox()
        from benchmarks.labs.benchmark import dataset
        suite, _, _ = dataset()
        for row in suite["cases"]:
            self.case.addItem(f"{row['id']} — {row['question'][:94]}", row["id"])
        form.addRow("Frozen test case", self.case)

        self.requests = QSpinBox()
        self.requests.setRange(4, 40)
        self.requests.setValue(20)
        self.requests.setSuffix(" requests max")
        form.addRow("Request budget", self.requests)

        self.minutes = QSpinBox()
        self.minutes.setRange(1, 15)
        self.minutes.setValue(8)
        self.minutes.setSuffix(" minutes max")
        form.addRow("Time limit", self.minutes)
        provider = QLabel()
        provider.setObjectName("meta")
        provider.setTextFormat(Qt.PlainText)
        from . import storage
        provider.setText(f"{storage.get_api_provider()} · {storage.get_model()}")
        form.addRow("Selected model", provider)
        self.provider_label = provider
        root.addLayout(form)

        self.confirm = QCheckBox("I understand this runs a live model request and saves benchmark artifacts.")
        root.addWidget(self.confirm)

        actions = QHBoxLayout()
        self.start = QPushButton("Run one pipeline case")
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
        root.addStretch(1)

    def _start(self):
        from . import storage
        from .workspace import active_base
        from . import config
        from benchmarks.labs import benchmark

        if not self.confirm.isChecked():
            self.status.setText("Confirm the live run before starting.")
            return
        if not storage.get_api_key():
            self.status.setText("The selected provider has no API key. Check Settings first.")
            return
        if storage.get_api_provider() != "custom":
            from .model_policy import require_free_model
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
            case=[self.case.currentData()],
            resume=False,
            track="pipeline",
            variant="labs",
            model=storage.get_model(),
            judge_model=None,
            words=3000,
            requests=self.requests.value(),
            tokens=100000,
            step_seconds=90,
            minutes=self.minutes.value(),
        )
        self.output_path = str(output)
        self.status.setText("Preparing frozen inputs and starting the selected test case…")
        self.start.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.open_output.setEnabled(False)
        self.worker = PipelineBenchmarkWorker(args)
        self.worker.event.connect(self._on_event)
        self.worker.done.connect(self._on_done)
        self.worker.start()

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
        self.start.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.open_output.setEnabled(bool(self.output_path))
        if result.get("error"):
            self.status.setText(f"Pipeline test failed: {result['error']}\nSaved at: {self.output_path}")
        else:
            code = result.get("exit_code")
            prefix = "Stopped" if result.get("stopped") else ("Completed" if code == 0 else "Finished with findings")
            self.status.setText(f"{prefix}. Exit status {code}. Artifacts: {self.output_path}")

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
