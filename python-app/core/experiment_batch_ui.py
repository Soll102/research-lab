"""Optional one-use GUI for the fixed CSV regression batch (never user Python)."""
from __future__ import annotations

import json
from pathlib import Path
import threading

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from . import experiment_settings as S


class BatchWorker(QThread):
    outcome = Signal(object)
    progress = Signal(object)

    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.stop_event = threading.Event()

    def run(self):
        try:
            self.outcome.emit((True, self.operation(self.stop_event.is_set, self.progress.emit)))
        except Exception as exc:
            self.outcome.emit((False, str(exc)))
        finally:
            self.operation = None


class RegressionBatchDialog(QDialog):
    """Prepare data-only trials, review fixed scope, and execute one approved batch."""

    def __init__(self, jobs_root: Path, parent=None):
        super().__init__(parent)
        self.preferences = S.require_enabled()
        self.jobs_root = Path(jobs_root).absolute()
        self.source_path = None
        self.plan = None
        self._worker = None
        self._consumed = False
        self._cancelling = False
        self.setWindowTitle("CSV regression batch")
        self.setMinimumSize(620, 500)
        self.resize(830, 690)
        layout = QVBoxLayout(self)
        intro = QLabel("Run 1–3 split seeds of the built-in linear regression template on a selected CSV. "
                       "Review and approve the whole batch once. No AI-written code, raw code, "
                       "follow-up trials, or reusable permission.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.selection = QWidget()
        form = QFormLayout(self.selection)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.path_label = QLineEdit("No CSV selected")
        self.path_label.setReadOnly(True)
        form.addRow("Input", self.path_label)
        self.pick_button = QPushButton("Choose CSV file")
        self.pick_button.clicked.connect(self._pick_csv)
        form.addRow(self.pick_button)
        self.feature = QLineEdit()
        self.feature.setPlaceholderText("Exact numeric column header")
        form.addRow("Feature column", self.feature)
        self.target = QLineEdit()
        self.target.setPlaceholderText("Exact numeric column header")
        form.addRow("Target column", self.target)
        self.seeds = QLineEdit("42")
        self.seeds.setMaxLength(32)
        self.seeds.setPlaceholderText("Example: 42, 43, 44")
        form.addRow("1–3 unique split seeds (0–65535)", self.seeds)
        self.test_percent = QSpinBox()
        self.test_percent.setRange(10, 40)
        self.test_percent.setValue(25)
        self.test_percent.setSuffix("%")
        form.addRow("Held-out test set", self.test_percent)
        self.timeout = QSpinBox()
        self.timeout.setRange(1, 30)
        self.timeout.setValue(30)
        self.timeout.setSuffix(" s")
        form.addRow("Time limit per trial", self.timeout)
        prefs = self.preferences
        environment = QLabel(f"From Settings > Sandbox: {prefs.dependency_profile.label}; "
                             f"{S.RUNTIME_LABELS[prefs.runtime]}.")
        environment.setWordWrap(True)
        form.addRow(environment)
        self.prepare_button = QPushButton("Prepare batch (does not run)")
        self.prepare_button.clicked.connect(self._prepare)
        form.addRow(self.prepare_button)
        self.tabs.addTab(self.selection, "1. Plan")
        self.review = QWidget()
        review = QVBoxLayout(self.review)
        review.addWidget(QLabel("Approval fingerprint for this exact batch"))
        self.fingerprint_display = QLineEdit()
        self.fingerprint_display.setReadOnly(True)
        review.addWidget(self.fingerprint_display)
        self.review_text = QPlainTextEdit()
        self.review_text.setReadOnly(True)
        self.review_text.setAccessibleName("Exact template, input hashes, trials and limits")
        review.addWidget(self.review_text, 1)
        self.confirm = QCheckBox("I reviewed the selected data and limits. Run this batch once.")
        self.confirm.toggled.connect(self._update_approval)
        review.addWidget(self.confirm)
        self.fingerprint = QLineEdit()
        self.fingerprint.setMaxLength(64)
        self.fingerprint.setPlaceholderText("Enter the complete review SHA256 shown above")
        self.fingerprint.textChanged.connect(self._update_approval)
        review.addWidget(self.fingerprint)
        self.run_button = QPushButton("Approve and run this batch once")
        self.run_button.setAutoDefault(False)
        self.run_button.clicked.connect(self._approve)
        self.run_button.setEnabled(False)
        review.addWidget(self.run_button)
        self.tabs.addTab(self.review, "2. Review")
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.tabs.addTab(self.result, "3. Result")
        self.status = QLabel("Select a local CSV and identify the two columns to compare.")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.cancel_button = QPushButton("Cancel work")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        actions.addWidget(self.cancel_button)
        actions.addStretch()
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        for field in (self.feature, self.target, self.seeds):
            field.textChanged.connect(self._invalidate)
        self.test_percent.valueChanged.connect(self._invalidate)
        self.timeout.valueChanged.connect(self._invalidate)

    def _invalidate(self, *_):
        self.plan = None
        self._consumed = False
        self.confirm.setChecked(False)
        self.fingerprint.clear()
        self.fingerprint_display.clear()
        self.review_text.clear()
        self._update_approval()

    def _pick_csv(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose the CSV for this batch", "", "CSV data (*.csv)")
        if name:
            self._invalidate()
            self.source_path = Path(name).absolute()
            self.path_label.setText(str(self.source_path))

    def _prepare(self):
        if self._worker is not None:
            return
        self._invalidate()
        try:
            from . import experiment_batch as B
            prefs = S.require_enabled(self.preferences)
            if self.source_path is None:
                raise ValueError("Choose a CSV input first.")
            try:
                seeds = tuple(int(value.strip()) for value in self.seeds.text().split(","))
            except ValueError as exc:
                raise ValueError("Enter one to three comma-separated integer seeds.") from exc
            path, root = self.source_path, self.jobs_root
            options = dict(feature=self.feature.text(), target=self.target.text(), seeds=seeds,
                           test_percent=self.test_percent.value(), timeout_seconds=self.timeout.value(),
                           profile_key=prefs.profile, runtime_backend=prefs.runtime,
                           settings_revision=prefs.revision)
        except (OSError, ValueError, ImportError) as exc:
            self.status.setText("Preparation blocked: " + str(exc))
            return
        self.status.setText("Preparing immutable CSV trials. No container is started.")
        self._start(lambda stop, progress: B.prepare_csv_regression(path, root, **options), self._prepared)

    def _start(self, operation, callback):
        self.selection.setEnabled(False)
        self.review.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self._cancelling = False
        self._worker = BatchWorker(operation, self)
        self._worker.outcome.connect(callback)
        self._worker.progress.connect(self._progress)
        self._worker.finished.connect(self._finished)
        self._worker.start()

    def _prepared(self, outcome):
        ok, value = outcome
        if self._cancelling:
            self.status.setText("Preparation cancelled. Nothing was executed.")
        elif not ok:
            self.status.setText("Preparation blocked: " + value)
        else:
            try:
                S.require_enabled(self.preferences)
            except (OSError, ValueError) as exc:
                self.status.setText("Preparation blocked: " + str(exc))
                return
            self.plan = value
            self.review_text.setPlainText(value.review_text)
            self.fingerprint_display.setText(value.review_sha256)
            self.tabs.setCurrentIndex(1)
            self.status.setText(f"Prepared {value.run_count} trial(s). Nothing was executed.")

    def _update_approval(self, *_):
        ready = (self.plan is not None and not self._consumed and self._worker is None
                 and self.confirm.isChecked() and self.fingerprint.text() == self.plan.review_sha256)
        self.run_button.setEnabled(bool(ready))

    def _approve(self):
        self._update_approval()
        if not self.run_button.isEnabled():
            return
        try:
            from . import experiment_batch as B
            prefs = S.require_enabled(self.preferences)
        except (OSError, ValueError, ImportError) as exc:
            self._invalidate()
            self.status.setText("Approval refused: " + str(exc))
            return
        plan, approval = self.plan, self.fingerprint.text()
        self._consumed = True
        self.fingerprint.clear()
        self.confirm.setChecked(False)
        self.result.setPlainText("Running approved trials only. No automatic follow-up.")
        self.tabs.setCurrentIndex(2)
        self.status.setText("Running only the approved batch. Cancel waits for container cleanup.")
        self._start(lambda stop, progress: B.run_batch(plan, approval_sha256=approval, should_stop=stop,
                                                       ensure_current=lambda: S.require_enabled(prefs),
                                                       on_progress=progress), self._completed)

    def _progress(self, progress):
        if isinstance(progress, dict) and not self._cancelling:
            self.result.setPlainText(json.dumps(progress, ensure_ascii=False, indent=2)[:16384])

    def _completed(self, outcome):
        ok, value = outcome
        self.result.setPlainText(json.dumps(value, ensure_ascii=False, indent=2)[:512*1024] if ok else value)
        status = value.get("status", "unknown") if ok and isinstance(value, dict) else "blocked"
        runs = value.get("runs", ()) if ok and isinstance(value, dict) else ()
        if any(isinstance(row, dict) and row.get("cleanup_verified") is False for row in runs):
            self.status.setText("Container cleanup could not be verified. Other trials were not started after this failure. "
                                "Check the result details before retrying.")
        else:
            self.status.setText(f"Batch: {status}. Results are not scientific validation. Prepare a new batch to retry.")

    def _finished(self):
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self.selection.setEnabled(True)
        self.review.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self._update_approval()

    def _cancel(self):
        if self._worker is not None:
            self._cancelling = True
            self._worker.stop_event.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancellation requested. Waiting for work to finish and clean up.")

    def can_close(self):
        if self._worker is not None:
            self._cancel()
            return False
        return True

    def reject(self):
        if self.can_close():
            super().reject()

    def closeEvent(self, event):
        if not self.can_close():
            event.ignore()
        else:
            super().closeEvent(event)
