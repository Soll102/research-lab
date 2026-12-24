"""PRIV-02: retention choice, inventory/cleanup and local support bundle dialog."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
    QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt

from . import privacy_retention as PR

SETTING_RETENTION_MODE = "labs_retention_mode_v1"


class RetentionDialog(QDialog):
    """Inspect stored run data, choose new-run retention, and export a local bundle."""

    def __init__(self, parent: QWidget | None = None, *, run_dir: str | Path | None = None,
                 workspace_base: str | Path | None = None, app_version: str = "1.0.0"):
        super().__init__(parent)
        self.setWindowTitle("Data retention & diagnostics")
        self.resize(920, 620)
        self.workspace_base = Path(workspace_base).resolve() if workspace_base else None
        self.app_version = app_version
        self.items: list[PR.RetentionItem] = []
        self.cleanup_candidates: list[PR.RetentionItem] = []
        self.cleanup_result: dict = {"deleted": [], "skipped": [], "rechecked": False}
        self.bundle: dict = PR.build_support_bundle(
            app_version=app_version, retention_mode=self.selected_mode())

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Unchecking an input only removes it from this run; it never deletes the source file. "
            "Retention choices apply to new runs only — existing runs are never changed or deleted automatically.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        mode_box = QGroupBox("Retention for new runs")
        mode_layout = QVBoxLayout(mode_box)
        self.mode_buttons = {}
        for mode in PR.RETENTION_MODES:
            days = PR.RETENTION_TTL_DAYS[mode]
            label = ("Minimal (recommended) — omit raw prompt logs; keep " if mode == "minimal"
                     else "Full log — keep raw prompt logs; keep ")
            radio = QRadioButton(f"{label}run data for {days} days")
            radio.setObjectName("retentionMode" + mode.replace("_", ""))
            self.mode_buttons[mode] = radio
            mode_layout.addWidget(radio)
        self.mode_buttons[self.selected_mode()].setChecked(True)
        self.mode_explanation = QLabel()
        self.mode_explanation.setWordWrap(True)
        mode_layout.addWidget(self.mode_explanation)
        for radio in self.mode_buttons.values():
            radio.toggled.connect(self._on_mode_changed)
        layout.addWidget(mode_box)
        self._on_mode_changed()

        inspect = QHBoxLayout()
        inspect.addWidget(QLabel("Run to inspect:"))
        self.run_selector = QComboBox()
        self.run_selector.setObjectName("retentionRunSelector")
        self._populate_runs(run_dir)
        self.run_selector.currentIndexChanged.connect(self.refresh_inventory)
        inspect.addWidget(self.run_selector, 1)
        self.refresh = QPushButton("Refresh")
        self.refresh.clicked.connect(self.refresh_inventory)
        inspect.addWidget(self.refresh)
        layout.addLayout(inspect)

        self.inventory = QTableWidget(0, 4)
        self.inventory.setObjectName("retentionInventory")
        self.inventory.setHorizontalHeaderLabels(
            ["Stored location", "Size", "References", "Keep reason / cleanup"])
        self.inventory.horizontalHeader().setStretchLastSection(True)
        self.inventory.setEditTriggers(QTableWidget.NoEditTriggers)
        self.inventory.setSelectionBehavior(QTableWidget.SelectRows)
        self.inventory.setMinimumHeight(180)
        layout.addWidget(self.inventory, 1)

        cleanup = QGroupBox("Cleanup unreferenced temporary artifacts")
        cleanup_layout = QVBoxLayout(cleanup)
        hint = QLabel("Only temporary prompt logs with no references are offered. "
                      "Digests are rechecked on confirmation; anything uncertain is kept.")
        hint.setWordWrap(True)
        cleanup_layout.addWidget(hint)
        actions = QHBoxLayout()
        self.preview_cleanup = QPushButton("Preview cleanup")
        self.preview_cleanup.setObjectName("retentionPreviewCleanup")
        self.preview_cleanup.clicked.connect(self._preview_cleanup)
        self.cancel_cleanup = QPushButton("Cancel cleanup")
        self.cancel_cleanup.clicked.connect(self._cancel_cleanup)
        self.confirm_cleanup = QCheckBox("I confirm deleting only the rechecked candidates")
        self.confirm_cleanup.setObjectName("retentionConfirmCleanup")
        self.run_cleanup = QPushButton("Confirm cleanup")
        self.run_cleanup.setObjectName("retentionRunCleanup")
        self.run_cleanup.setEnabled(False)
        self.confirm_cleanup.toggled.connect(
            lambda checked: self.run_cleanup.setEnabled(bool(checked) and bool(self.cleanup_candidates)))
        self.run_cleanup.clicked.connect(self._execute_cleanup)
        actions.addWidget(self.preview_cleanup)
        actions.addWidget(self.cancel_cleanup)
        actions.addWidget(self.confirm_cleanup, 1)
        actions.addWidget(self.run_cleanup)
        cleanup_layout.addLayout(actions)
        self.cleanup_status = QLabel("No cleanup candidates selected.")
        self.cleanup_status.setWordWrap(True)
        cleanup_layout.addWidget(self.cleanup_status)
        layout.addWidget(cleanup)

        bundle_box = QGroupBox("Local support bundle (allowlisted fields only)")
        bundle_layout = QVBoxLayout(bundle_box)
        bundle_layout.addWidget(QLabel(
            "Contains version, error codes, counts and surrogate IDs only. "
            "No question text, content, real path, endpoint or credential. Never sent automatically."))
        self.bundle_view = QPlainTextEdit()
        self.bundle_view.setReadOnly(True)
        self.bundle_view.setPlainText(PR.describe_support_bundle(self.bundle))
        self.bundle_view.setMaximumHeight(110)
        bundle_layout.addWidget(self.bundle_view)
        bundle_actions = QHBoxLayout()
        self.refresh_bundle_button = QPushButton("Preview bundle")
        self.refresh_bundle_button.clicked.connect(self.refresh_bundle)
        self.export_bundle = QPushButton("Export locally…")
        self.export_bundle.setObjectName("retentionExportBundle")
        self.export_bundle.clicked.connect(self._export_bundle)
        bundle_actions.addWidget(self.refresh_bundle_button)
        bundle_actions.addWidget(self.export_bundle)
        bundle_actions.addStretch(1)
        bundle_layout.addLayout(bundle_actions)
        layout.addWidget(bundle_box)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.refresh_inventory()

    def selected_mode(self) -> str:
        from . import storage
        mode = storage.get_setting(SETTING_RETENTION_MODE, PR.DEFAULT_RETENTION_MODE)
        return mode if mode in PR.RETENTION_MODES else PR.DEFAULT_RETENTION_MODE

    def _on_mode_changed(self, *_):
        from . import storage
        chosen = next((mode for mode, radio in self.mode_buttons.items() if radio.isChecked()),
                      PR.DEFAULT_RETENTION_MODE)
        storage.set_setting(SETTING_RETENTION_MODE, chosen)
        self.mode_explanation.setText(PR.RetentionPolicy(mode=chosen).kept_summary)
        self.refresh_bundle()

    def _populate_runs(self, run_dir):
        self.run_selector.addItem("No run selected", "")
        options = []
        if run_dir:
            options.append(("Current run: " + Path(run_dir).name, str(Path(run_dir).resolve())))
        if self.workspace_base is None:
            from . import workspace as WS
            self.workspace_base = WS.active_base()
        runs = self.workspace_base / "runs"
        if runs.is_dir():
            for path in sorted((p for p in runs.iterdir() if p.is_dir() and p.name.startswith("run-")),
                               key=lambda p: p.name, reverse=True)[:50]:
                if str(path) not in [value for _, value in options]:
                    options.append((path.name, str(path)))
        for label, value in options:
            self.run_selector.addItem(label, value)
        if run_dir:
            self.run_selector.setCurrentIndex(1)

    def current_run_dir(self) -> str:
        index = self.run_selector.currentIndex()
        return str(self.run_selector.itemData(index) or "") if index >= 0 else ""

    def refresh_inventory(self, *_):
        run_dir = self.current_run_dir()
        self.items = PR.inventory_run(run_dir, workspace_base=self.workspace_base) if run_dir else []
        self.inventory.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            values = (item.rel, f"{item.bytes:,} B",
                      ", ".join(item.references) or "none",
                      ("[CLEANUP CANDIDATE] " if item.eligible else "") + item.keep_reason)
            for column, value in enumerate(values):
                self.inventory.setItem(row, column, QTableWidgetItem(value))
        self._cancel_cleanup()
        self.refresh_bundle()

    def _preview_cleanup(self):
        self.cleanup_candidates = PR.preview_cleanup(self.items)
        if self.cleanup_candidates:
            self.cleanup_status.setText(
                f"{len(self.cleanup_candidates)} unreferenced temporary artifact(s) ready to recheck.")
            self.confirm_cleanup.setChecked(False)
            self.confirm_cleanup.setEnabled(True)
            self.run_cleanup.setEnabled(False)
        else:
            self.cleanup_status.setText(
                "No unreferenced temporary artifacts. Cleanup is disabled; inventory remains available.")
            self.confirm_cleanup.setEnabled(False)
            self.confirm_cleanup.setChecked(False)
        self.run_cleanup.setEnabled(False)

    def _cancel_cleanup(self):
        self.cleanup_candidates = []
        self.confirm_cleanup.setChecked(False)
        self.confirm_cleanup.setEnabled(False)
        self.run_cleanup.setEnabled(False)
        self.cleanup_status.setText("No cleanup candidates selected.")

    def _execute_cleanup(self):
        run_dir = self.current_run_dir()
        if not run_dir or not self.confirm_cleanup.isChecked():
            return
        digests = {item.recheck_digest for item in self.cleanup_candidates}
        self.cleanup_result = PR.execute_cleanup(
            self.cleanup_candidates, digests, run_dir=run_dir,
            workspace_base=self.workspace_base)
        deleted = len(self.cleanup_result["deleted"])
        skipped = len(self.cleanup_result["skipped"])
        self.cleanup_status.setText(f"Rechecked: deleted {deleted}, kept {skipped}.")
        self._cancel_cleanup()
        self.refresh_inventory()

    def refresh_bundle(self):
        if not hasattr(self, "run_selector"):
            return self.bundle
        run_dir = self.current_run_dir()
        counts = PR.counts_from_items(self.items)
        codes = PR.error_codes_from_run(run_dir) if run_dir else ()
        surrogates = (PR.surrogate_id(run_dir),) if run_dir else ()
        self.bundle = PR.build_support_bundle(
            app_version=self.app_version, retention_mode=self.selected_mode(),
            error_codes=codes, counts=counts, surrogate_ids=surrogates)
        self.bundle_view.setPlainText(PR.describe_support_bundle(self.bundle))
        return self.bundle

    def _export_bundle(self):
        bundle = self.refresh_bundle()
        target, _ = QFileDialog.getSaveFileName(
            self, "Export local support bundle", "support-bundle.json", "JSON (*.json)")
        if not target:
            return
        try:
            PR.export_support_bundle(bundle, target)
        except PR.RetentionError as exc:
            QMessageBox.warning(self, "Support bundle", str(exc))


def open_retention(parent: QWidget | None = None, *, run_dir: str | Path | None = None,
                   workspace_base: str | Path | None = None, app_version: str = "1.0.0") -> int:
    dialog = RetentionDialog(parent, run_dir=run_dir, workspace_base=workspace_base,
                             app_version=app_version)
    return dialog.exec()
