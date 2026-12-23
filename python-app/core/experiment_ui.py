"""Trusted, single-owner review UI. Not a model tool or an autonomous executor."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import threading

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QPlainTextEdit, QPushButton, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from . import sandbox_experiments as E
from . import experiment_settings as S



def read_review(request: dict) -> tuple[dict, str, dict]:
    """Render and revalidate one exact source/data/metadata snapshot."""
    verified, source, spec = E.review_snapshot(Path(request["job_root"]))
    if (request.get("status") != "awaiting_user_approval"
            or request.get("approval_sha256") != verified["approval_sha256"]):
        raise PermissionError("Job changed. Prepare and review a fresh job.")
    return verified, source, spec


class ExperimentWorker(QThread):
    outcome = Signal(object)

    def __init__(self, request, approval, parent=None, *, preferences):
        super().__init__(parent)
        self.request = copy.deepcopy(request)
        self.approval = approval
        self.preferences = preferences
        self.stop_event = threading.Event()

    def run(self):
        try:
            _, _, spec = read_review(self.request)
            prefs = S.require_enabled(self.preferences)
            if (spec.get("runtime_backend") != prefs.runtime
                    or spec.get("image_digest") != prefs.dependency_profile.image_digest):
                raise PermissionError("Approved environment does not match Settings > Sandbox.")
            if self.stop_event.is_set():
                result = {"status": "cancelled", "host_fallback": False}
            elif self.approval != self.request["approval_sha256"]:
                raise PermissionError("Exact one-job approval is required")
            else:
                # Only this fixed isolated API. Never shell/eval/host Python fallback.
                result = E.run_prepared(Path(self.request["job_root"]),
                                        approval_sha256=self.approval,
                                        should_stop=self.stop_event.is_set)
        except Exception as exc:
            result = {"status": "blocked", "error": str(exc), "host_fallback": False}
        finally:
            self.approval = None
        self.outcome.emit(result)


class ExperimentDialog(QDialog):
    """Explicit local source picker -> immutable review -> one run -> fresh review."""

    def __init__(self, jobs_root: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Isolated experiment")
        self.setMinimumSize(640, 560)
        self.resize(850, 740)
        self.jobs_root = Path(jobs_root).absolute()
        self.preferences = S.require_enabled()
        self.source_path = None
        self.inputs = {}
        self.request = None
        self._worker = None
        self._consumed = False
        self._result = None
        layout = QVBoxLayout(self)
        intro = QLabel("Separate from Research and Write workflows. Choose benign code and data, "
                       "review the snapshot, then approve this one job. No automatic repairs or reruns.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.selection = QWidget()
        select = QVBoxLayout(self.selection)
        self.source_label = QLineEdit("No Python source selected")
        self.source_label.setReadOnly(True)
        select.addWidget(self.source_label)
        self.choose_source = QPushButton("Choose Python source")
        self.choose_source.clicked.connect(self._pick_source)
        select.addWidget(self.choose_source)
        self.input_list = QListWidget()
        self.input_list.setAccessibleName("Selected data files")
        select.addWidget(self.input_list, 1)
        data_row = QHBoxLayout()
        self.choose_data = QPushButton("Choose data files (up to 8)")
        self.choose_data.clicked.connect(self._pick_data)
        data_row.addWidget(self.choose_data)
        self.clear_data = QPushButton("Clear data")
        self.clear_data.clicked.connect(self._clear_data)
        data_row.addWidget(self.clear_data)
        select.addLayout(data_row)
        form = QFormLayout()
        prefs = self.preferences
        profile_note = QLabel(f"From Settings > Sandbox: {prefs.dependency_profile.label}; "
                              f"{S.RUNTIME_LABELS[prefs.runtime]}. {prefs.dependency_profile.notes}")
        profile_note.setWordWrap(True)
        form.addRow(profile_note)
        self.timeout = QSpinBox()
        self.timeout.setRange(1, 300)
        self.timeout.setValue(120)
        self.timeout.valueChanged.connect(self._invalidate)
        form.addRow("Wall time (seconds)", self.timeout)
        select.addLayout(form)
        note = QLabel("1 CPU, 512 MiB RAM, 64 PIDs, no network, verified private inputs, "
                      "64 MiB temporary storage, no writable host mounts. "
                      "Runtime availability is checked when you approve; failure never falls back.")
        note.setWordWrap(True)
        select.addWidget(note)
        self.prepare_button = QPushButton("Prepare snapshot for review (does not run)")
        self.prepare_button.clicked.connect(self._prepare)
        select.addWidget(self.prepare_button)
        self.tabs.addTab(self.selection, "1. Select")
        review = QWidget()
        review_layout = QVBoxLayout(review)
        review_layout.addWidget(QLabel("Approval fingerprint for this exact snapshot"))
        self.fingerprint_display = QLineEdit()
        self.fingerprint_display.setReadOnly(True)
        self.fingerprint_display.setAccessibleName("Review fingerprint (read-only)")
        review_layout.addWidget(self.fingerprint_display)
        self.review_meta = QPlainTextEdit()
        self.review_meta.setReadOnly(True)
        self.review_meta.setAccessibleName("Job paths, hashes and limits")
        review_layout.addWidget(self.review_meta, 1)
        self.source_preview = QPlainTextEdit()
        self.source_preview.setReadOnly(True)
        self.source_preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.source_preview.setAccessibleName("Exact staged Python source")
        review_layout.addWidget(self.source_preview, 2)
        self.confirm = QCheckBox("I reviewed this code, selected data and limits; run this job once.")
        self.confirm.toggled.connect(self._update_approval)
        review_layout.addWidget(self.confirm)
        self.fingerprint = QLineEdit()
        self.fingerprint.setPlaceholderText("Enter the complete 64-character approval SHA256 shown above")
        self.fingerprint.setMaxLength(64)
        self.fingerprint.setAccessibleName("One-job approval SHA256")
        self.fingerprint.textChanged.connect(self._update_approval)
        review_layout.addWidget(self.fingerprint)
        self.run_button = QPushButton("Approve and run once")
        self.run_button.setAutoDefault(False)
        self.run_button.clicked.connect(self._approve_run)
        self.run_button.setEnabled(False)
        review_layout.addWidget(self.run_button)
        self.tabs.addTab(review, "2. Review")
        self.result_preview = QPlainTextEdit()
        self.result_preview.setReadOnly(True)
        self.result_preview.setAccessibleName("Experiment result (plain text only)")
        self.tabs.addTab(self.result_preview, "3. Result")
        self.status = QLabel("Nothing is running. Selecting or previewing files never executes them.")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.cancel_button = QPushButton("Cancel job")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch()
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def _invalidate(self, *_):
        self.request = None
        self._consumed = False
        self.fingerprint.clear()
        self.confirm.setChecked(False)
        self.source_preview.clear()
        self.review_meta.clear()
        self.fingerprint_display.clear()
        self.run_button.setEnabled(False)

    def _pick_source(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose local source to review", "", "Python source (*.py)")
        if name:
            self._invalidate()
            self.source_path = Path(name).absolute()
            self.source_label.setText(str(self.source_path))

    def _pick_data(self):
        names, _ = QFileDialog.getOpenFileNames(self, "Choose data snapshots", "", "Data (*.csv *.tsv *.json *.jsonl *.txt)")
        if not names:
            return
        candidate = dict(self.inputs)
        for name in names:
            path = Path(name).absolute()
            if path.name in candidate and candidate[path.name] != path:
                self.status.setText("Two inputs have the same name. Rename one or clear the selection.")
                return
            candidate[path.name] = path
        if len(candidate) > 8:
            self.status.setText("Select at most 8 data files.")
            return
        self._invalidate()
        self.inputs = candidate
        self.input_list.clear()
        self.input_list.addItems([str(p) for p in self.inputs.values()])

    def _clear_data(self):
        self._invalidate()
        self.inputs.clear()
        self.input_list.clear()

    def _prepare(self):
        self._invalidate()
        try:
            if self.source_path is None:
                raise ValueError("Choose a Python source file first.")
            code = E._bytes(self.source_path, 128 * 1024).decode("utf-8-sig")
            prefs = S.require_enabled(self.preferences)
            profile = prefs.dependency_profile
            request = E.prepare_experiment(code, self.inputs, self.jobs_root,
                                           image_digest=profile.image_digest,
                                           runtime_backend=prefs.runtime,
                                           timeout_seconds=self.timeout.value())
            verified, exact_source, _ = read_review(request)
            # Paths are provenance labels; the source/data shown by hashes are independent snapshots.
            preview = {"profile": {"key": profile.key, "name": profile.label,
                                   "packages": dict(profile.packages), "notes": profile.notes},
                       "source_selected": str(self.source_path),
                       "data_selected": {name: str(path) for name, path in self.inputs.items()},
                       **verified}
            self.review_meta.setPlainText(json.dumps(preview, indent=2, ensure_ascii=False))
            self.source_preview.setPlainText(exact_source)
            self.request = verified
            self.fingerprint_display.setText(verified["approval_sha256"])
            self.tabs.setCurrentIndex(1)
            self.status.setText("Prepared, not executed. Review the exact code, paths, hashes and limits above.")
        except Exception as exc:
            self.status.setText("Preparation blocked: " + str(exc))

    def _update_approval(self, *_):
        ready = (self.request is not None and not self._consumed and self._worker is None
                 and self.confirm.isChecked()
                 and self.fingerprint.text() == self.request["approval_sha256"])
        self.run_button.setEnabled(bool(ready))

    def _approve_run(self):
        self._update_approval()
        if not self.run_button.isEnabled():
            return
        try:
            S.require_enabled(self.preferences)
            read_review(self.request)
        except Exception as exc:
            self._invalidate()
            self.status.setText("Approval refused: " + str(exc))
            return
        request = copy.deepcopy(self.request)
        approval = self.fingerprint.text()
        self._consumed = True  # failure/cancel also consumes this dialog's approval
        self.fingerprint.clear()
        self.confirm.setChecked(False)
        self.selection.setEnabled(False)
        self.confirm.setEnabled(False)
        self.fingerprint.setEnabled(False)
        self._worker = ExperimentWorker(request, approval, self, preferences=self.preferences)
        self._worker.outcome.connect(self._show_result)
        self._worker.finished.connect(self._finished)
        self.cancel_button.setEnabled(True)
        self.status.setText("Running only in the isolated container. Cancel waits for owned-container cleanup.")
        self.tabs.setCurrentIndex(2)
        self.result_preview.setPlainText("Running. Artifacts will only be displayed as data; nothing will auto-open.")
        self._worker.start()

    def _show_result(self, result):
        self._result = result
        self.result_preview.setPlainText(json.dumps(result, indent=2, ensure_ascii=False)[:512 * 1024])
        if result.get("cleanup_verified") is False:
            self.status.setText("Container cleanup could not be verified. Check the result details before retrying.")
        else:
            self.status.setText("Result: " + str(result.get("status", "unknown"))
                                + ". Outputs are untrusted data, not scientific validation. Prepare a fresh job to run again.")

    def _finished(self):
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self.selection.setEnabled(True)
        self.confirm.setEnabled(True)
        self.fingerprint.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self._update_approval()

    def _cancel(self):
        if self._worker is not None:
            self._worker.stop_event.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancellation requested. Waiting for container cleanup; keep this window open.")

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
