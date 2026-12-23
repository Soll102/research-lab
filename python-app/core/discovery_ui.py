"""Native source lists and readers for news, repositories and papers."""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)


from .content_safety import web_link


def text_label(text: str, name: str, *, wrap: bool = True) -> QLabel:
    """Source text is data, including titles containing angle brackets."""
    label = QLabel(str(text or ""))
    label.setObjectName(name)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return label


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class SourceRail(QFrame):
    """A visible source index sharing state with the compact source picker."""

    def __init__(self, title: str, combo: QComboBox, labels: list[str]):
        super().__init__()
        self.setObjectName("sourceRail")
        self.setFixedWidth(200)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 24, 12, 20)
        layout.setSpacing(8)
        layout.addWidget(text_label(title, "sourceHeading"))
        layout.addSpacing(12)
        self.buttons = []
        self.group = QButtonGroup(self)
        for index, label in enumerate(labels):
            button = QPushButton(label)
            button.setObjectName("sourceLink")
            button.setCheckable(True)
            self.group.addButton(button, index)
            button.setMinimumHeight(36)
            button.clicked.connect(lambda _=False, i=index: combo.setCurrentIndex(i))
            self.buttons.append(button)
            layout.addWidget(button)
        self.footer = QVBoxLayout()
        layout.addSpacing(16)
        layout.addLayout(self.footer)
        layout.addStretch(1)
        combo.currentIndexChanged.connect(self._sync)
        self._sync(combo.currentIndex())

    def _sync(self, index: int) -> None:
        for i, button in enumerate(self.buttons):
            button.setChecked(i == index)


class DiscoveryWorkspace(QWidget):
    """Source rail, resizable index and reader; stack panes on small windows."""

    def __init__(self, rail: SourceRail, picker: QComboBox,
                 index: QWidget, inspector: QWidget, compact_controls=()):
        super().__init__()
        self.setObjectName("discoveryWorkspace")
        self.rail, self.picker = rail, picker
        self.compact_controls = compact_controls
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setObjectName("discoverySplit")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        index.setMinimumWidth(240)
        inspector.setMinimumWidth(260)
        self.splitter.addWidget(index)
        self.splitter.addWidget(inspector)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([400, 540])
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(rail)
        layout.addWidget(self.splitter, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 1050
        self.rail.setVisible(not compact)
        self.picker.setVisible(compact)
        for control in self.compact_controls:
            control.setVisible(compact)
        orientation = Qt.Vertical if self.width() < 760 else Qt.Horizontal
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
            self.splitter.setSizes([360, 440])


class DiscoveryRow(QFrame):
    """Reading focus and the checkbox for AI context are independent states."""

    activated = Signal()

    def __init__(self, title: str, source: str, metadata: str, selected: bool):
        super().__init__()
        self.setObjectName("discoveryRow")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(f"Inspect {title}")
        self.setMinimumHeight(108)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 16, 16, 16)
        layout.setSpacing(10)
        self.checkbox = QCheckBox()
        self.checkbox.setChecked(selected)
        self.checkbox.setAccessibleName(f"Use {title} in AI")
        self.checkbox.setToolTip("Select as context for AI")
        layout.addWidget(self.checkbox, 0, Qt.AlignTop)
        body = QVBoxLayout()
        body.setSpacing(6)
        for content, name in ((title, "discoveryRowTitle"), (source, "discoveryRowSource"),
                              (metadata, "discoveryRowMeta")):
            label = text_label(content, name)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            body.addWidget(label)
        layout.addLayout(body, 1)

    def set_active(self, active: bool) -> None:
        if self.property("active") == active:
            return
        self.setProperty("active", active)
        repolish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.activated.emit()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.activated.emit()
            event.accept()
        elif event.key() == Qt.Key_Space:
            self.checkbox.toggle()
            event.accept()
        else:
            super().keyPressEvent(event)


class ItemInspector(QScrollArea):
    bookmarkRequested = Signal()
    selectionRequested = Signal(bool)

    def __init__(self, kind: str):
        super().__init__()
        self.kind = kind
        self.item: dict | None = None
        self.setObjectName("itemInspector")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("inspectorBody")
        self.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(28, 28, 28, 24)
        layout.setSpacing(16)
        self.source = text_label("", "detailSource")
        self.title = text_label("", "detailTitle")
        self.metadata = text_label("", "detailMeta")
        for label in (self.source, self.title, self.metadata):
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(label)
        self.rule = QFrame()
        self.rule.setObjectName("discoveryRule")
        self.rule.setFixedHeight(1)
        layout.addWidget(self.rule)
        self.fields = QWidget()
        fields_layout = QGridLayout(self.fields)
        fields_layout.setContentsMargins(0, 0, 0, 0)
        fields_layout.setHorizontalSpacing(16)
        fields_layout.setVerticalSpacing(12)
        self.field_values = {}
        for row, name in enumerate(("Source", "Venue", "Year", "DOI")):
            key = text_label(name, "detailMeta")
            key.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            value = text_label("—", "detailValue")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            fields_layout.addWidget(key, row, 0, Qt.AlignTop)
            fields_layout.addWidget(value, row, 1)
            self.field_values[name] = value
        fields_layout.setColumnStretch(1, 1)
        layout.addWidget(self.fields)
        self.description = text_label("", "detailDescription")
        self.description.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.description)
        actions = QWidget()
        self.actions = QGridLayout(actions)
        self.actions.setContentsMargins(0, 8, 0, 0)
        self.actions.setSpacing(8)
        self.open_button = QPushButton("Open source")
        self.open_button.setObjectName("primary")
        self.open_button.clicked.connect(self._open)
        self.save_button = QPushButton()
        self.save_button.clicked.connect(self.bookmarkRequested)
        for button in (self.open_button, self.save_button):
            button.setMinimumHeight(36)
        self.actions.addWidget(self.open_button, 0, 0)
        self.actions.addWidget(self.save_button, 0, 1)
        layout.addWidget(actions)
        self.use_in_ai = QCheckBox("Use in AI")
        self.use_in_ai.toggled.connect(self.selectionRequested)
        layout.addWidget(self.use_in_ai)
        self.hint = text_label("", "detailMeta")
        layout.addWidget(self.hint)
        layout.addStretch(1)
        self.show_item(None)

    def show_item(self, item: dict | None, *, bookmarked: bool = False,
                  selected: bool = False, metadata: str = "") -> None:
        previous = self.item.get("id") if self.item else None
        self.item = item
        paper = self.kind == "paper"
        noun = "paper" if paper else "story"
        self.source.setText(str((item or {}).get("source") or ("Selected paper" if paper else "News reader")))
        self.title.setText(str(item.get("title") or "Untitled") if item else f"Select a {noun}")
        self.metadata.setText(metadata)
        self.metadata.setVisible(bool(metadata))
        self.fields.setVisible(paper and bool(item))
        if item:
            for name, value in (("Source", item.get("source")), ("Venue", item.get("venue")),
                                ("Year", str(item.get("published") or "")[:4]),
                                ("DOI", item.get("doi"))):
                self.field_values[name].setText(str(value or "—"))
        self.description.setText(
            str(item.get("abstract") or item.get("summary") or "No abstract supplied by this source.")
            if item and paper else str(item.get("desc") or "No description supplied by this publisher.")
            if item else f"Choose a {noun} from the list to read its details here.")
        pdf = web_link((item or {}).get("pdf_url")) if paper else ""
        url = pdf or web_link((item or {}).get("url"))
        self.open_button.setText("Open PDF" if pdf
                                 else "Open paper" if paper else "Open source")
        self.open_button.setEnabled(bool(url))
        self.open_button.setToolTip(url or "No usable web address for this item.")
        self.save_button.setText(f"Saved {noun}" if bookmarked else f"Save {noun}")
        self.save_button.setProperty("saved", bookmarked)
        repolish(self.save_button)
        self.save_button.setEnabled(bool(item))
        self.use_in_ai.blockSignals(True)
        self.use_in_ai.setChecked(selected)
        self.use_in_ai.blockSignals(False)
        self.use_in_ai.setEnabled(bool(item))
        self.hint.setText("Selected items are available as context on the AI page." if paper
                          else "Source links open the original publisher.")
        if previous != ((item or {}).get("id")):
            self.verticalScrollBar().setValue(0)

    def _open(self) -> None:
        item = self.item or {}
        pdf = web_link(item.get("pdf_url")) if self.kind == "paper" else ""
        url = pdf or web_link(item.get("url"))
        if url:
            QDesktopServices.openUrl(QUrl(str(url)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep action labels intact when the user drags the pane narrower.
        self.actions.addWidget(self.save_button, 1 if self.width() < 350 else 0,
                               0 if self.width() < 350 else 1)


def display_count(value) -> str:
    """Unknown counts stay unknown; an explicit zero remains a real zero."""
    try:
        if value is None or isinstance(value, bool):
            return "—"
        number = int(str(value).replace(",", "").strip())
        return f"{number:,}" if number >= 0 else "—"
    except (ValueError, TypeError):
        return "—"


class RepositoryTable(QTableWidget):
    def __init__(self):
        super().__init__(0, 5)
        self.setObjectName("repositoryTable")
        self.setHorizontalHeaderLabels(["", "Repository", "Description", "Language", "Stars this period"])
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideRight)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(76)
        self.horizontalHeader().setMinimumSectionSize(40)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.horizontalHeaderItem(4).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.setColumnWidth(0, 48)
        for column in (1, 2):
            self.horizontalHeader().setSectionResizeMode(column, QHeaderView.Stretch)
        for column in (3, 4):
            self.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)

    def set_repositories(self, records: list[dict], selected: set, toggle) -> dict:
        self.blockSignals(True)
        self.clearContents()
        self.setRowCount(len(records))
        checkboxes = {}
        for row, record in enumerate(records):
            rid = record["id"]
            holder = QWidget()
            holder.setObjectName("repoCheckboxCell")
            layout = QHBoxLayout(holder)
            layout.setContentsMargins(0, 0, 0, 0)
            checkbox = QCheckBox()
            checkbox.setFixedSize(24, 24)
            checkbox.setChecked(rid in selected)
            checkbox.setAccessibleName(f"Use {record.get('full_name', 'repository')} in AI")
            checkbox.toggled.connect(lambda _=False, i=rid: toggle(i))
            checkboxes[rid] = checkbox
            layout.addWidget(checkbox, 0, Qt.AlignCenter)
            self.setItem(row, 0, QTableWidgetItem(""))
            self.setCellWidget(row, 0, holder)
            # Older cached scraper results used 0 + an empty period when the
            # source did not report star growth. Keep that absence visible.
            period_stars = record.get("stars_period") if record.get("period") != "" else None
            for column, value in enumerate((record.get("full_name") or "Untitled repository",
                                             record.get("desc") or "—", record.get("lang") or "—",
                                             display_count(period_stars)), 1):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.UserRole, rid)
                cell.setToolTip(str(value))
                if column == 4:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    cell.setToolTip("Stars gained during this period. — means unavailable.\n"
                                    f"Total stars: {display_count(record.get('stars'))}")
                self.setItem(row, column, cell)
        self.blockSignals(False)
        return checkboxes

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setColumnHidden(2, self.width() < 900)
