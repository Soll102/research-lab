"""Shared approval dialog and cancellable background work for Research Studio."""
from __future__ import annotations

from threading import Event

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from . import studio_requests
from .content_safety import redact_credentials
from .workers import Worker


def approve_once(parent, preview, omitted):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Review exactly what will be sent")
    dialog.resize(680, 540)
    layout = QVBoxLayout(dialog)
    description = QLabel(
        f"OpenRouter  ·  {preview.model}\n1 request  ·  up to {preview.token_limit:,} tokens"
        f"  ·  {preview.max_output:,} output tokens included"
    )
    description.setWordWrap(True)
    layout.addWidget(description)
    if omitted:
        note = QLabel("Excluded local or additional sources  ·  " + ", ".join(omitted))
        note.setWordWrap(True)
        layout.addWidget(note)
    body = QPlainTextEdit()
    body.setReadOnly(True)
    body.setAccessibleName("Full request instructions and selected text")
    body.setPlainText(preview.instructions + "\n\n" + preview.data)
    layout.addWidget(body)
    info = QLabel("This approval applies to the text shown above once. The original draft stays unchanged.")
    info.setWordWrap(True)
    layout.addWidget(info)
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
    send = buttons.addButton("Approve and send", QDialogButtonBox.AcceptRole)
    send.setObjectName("primary")
    send.setAutoDefault(False)
    buttons.button(QDialogButtonBox.Cancel).setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    result = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    return result


class StudioTasks(QObject):
    """One job per panel. Deliver results on Qt's owning thread only in the same workspace."""

    busyChanged = Signal(bool)
    progress = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.worker = None
        self._stop = Event()
        self._base = None
        self._success = self._failure = None
        self._generation = 0
        self._disable = ()

    def cancel(self):
        self._stop.set()

    def invalidate(self):
        self._generation += 1
        self.cancel()

    def start(self, fn, success, failure, *, disable=()):
        if self.worker is not None:
            raise RuntimeError("A Studio task is already running.")
        self._base = self.parent().base
        self._request_generation = self._generation
        self._success, self._failure = success, failure
        self._stop = Event()
        self._disable = [(w, w.isEnabled()) for w in disable]
        for w, _ in self._disable:
            w.setEnabled(False)
        self.worker = Worker(fn, self._stop.is_set)
        self.worker.done.connect(self._done)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.busyChanged.emit(True)
        self.worker.start()

    def can_deliver(self):
        return self._generation == self._request_generation and self._base == self.parent().base

    @Slot(object)
    def _done(self, result):
        if not self.can_deliver():
            return
        try:
            self._success(result)
        except Exception as exc:
            self._failed(str(exc))

    @Slot(str)
    def _failed(self, reason):
        if self.can_deliver():
            self._failure("Stopped. Check the request receipt." if self._stop.is_set()
                          else redact_credentials(str(reason))[:360])

    @Slot()
    def _finished(self):
        worker, self.worker = self.worker, None
        for widget, enabled in self._disable:
            widget.setEnabled(enabled)
        self._disable = ()
        self._success = self._failure = None
        self.busyChanged.emit(False)
        worker.deleteLater()

    def request(self, preview, omitted, success, status, *, disable=()):
        if self.worker is not None:
            raise RuntimeError("Wait for the current Studio task to finish.")
        if not approve_once(self.parent(), preview, omitted):
            status.setText("Cancelled. Nothing sent.")
            return
        if preview.base != self.parent().base:
            raise ValueError("The workspace changed. Prepare a new preview.")
        fingerprint = preview.fingerprint

        def send(stop):
            return studio_requests.dispatch(preview, approved_fingerprint=fingerprint, should_stop=stop)

        status.setText("Waiting for a response…")
        self.start(send, success, lambda msg: status.setText("Assistance stopped · " + msg), disable=disable)
