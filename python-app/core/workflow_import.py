"""Local CSV/JSON preview. Only reviewed columns enter the workflow snapshot."""
from __future__ import annotations

import csv
from io import StringIO
import json
import math
from pathlib import Path

from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .content_safety import check_content

MAX_BYTES = 4 * 1024 * 1024


def read_table(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Choose a CSV or JSON file up to 4 MiB.")
    text = raw.decode("utf-8-sig")
    if Path(path).suffix.lower() == ".json":
        rows = json.loads(text)
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            raise ValueError("Use a JSON array of objects.")
        headers = list(rows[0])
    else:
        reader = csv.DictReader(StringIO(text, newline=""), strict=True)
        headers = reader.fieldnames or []
        rows = list(reader)
    if not rows or not 1 <= len(headers) <= 100 or len(headers) != len(set(headers)) or not all(
            name and name == name.strip() for name in headers):
        raise ValueError("Use distinct, non-empty column names and at least one row (up to 100 columns).")
    keys = set(headers)
    for row in rows:
        if not isinstance(row, dict) or row.keys() != keys or any(
                isinstance(v, (dict, list)) for v in row.values()):
            raise ValueError("Each row must have the same fields and contain only simple values.")
    return headers, rows


def _valid(value, numeric):
    if value is None or isinstance(value, bool) or str(value).strip().lower() in ("", "na", "nan", "null"):
        return False
    if not numeric:
        return True
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


class ImportDialog(QDialog):
    def __init__(self, headers, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Review results")
        self.resize(740, 520)
        self.rows = rows
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Preview · {min(10, len(rows))} of {len(rows):,} rows"))
        preview = QTableWidget(min(10, len(rows)), len(headers))
        preview.setEditTriggers(QAbstractItemView.NoEditTriggers)
        preview.setHorizontalHeaderLabels(headers)
        for i, row in enumerate(rows[:10]):
            for j, name in enumerate(headers):
                value = row[name]
                preview.setItem(i, j, QTableWidgetItem(str(value)[:200] if value is not None else ""))
        preview.resizeColumnsToContents()
        layout.addWidget(preview)
        form = QFormLayout()
        layout.addLayout(form)
        self.metric, self.group, self.x = QComboBox(), QComboBox(), QComboBox()
        for label, field in (("Metric", self.metric), ("Group (optional)", self.group),
                             ("X variable (optional)", self.x)):
            if field is not self.metric:
                field.addItem("None", "")
            for name in headers:
                field.addItem(name, name)
            form.addRow(label, field)
        numeric = [name for name in headers if all(_valid(row[name], True) for row in rows)]
        if numeric:
            self.metric.setCurrentText(numeric[0])
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.confirm = buttons.button(QDialogButtonBox.Ok)
        self.confirm.setText("Import selected columns")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for field in (self.metric, self.group, self.x):
            field.currentIndexChanged.connect(self.validate)
        self.validate()

    def validate(self):
        self.columns = [v for v in (self.metric.currentData(), self.group.currentData(), self.x.currentData()) if v]
        if len(set(self.columns)) != len(self.columns):
            error = "Choose a different column for each role."
        else:
            invalid = sum(any(not _valid(row[k], k != self.group.currentData()) for k in self.columns)
                          for row in self.rows)
            error = f"{invalid:,} rows contain missing or invalid values. Fix them before importing." if invalid else ""
        self.info.setText(error or "Selected columns will be saved locally. Statistics run offline.")
        self.confirm.setEnabled(not error)

    def selection(self):
        rows = [{name: row[name] for name in self.columns} for row in self.rows]
        check_content(rows)
        return dict(rows=rows, metric_col=self.metric.currentData(),
                    group_col=self.group.currentData(), x_col=self.x.currentData())
