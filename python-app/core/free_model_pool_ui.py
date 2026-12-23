"""Separate public OpenRouter metadata from the user's free-model pool."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)


_VERIFICATION_ACTIONS = {
    "missing_key": "No OpenRouter API key is saved. Enter your key in Settings and select Save before testing.",
    "credential_store": "Research Lab could not read the OpenRouter key from the Windows credential store. Check access and re-save the key in Settings.",
    "authentication": "OpenRouter rejected authentication (401). Enter a valid OpenRouter API key in Settings and select Save before testing again.",
    "credit": "OpenRouter blocked the test because of an account credit restriction. Check your OpenRouter account.",
    "access": "OpenRouter did not allow this route for the saved account. Check your OpenRouter access settings or choose another free model.",
    "quota": "Research Lab blocked this test at its request limit. Check Labs usage and wait before testing again.",
    "timeout": "The compatibility test timed out. Wait a moment, then test again.",
    "network": "Could not connect to OpenRouter. Check your internet connection before testing again.",
    "rate_limited": "OpenRouter rate-limited the test request. Wait before testing again.",
    "shared_pool_busy": "The free provider route is busy. Try this model later or choose another free model.",
    "stale_catalog": "The model's catalog entry is missing, outdated or no longer eligible. Scan the free catalog, then choose an eligible entry.",
    "invalid_model": "This is not an eligible free model ID. Select an eligible entry in My pool.",
    "pool_changed": "This model is no longer enabled in My pool. Add or enable it before testing.",
    "context_changed": "The provider, key or pool selection changed. Confirm the current Settings before starting a new test.",
    "busy": "A catalog operation is already running. Wait for it to finish before testing.",
    "cancelled": "The compatibility test was stopped.",
    "service": "OpenRouter or an upstream provider could not complete the test. Try this model later or choose another free model.",
    "incompatible": "This model did not support the compatibility test. Choose another free model.",
    "reasoning_required": "This model requires reasoning. A new confirmed test in this app session can try the required format.",
    "empty_response": "The model returned no complete test reply. Try this model later or choose another free model.",
    "internal": "Research Lab could not complete the compatibility test. If it repeats, note the model ID and time for troubleshooting.",
}


def verification_failure_message(category: object) -> str:
    """Map only internal categories to fixed copy; never echo diagnostics."""
    if isinstance(category, str) and category in _VERIFICATION_ACTIONS:
        return _VERIFICATION_ACTIONS[category]
    return _VERIFICATION_ACTIONS["internal"]


def describe_verification(row: dict) -> str:
    return {
        "verified": "Compatible",
        "pending": "Not tested",
        "temporarily_unavailable": "Temporarily unavailable",
        "incompatible": "Incompatible",
        "not_listed": "No longer listed",
    }.get(row.get("verification"), "Unknown")


class FreeModelPoolPanel(QWidget):
    scanRequested = Signal()
    addRequested = Signal(str)
    enableRequested = Signal(str, bool)
    removeRequested = Signal(str)
    verifyRequested = Signal(str)
    useRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = ({}, {})
        self._busy = False
        self._scan_allowed = True
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        self.scan = QPushButton("Scan free catalog")
        self.scan.setObjectName("settingsAction")
        self.scan.setMinimumHeight(38)
        self.scan.setToolTip("Fetch the public OpenRouter model list without a key or inference requests.")
        self.scan.clicked.connect(self.scanRequested)
        outer.addWidget(self.scan, 0, Qt.AlignLeft)
        self.scan_status = self._note("Scan to refresh the list. Scanning does not add models to your pool.")
        outer.addWidget(self.scan_status)
        self.search = QLineEdit()
        self.search.setMinimumHeight(36)
        self.search.setPlaceholderText("Filter by model name or ID")
        self.search.setAccessibleName("Filter free model lists")
        outer.addWidget(self.search)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        outer.addWidget(self.tabs)
        self.catalog, add_actions, self.catalog_empty = self._page(
            "Catalog", "Models advertised as free by OpenRouter. A separate test checks compatibility.")
        self.pool, pool_actions, self.pool_empty = self._page(
            "My pool", "Only enabled, compatible entries can run. Disabling keeps the entry in your pool.")
        self.add = self._button("Add selected", add_actions)
        self.toggle = self._button("Disable", pool_actions)
        self.remove = self._button("Remove from pool", pool_actions)
        pool_actions.addStretch(1)
        usage_actions = QHBoxLayout()
        self.tabs.widget(1).layout().addLayout(usage_actions)
        self.verify = self._button("Test compatibility…", usage_actions)
        self.use = self._button("Use for chat", usage_actions)
        usage_actions.addStretch(1)
        add_actions.addStretch(1)
        self.verify.setToolTip("With your confirmation, send one OpenRouter test request using your key.")
        self.add.clicked.connect(lambda: self._ask(self.catalog, self.addRequested))
        self.toggle.clicked.connect(self._toggle)
        self.remove.clicked.connect(lambda: self._ask(self.pool, self.removeRequested))
        self.verify.clicked.connect(lambda: self._ask(self.pool, self.verifyRequested))
        self.use.clicked.connect(lambda: self._ask(self.pool, self.useRequested))
        self.action_status = self._note("")
        self.action_status.hide()
        outer.addWidget(self.action_status)
        self.catalog.itemSelectionChanged.connect(self._sync_actions)
        self.pool.itemSelectionChanged.connect(self._sync_actions)
        self.search.textChanged.connect(self._render)
        self.tabs.currentChanged.connect(self._sync_actions)
        self._render()

    @staticmethod
    def _note(text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setObjectName("settingsDescription")
        return label

    @staticmethod
    def _button(text, layout):
        button = QPushButton(text)
        button.setMinimumHeight(34)
        layout.addWidget(button)
        return button

    def _page(self, title, note):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(7)
        layout.addWidget(self._note(note))
        table = QTableWidget(0, 3)
        table.setProperty("settingsModelRows", True)
        table.setHorizontalHeaderLabels(["Model ID", "Compatibility", "In pool" if title == "Catalog" else "State"])
        table.setAccessibleName(title + " models")
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setTextElideMode(Qt.ElideMiddle)
        table.setAlternatingRowColors(True)
        table.setMinimumHeight(182)
        table.setMaximumHeight(218)
        table.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(30)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        layout.addWidget(table)
        empty = self._note("")
        layout.addWidget(empty)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.tabs.addTab(page, title)
        return table, actions, empty

    @staticmethod
    def _id(table):
        items = table.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

    def _ask(self, table, signal):
        mid = self._id(table)
        if mid and not self._busy:
            signal.emit(mid)

    def _toggle(self):
        mid = self._id(self.pool)
        row = self._rows[1].get(mid, {})
        if row and not self._busy:
            self.enableRequested.emit(mid, not bool(row.get("enabled")))

    def update_rows(self, catalog, pool):
        self._rows = tuple({row["id"]: row for row in rows} for rows in (catalog, pool))
        self.tabs.setTabText(0, f"Catalog ({len(self._rows[0])})")
        self.tabs.setTabText(1, f"My pool ({len(self._rows[1])})")
        self._render()

    def show_catalog(self):
        self.tabs.setCurrentIndex(0)

    def select_pool(self, mid):
        self.tabs.setCurrentIndex(1)
        for index in range(self.pool.rowCount()):
            if self.pool.item(index, 0).data(Qt.UserRole) == mid:
                self.pool.selectRow(index)
                break

    def set_busy(self, busy):
        self._busy = busy
        self._sync_actions()

    def set_scan_allowed(self, allowed):
        self._scan_allowed = allowed
        self._sync_actions()

    def show_action(self, message):
        self.action_status.setText(message)
        self.action_status.setVisible(bool(message))

    def _render(self):
        find = self.search.text().strip().casefold()
        for table, rows, empty, blank in (
            (self.catalog, self._rows[0], self.catalog_empty, "No catalog yet. Scan the public model list first."),
            (self.pool, self._rows[1], self.pool_empty, "Your pool is empty. Add a model from Catalog."),
        ):
            current = self._id(table)
            visible = [row for row in rows.values()
                       if not find or find in f'{row.get("label", "")} {row["id"]}'.casefold()]
            table.blockSignals(True)
            try:
                table.clearSelection()
                table.setRowCount(len(visible))
                for index, row in enumerate(visible):
                    mid = row["id"]
                    membership = ("Enabled" if row.get("enabled") else "Disabled") if row.get("selected") else "Not added"
                    status = describe_verification(row)
                    cells = (mid, status, membership)
                    for column, value in enumerate(cells):
                        item = QTableWidgetItem(value)
                        item.setData(Qt.UserRole, mid)
                        item.setToolTip(f'{row.get("label") or mid}\n{mid}' if column == 0 else value)
                        table.setItem(index, column, item)
                    if mid == current:
                        table.selectRow(index)
            finally:
                table.blockSignals(False)
            empty.setText("No models match this filter." if rows else blank)
            empty.setVisible(not visible)
        self._sync_actions()

    def _sync_actions(self, *_):
        if not hasattr(self, "add"):
            return
        active = not self._busy
        row = self._rows[0].get(self._id(self.catalog), {})
        pool = self._rows[1].get(self._id(self.pool), {})
        enabled = bool(pool.get("enabled"))
        eligible = bool(pool.get("eligible"))
        self.scan.setEnabled(active and self._scan_allowed)
        self.add.setEnabled(active and bool(row.get("eligible")) and not row.get("selected"))
        self.toggle.setText("Disable" if not pool or enabled else "Enable")
        self.toggle.setEnabled(active and bool(pool) and (enabled or eligible))
        self.remove.setEnabled(active and bool(pool))
        self.verify.setEnabled(active and self._scan_allowed and enabled and eligible)
        self.use.setEnabled(active and self._scan_allowed and bool(pool.get("usable")))
