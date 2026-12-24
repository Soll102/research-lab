"""PRIV-01: explicit, secret-free pre-send payload preview dialog."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout, QWidget,
)

from .send_preview import describe_preview


def confirm_send_preview(parent: QWidget | None, summary: dict, *,
                         title: str = "Confirm data to send") -> bool:
    """Show the exact recipient and data selection; require an explicit checkbox."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Review what will be sent. Payload content and secrets are not shown."))
    view = QPlainTextEdit()
    view.setReadOnly(True)
    view.setPlainText(describe_preview(summary))
    layout.addWidget(view)
    confirm = QCheckBox("I confirm the recipient, selected data and request cap")
    layout.addWidget(confirm)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    ok = buttons.button(QDialogButtonBox.Ok)
    ok.setEnabled(False)
    confirm.toggled.connect(ok.setEnabled)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog.exec() == QDialog.Accepted and confirm.isChecked()
