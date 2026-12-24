"""Artificial Analysis leaderboard with native, searchable model rows.

Hallmark: modern-minimal / native workbench / existing Slate system.
Pre-emit critique: Philosophy 4, Hierarchy 5, Execution 4, Specificity 5,
Restraint 5, Variety 4. The existing app sidebar remains the navigation.
"""
from __future__ import annotations

import math
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPoint, QPointF, QRect, QSize, QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QColor, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLayout, QLineEdit, QPushButton, QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem, QTableView, QVBoxLayout, QWidget,
)
from . import bench_data as BD
from .ui_design import SLATE, benchmark_stylesheet
from .ui_icons import decorate_buttons
from .loading_skeleton import LoadingSurface

SORT_ROLE = Qt.UserRole + 1


def _number(value):
    return float(value) if type(value) in (int, float) and math.isfinite(value) else None


class BenchmarkModel(QAbstractTableModel):
    HEADERS = ("Model", "Provider", "Intelligence", "Output tok/s")
    FIELDS = ("name", "creator", "score", "tok_s")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.max_score = 1.0

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = [dict(row, score=_number(row.get("score")), tok_s=_number(row.get("tok_s")))
                     for row in rows if isinstance(row, dict)]
        self.max_score = max([1.0] + [row["score"] for row in self.rows if row["score"] is not None])
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row, column = self.rows[index.row()], index.column()
        value = row.get(self.FIELDS[column])
        if role == SORT_ROLE:
            return value if column >= 2 else str(value or "").casefold()
        if role == Qt.DisplayRole:
            return ("—" if value is None else f"{value:.1f}") if column >= 2 else str(value or "—")
        if role == Qt.TextAlignmentRole:
            return int((Qt.AlignRight if column >= 2 else Qt.AlignLeft) | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            if column == 0:
                details = [row.get("name"), row.get("creator"), row.get("slug")]
                if row.get("released"):
                    details.append("Release date: " + str(row["released"])[:10])
                for label, key in (("Intelligence", "score"), ("Output tok/s", "tok_s")):
                    number = row.get(key)
                    details.append(label + ": " + ("—" if number is None else f"{number:.1f}"))
                return "\n".join(str(text) for text in details if text)
            if column >= 2 and value is None:
                return "No measurement reported by Artificial Analysis."
            if column == 2:
                return "Artificial Analysis Intelligence Index; this is an index, not a percentage."
            if column == 3:
                return "Median output tokens per second, as reported by Artificial Analysis."
        return None


class BenchmarkFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.query = ""
        self.provider = ""
        self.setSortRole(SORT_ROLE)

    def set_filter(self, query, provider):
        modern = hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange")
        if modern:
            self.beginFilterChange()
        self.query, self.provider = query, provider
        if modern:
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        record = self.sourceModel().rows[row]
        if self.provider and str(record.get("creator") or "") != self.provider:
            return False
        text = " ".join(str(record.get(key) or "") for key in ("name", "creator", "slug")).casefold()
        return all(term in text for term in self.query.split())

    def lessThan(self, left, right):
        a, b = left.data(SORT_ROLE), right.data(SORT_ROLE)
        if a is None or b is None:
            if a is None and b is None:
                return False
            # Missing measurements stay last in both sorting directions.
            return (a is None) == (self.sortOrder() == Qt.DescendingOrder)
        return a < b


class ModelNameDelegate(QStyledItemDelegate):
    def __init__(self, table):
        super().__init__(table)
        self.table = table

    @staticmethod
    def text_layout(text, font, width):
        layout = QTextLayout(text, font)
        wrap = QTextOption()
        wrap.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(wrap)
        layout.beginLayout()
        height = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(60, width))
            line.setPosition(QPointF(0, height))
            height += line.height()
        layout.endLayout()
        return layout, height

    def sizeHint(self, option, index):
        width = max(60, self.table.columnWidth(0) - 24)
        _, height = self.text_layout(str(index.data() or ""), option.font, width)
        return QSize(width + 24, max(48, int(height + 24)))

    def paint(self, painter, option, index):
        view = QStyleOptionViewItem(option)
        self.initStyleOption(view, index)
        text = view.text
        view.text = ""
        self.table.style().drawControl(QStyle.CE_ItemViewItem, view, painter, self.table)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setFont(option.font)
        selected = bool(option.state & QStyle.State_Selected)
        painter.setPen(QColor(SLATE["strong" if selected else "ink"]))
        layout, _ = self.text_layout(text, option.font, option.rect.width() - 24)
        layout.draw(painter, QPointF(option.rect.left() + 12, option.rect.top() + 12))
        painter.restore()


class IntelligenceDelegate(QStyledItemDelegate):
    def __init__(self, table, model):
        super().__init__(table)
        self.table, self.model = table, model

    def paint(self, painter, option, index):
        view = QStyleOptionViewItem(option)
        self.initStyleOption(view, index)
        view.text = ""
        self.table.style().drawControl(QStyle.CE_ItemViewItem, view, painter, self.table)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setFont(option.font)
        painter.setPen(QColor(SLATE["ink"]))
        painter.drawText(option.rect.adjusted(12, 4, -12, -12),
                         int(Qt.AlignRight | Qt.AlignVCenter), str(index.data()))
        value = index.data(SORT_ROLE)
        if value is not None:
            track = option.rect.adjusted(12, option.rect.height() - 10, -12, -7)
            painter.fillRect(track, QColor(SLATE["rule"]))
            fill = QRect(track)
            fill.setWidth(round(track.width() * max(0.0, min(1.0, value / self.model.max_score))))
            painter.fillRect(fill, QColor(SLATE["accent"]))
        painter.restore()


class BenchmarksPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win, self.loading, self._compact = win, False, None
        self.setObjectName("benchmarksPage")
        self.setStyleSheet(benchmark_stylesheet())
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SetNoConstraint)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(4)
        heading.addWidget(self.label("Leaderboard", "benchHeading"))
        heading.addWidget(self.label("Artificial Analysis · Intelligence Index", "benchCaption"))
        header.addLayout(heading, 1)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setObjectName("benchRefresh")
        self.refresh_button.setAccessibleName("Refresh Artificial Analysis leaderboard")
        self.refresh_button.clicked.connect(lambda: self.refresh(force=True))
        header.addWidget(self.refresh_button, 0, Qt.AlignVCenter)
        layout.addLayout(header)

        self.search = QLineEdit()
        self.search.setObjectName("benchSearch")
        self.search.setPlaceholderText("Search models or providers…")
        self.search.setAccessibleName("Search leaderboard models")
        self.search.setClearButtonEnabled(True)
        self.provider = QComboBox()
        self.provider.setObjectName("benchFilter")
        self.provider.setAccessibleName("Filter by model provider")
        self.provider.addItem("All providers", "")
        self.sort_picker = QComboBox()
        self.sort_picker.setObjectName("benchFilter")
        self.sort_picker.setAccessibleName("Sort leaderboard models")
        for label, data in (("Intelligence", (2, Qt.DescendingOrder)),
                            ("Output speed", (3, Qt.DescendingOrder)), ("Model name", (0, Qt.AscendingOrder))):
            self.sort_picker.addItem(label, data)
        for combo in (self.provider, self.sort_picker):
            combo.setMinimumWidth(0)
            combo.setMinimumContentsLength(4)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.filters = QGridLayout()
        self.filters.setSpacing(8)
        layout.addLayout(self.filters)
        self._layout_filters(False)
        self.status = self.label("Load the leaderboard to compare models.", "benchStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.stack = QStackedWidget()
        self.table = QTableView()
        self.table.setObjectName("benchTable")
        self.table.setAccessibleName("Artificial Analysis model leaderboard")
        self.model = BenchmarkModel(self)
        self.proxy = BenchmarkFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table.setModel(self.proxy)
        self.table.setWordWrap(True)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(48)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(64)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column, width in ((1, 148), (2, 120), (3, 124)):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            header.resizeSection(column, width)
        self.table.setItemDelegateForColumn(0, ModelNameDelegate(self.table))
        self.table.setItemDelegateForColumn(2, IntelligenceDelegate(self.table, self.model))
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(2, Qt.DescendingOrder)
        self.stack.addWidget(self.table)
        empty = QWidget()
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(24, 24, 24, 24)
        ev.addStretch()
        self.empty_title = self.label("No leaderboard data loaded", "benchEmptyTitle")
        self.empty_title.setWordWrap(True)
        self.empty_body = self.label("Refresh to load Artificial Analysis model scores.", "benchCaption")
        self.empty_body.setWordWrap(True)
        ev.addWidget(self.empty_title)
        ev.addWidget(self.empty_body)
        self.settings_button = QPushButton("Open Settings")
        self.settings_button.setObjectName("benchSettings")
        self.settings_button.clicked.connect(lambda: win._set_page("settings"))
        ev.addWidget(self.settings_button, 0, Qt.AlignLeft)
        ev.addStretch()
        self.stack.addWidget(empty)
        self.stack.setCurrentIndex(1)
        self.loading_view = LoadingSurface(self.stack, "leaderboard", "Loading the leaderboard…")
        layout.addWidget(self.loading_view, 1)
        footer = self.label(BD.AA_ATTR + " · A dash means no reported measurement.", "benchCaption")
        footer.setWordWrap(True)
        layout.addWidget(footer)

        self.reflow = QTimer(self)
        self.reflow.setSingleShot(True)
        self.reflow.setInterval(80)
        self._row_heights = {}
        self.reflow.timeout.connect(self._resize_visible_rows)
        self.search.textChanged.connect(self._filter)
        self.provider.currentIndexChanged.connect(self._filter)
        self.sort_picker.currentIndexChanged.connect(self._sort)
        header.sectionResized.connect(lambda *a: self.reflow.start())
        header.sortIndicatorChanged.connect(lambda *a: self._layout_columns())
        self.table.verticalScrollBar().valueChanged.connect(lambda *a: self.reflow.start())
        decorate_buttons(self)

    @staticmethod
    def label(text, name):
        label = QLabel(text)
        label.setObjectName(name)
        label.setTextFormat(Qt.PlainText)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        return label

    def _layout_filters(self, compact):
        if compact == self._compact:
            return
        self._compact = compact
        for widget in (self.search, self.provider, self.sort_picker):
            self.filters.removeWidget(widget)
        self.filters.addWidget(self.search, 0, 0, 1, 2 if compact else 1)
        self.filters.addWidget(self.provider, 1 if compact else 0, 0 if compact else 1)
        self.filters.addWidget(self.sort_picker, 1 if compact else 0, 1 if compact else 2)
        self.filters.setColumnStretch(0, 1 if compact else 3)
        self.filters.setColumnStretch(1, 1)
        self.filters.setColumnStretch(2, 0 if compact else 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_filters(self.width() < 640)
        self._layout_columns()
        self.reflow.start()

    def showEvent(self, event):
        super().showEvent(event)
        self.reflow.start()

    def _resize_visible_rows(self):
        if not self.table.isVisible() or not self.proxy.rowCount():
            return
        top = max(0, self.table.indexAt(QPoint(2, 2)).row())
        delegate = self.table.itemDelegateForColumn(0)
        option = QStyleOptionViewItem()
        option.initFrom(self.table)
        width, font = self.table.columnWidth(0), self.table.font().key()
        for row in range(top, min(self.proxy.rowCount(), top + 48)):
            index = self.proxy.index(row, 0)
            key = (index.data(), width, font)
            if key not in self._row_heights:
                self._row_heights[key] = delegate.sizeHint(option, index).height()
            if self.table.rowHeight(row) != self._row_heights[key]:
                self.table.setRowHeight(row, self._row_heights[key])
        if len(self._row_heights) > 500:
            self._row_heights = dict(list(self._row_heights.items())[-250:])

    def _layout_columns(self):
        self.table.setColumnHidden(1, self.width() < 760)
        speed = self.table.horizontalHeader().sortIndicatorSection() == 3
        self.table.setColumnHidden(2, self.width() < 520 and speed)
        self.table.setColumnHidden(3, self.width() < 520 and not speed)
        self.reflow.start()

    def _sort(self, *_):
        column, order = self.sort_picker.currentData()
        self.table.sortByColumn(column, order)
        self.reflow.start()

    def _filter(self, *_):
        self.proxy.set_filter(self.search.text().casefold().strip(), self.provider.currentData() or "")
        count, total = self.proxy.rowCount(), self.model.rowCount()
        if total:
            self._status(f"Showing {count} of {total} models" + (" · refreshing…" if self.loading else ""))
            self.stack.setCurrentIndex(0 if count else 1)
            if not count:
                self.empty_title.setText("No matching models")
                self.empty_body.setText("Try another model name or provider, or clear the search.")
                self.settings_button.hide()
        self.reflow.start()

    def _status(self, text, state="success"):
        self.status.setText(text)
        self.status.show()
        self.status.setProperty("state", state)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def show_rows(self, rows):
        previous = self.provider.currentData()
        self.model.set_rows(rows)
        self.provider.blockSignals(True)
        self.provider.clear()
        self.provider.addItem("All providers", "")
        for creator in sorted({str(r.get("creator")) for r in self.model.rows if r.get("creator")}):
            self.provider.addItem(creator, creator)
        self.provider.setCurrentIndex(max(0, self.provider.findData(previous)))
        self.provider.blockSignals(False)
        self._filter()

    def show_error(self, message):
        self._status(message, "error")
        if not self.model.rowCount():
            self.empty_title.setText("Benchmark feed unavailable")
            self.empty_body.setText(message)
            self.settings_button.show()
            self.stack.setCurrentIndex(1)

    def refresh(self, *, force=False):
        if self.loading:
            return
        self.loading = True
        request = self._refresh_token = object()
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("Loading…")
        has_data = bool(self.model.rowCount())
        self._status("Showing loaded scores — refreshing." if has_data else
                     "Loading Artificial Analysis leaderboard.", "loading")
        self.status.setVisible(has_data)
        self.loading_view.set_loading(not has_data)

        def job():
            try:
                stale = False

                def mark_stale():
                    nonlocal stale
                    stale = True

                payload = BD.fetch_aa(max_age_s=0 if force else 6 * 3600, on_stale=mark_stale)
                rows = BD.normalize_aa(payload)
                if rows:
                    return {"rows": rows, "stale": stale}
                if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                    return {"empty": True}
                return {"error": "No scores returned. Check the Artificial Analysis API key in Settings, then refresh."}
            except Exception:
                return {"rows": [], "error": "Could not load the benchmark feed. Try refreshing again."}

        def paint(result):
            if request is not self._refresh_token or not self.loading:
                return
            self.loading = False
            self.refresh_button.setText("Refresh")
            self.refresh_button.setEnabled(True)
            if result.get("rows"):
                self.show_rows(result["rows"])
                if result.get("stale"):
                    self._status("Refresh failed. Showing cached scores that may be outdated.", "error")
            elif result.get("empty") and not self.model.rowCount():
                self._status("The leaderboard returned no scores.")
                self.empty_title.setText("No model scores returned")
                self.empty_body.setText("Try refreshing the leaderboard later.")
                self.settings_button.hide()
                self.stack.setCurrentIndex(1)
            else:
                self.show_error(result.get("error") or "No new scores returned. Showing the last loaded data.")
            self.loading_view.set_loading(False)

        def stopped():
            if request is self._refresh_token and self.loading:
                paint({"error": "Leaderboard refresh stopped. Try again."})

        try:
            self.win._run(job, paint, modal=False,
                          on_error=lambda _: paint({"error": "Could not load the benchmark feed. Try refreshing again."}),
                          on_finished=stopped)
        except Exception:
            paint({"error": "Could not start the benchmark refresh. Try again."})


def build_benchmarks_page(win):
    page = BenchmarksPage(win)
    win._bench_refresh = page.refresh
    return page
