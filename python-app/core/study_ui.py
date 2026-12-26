"""One local notebook per saved project. Planning state is never a run permission."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, Qt, QTimer, QSize
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
    QPushButton, QRadioButton, QScrollArea, QSizePolicy, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget, QStyledItemDelegate, QStyle,
)

from . import research_project as P, research_results as R, research_workspace as RW, study_statistics, workspace as WS
from .ui_design import FONT_BODY, SLATE, configure_labs_tool_scroll
from .ui_icons import ClearButton, icon

STAGES = ("Idea", "Research plan", "Experiment", "Analysis", "Writing", "Review & Export")
FIELDS = ("novelty", "feasibility", "gap", "hypothesis", "method", "design",
          "metrics", "notes", "interpretation", "experiment_notes")
ROUTES = (
    ("Test an idea", "Plan a study, run an experiment and interpret the results.", 0),
    ("Review literature", "Collect sources and go straight from research to writing.", 0),
    ("Use existing results", "Add measurements and inspect the observations.", 1),
    ("Review a manuscript", "Open a local draft in Reviewer without a model.", None),
)


def label(text, style="guideStep"):
    widget = QLabel()
    widget.setTextFormat(Qt.PlainText)
    widget.setText(text)
    widget.setWordWrap(True)
    widget.setObjectName(style)
    return widget


def button(text, callback, symbol="", primary=False):
    widget = ClearButton(text)
    widget.setMinimumHeight(34)
    widget.setObjectName("primary" if primary else "resumeLink")
    if symbol:
        widget.setIcon(icon(symbol, "primary" if primary else "accent"))
    widget.clicked.connect(lambda _=False: callback())
    return widget


def measurement_location(location):
    parts = [f"{key.replace('_', ' ').capitalize()} {value}" for key, value in location.items()
             if isinstance(value, (str, int)) and value != ""]
    columns = location.get("columns", {})
    names = [columns.get(k, {}).get("name") for k in ("value", "unit")]
    if any(names):
        parts.append(", ".join(filter(None, names)))
    return " · ".join(parts)


def card(layout, title):
    frame = QFrame()
    frame.setObjectName("card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(16, 14, 16, 14)
    box.setSpacing(9)
    box.addWidget(label(title, "deskHeading"))
    layout.addWidget(frame)
    return box


def actions(layout, *buttons):
    row = QHBoxLayout()
    for item in buttons:
        row.addWidget(item)
    row.addStretch()
    layout.addLayout(row)


def create_project(base, project_id, question, route):
    mode = ROUTES[route][2]
    if mode is None:
        raise ValueError("Choose a study type.")
    record = dict(schema=1, project_id=project_id.strip(),
        question=question.strip(), mode=P.MODES[mode], materials=[])
    # The empirical desk stays empirical while its AI job moves from source
    # discovery and planning to writing from validated, approved measurements.
    if route == 0:
        record["study_intent"] = "empirical"
    project = P.validate_project(record)
    relative = f"research/{project['project_id']}.json"
    with WS.metadata_update(base):
        path = P.unlinked(base, relative)
        if path.exists() or any(p.project_id == project["project_id"] for p in RW.discover_projects(base).projects):
            raise ValueError("This project ID already exists. Choose another ID or open Projects.")
        WS.atomic_write(path, P.canonical(project), base=base)
    return relative


class NewStudy(QDialog):
    def __init__(self, win, question="", route=0, *, chosen=False):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("New research")
        self.resize(510, 348 if chosen else 490)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(label(ROUTES[route][0] if chosen else "Where are you starting?", "studyTitle"))
        self.routes = QButtonGroup(self)
        for i, (title, hint, _) in enumerate(ROUTES):
            option = QRadioButton(title)
            option.setObjectName("studyRoute")
            option.setToolTip(hint)
            option.setVisible(not chosen)
            self.routes.addButton(option, i)
            layout.addWidget(option)
        self.hint = label("", "hint")
        layout.addWidget(self.hint)
        self.form = QWidget()
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. response-time")
        self.name.setAccessibleName("Project ID")
        self.question = QPlainTextEdit()
        self.question.setPlainText(question)
        self.question.setAccessibleName("Research question")
        self.question.setPlaceholderText("What do you want to find out?")
        self.question.setMaximumHeight(84)
        form.addWidget(label("Project ID  ·  lowercase letters, numbers and hyphens", "hint"))
        form.addWidget(self.name)
        form.addWidget(label("Research question", "menuName"))
        form.addWidget(self.question)
        form.addWidget(label("Only the question and project details are saved locally. Add files separately.", "hint"))
        layout.addWidget(self.form)
        layout.addStretch()
        self.error = label("", "labsSetupError")
        self.error.hide()
        layout.addWidget(self.error)
        self.create = button("Create project", self._create, "plus", True)
        actions(layout, self.create, button("Cancel", self.reject))
        self.routes.idClicked.connect(self._route)
        self.routes.button(route).setChecked(True)
        self._route(route)
        self.name.setFocus()

    def _route(self, index):
        self.form.setVisible(index != 3)
        self.hint.setText(ROUTES[index][1])
        self.create.setText("Open Reviewer" if index == 3 else "Create project")
        self.error.hide()

    def _create(self):
        route = self.routes.checkedId()
        if route == 3:
            self.accept()
            self.win._open_labs_studio_tab(0)
            return
        try:
            if self.win._workspace_busy():
                raise ValueError("Wait for the current run before switching projects.")
            base = WS.ensure_layout()
            if base != self.win.workspace_panel.base:
                self.win.workspace_panel.reload()
            self.win.labs_presenter.check_workspace(base)
            if not self.name.text().strip():
                self.name.setFocus()
                raise ValueError("Enter a project ID such as response-time.")
            rel = create_project(base, self.name.text(), self.question.toPlainText(), route)
            self.win.workspace_panel.research_panel.load_project(rel)
        except (ValueError, OSError, RuntimeError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()
        self.win.study.go(3 if route == 2 else (-1 if route == 0 else 1))


class Notebook:
    """Per-project append history and working notes, separate from scientific inputs."""

    def __init__(self, base, relative, project):
        self.base = Path(base)
        self.key = P.sha([relative, project["project_id"]])
        self.relative = f".labs-notes/{self.key}.json"
        self.outline = RW.project_draft_path(relative, project["project_id"])
        self.snapshot = self._read()
        self.state = json.loads(self.snapshot) if self.snapshot else {}
        if (not isinstance(self.state, dict) or self.state.get("schema", 1) != 1
                or any(not isinstance(self.state.get(k, ""), str) for k in FIELDS)
                or not isinstance(self.state.get("events", []), list)
                or not all(isinstance(v, str) for v in self.state.get("events", []))
                or type(self.state.get("stage", 0)) is not int or self.state.get("stage", 0) not in range(6)):
            raise ValueError("Invalid local notebook. The original was left intact.")
        self.state["schema"] = 1
        self.state.setdefault("events", [])

    def _read(self):
        path = P.unlinked(self.base, self.relative)
        return P.read_bytes(path) if path.exists() else None

    def save(self, fields, event, stage, *, table_digest=None):
        updated = {**self.state, **fields, "stage": stage}
        if table_digest is not None:
            updated["copied_table_sha256"] = table_digest
        if updated == self.state and not event:
            return
        if event:
            stamp = datetime.now().strftime("%Y-%m-%d  %H:%M")
            updated["events"] = [f"{stamp}    {event}", *updated["events"][:149]]
        data = P.canonical(updated)
        if len(data) > WS.MAX_READ_BYTES:
            raise ValueError("Notebook too large. Shorten the notes before saving.")
        with WS.metadata_update(self.base):
            if self._read() != self.snapshot:
                raise ValueError("Notebook changed on disk. Copy your edits before reopening the project.")
            WS.atomic_write(P.unlinked(self.base, self.relative), data, base=self.base)
        self.state, self.snapshot = updated, data


def grouped_trials(rows):
    """Don't put unlike metrics, units or populations on the same scale."""
    groups = {}
    for row in rows:
        key = tuple(row.get(k) for k in ("experiment_id", "dataset", "split", "metric", "unit", "aggregation"))
        groups.setdefault(key, []).append(row)
    return groups


def trial_context(row):
    conditions = [f"{key.replace('_', ' ')} {value}" for key, value in row.get("conditions", {}).items()
                  if value is not None]
    if row["aggregation"] == "count_ratio":
        conditions.append(f"denominator {row.get('denominator')}")
    fixed = row.get("binding", {}).get("location", {}).get("fixed_regression")
    if isinstance(fixed, dict):
        conditions.append(f"{fixed.get('feature')} → {fixed.get('target')} · seed {fixed.get('seed')}")
    if not (row.get("unit") or "").strip():
        conditions.append(row["id"])
    return " · ".join(conditions) or "No conditions reported"


class FilterBox(QComboBox):
    """The app stylesheet replaces the native drop-down area, including its indicator."""

    def __init__(self):
        super().__init__()
        self.setObjectName("studyFilter")

    def paintEvent(self, event):
        super().paintEvent(event)
        x, y = self.width() - 14, self.height() // 2
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(SLATE["accent"]), 1.5))
            painter.drawLine(x - 4, y - 2, x, y + 2)
            painter.drawLine(x, y + 2, x + 4, y - 2)


class JournalDelegate(QStyledItemDelegate):
    """Display the timestamp directly beneath the run identifier."""
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(60)
        return size

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        if option.state & QStyle.State_Selected:
            painter.fillRect(rect, QColor(SLATE["selected"]))
        x, y = rect.left() + 14, rect.center().y()
        painter.setPen(QColor(SLATE["rule"]))
        painter.drawLine(x, rect.top(), x, rect.bottom())
        painter.setBrush(QColor(SLATE["accent"]))
        painter.drawEllipse(x - 5, y - 5, 10, 10)
        stamp = index.siblingAtColumn(5).data() or "—"
        for text, offset, color in ((index.data(), -3, "strong"), (stamp, 16, "muted")):
            painter.setPen(QColor(SLATE[color]))
            painter.drawText(x + 15, y + offset, option.fontMetrics.elidedText(text, Qt.ElideRight, rect.width()-32))
        painter.restore()


class TrialDelegate(QStyledItemDelegate):
    """Draw the data color even when the application stylesheet owns the row."""
    def paint(self, painter, option, index):
        background = index.data(Qt.BackgroundRole)
        if not background:
            return super().paint(painter, option, index)
        painter.save()
        rect = option.rect.adjusted(2, 2, -2, -2)
        painter.fillRect(rect, background)
        painter.setPen(index.data(Qt.ForegroundRole).color())
        value = index.data(Qt.DisplayRole)
        painter.drawText(rect, Qt.AlignCenter, option.fontMetrics.elidedText(value, Qt.ElideRight, rect.width()))
        if option.state & QStyle.State_Selected:
            painter.setPen(QPen(QColor(SLATE["accent"]), 2))
            painter.drawRect(rect.adjusted(-1, -1, 0, 0))
        painter.restore()


class GreenLineGraph(QWidget):
    """Observation series for the current data selection."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._points: list[tuple[str, float]] = []
        self._unit = ""
        self._title = "Observation trajectory"
        self.setMinimumHeight(188)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName("Observation line chart")

    def set_series(self, points: list[tuple[str, float]], *, title: str = "", unit: str = ""):
        self._points = list(points)
        if title:
            self._title = title
        self._unit = unit
        self.update()

    @staticmethod
    def _axis_font():
        font = QFont(FONT_BODY)
        font.setPixelSize(13)
        return font

    def _axis_layout(self, y_ticks):
        """Measure labels before reserving plot margins; return only readable ticks."""
        metrics = QFontMetrics(self._axis_font())
        width, height = self.width(), self.height()
        tick_h = metrics.height()
        label_width = min(max(metrics.horizontalAdvance(label) + 6
                              for label, _ in self._points),
                          max(20, min(150, width // 4)))
        y_width = min(max(metrics.horizontalAdvance(text) for text in y_ticks) + 6,
                      max(25, width // 4))
        left = max(y_width + 14, (label_width + 1) // 2 + 8)
        top = 2 * tick_h + 18
        right = max(left + 1, width - (label_width + 1) // 2 - 8)
        bottom = max(top + 1, height - tick_h - 14)
        count = len(self._points)
        slots = min(count, max(2, (right - left) // (label_width + 6) + 1))
        indices = [round(i * (count - 1) / (slots - 1)) for i in range(slots)] if slots > 1 else [0]
        ticks = {}
        for i in indices:
            x = left + ((right - left) * i / (count - 1) if count > 1 else (right - left) / 2)
            box = QRect(round(x - label_width / 2), bottom + 7, label_width, tick_h)
            ticks[i] = (box, metrics.elidedText(self._points[i][0], Qt.ElideMiddle, label_width))
        return left, top, right, bottom, ticks

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect()
        bg = QColor(SLATE["chart_bg"])
        grid_c = QColor(SLATE["chart_grid"])
        border_c = QColor(SLATE["rule"])
        line_c = QColor(SLATE["chart_line"])
        base_c = QColor(SLATE["chart_baseline"])
        muted_c = QColor(SLATE["muted"])
        ink_c = QColor(SLATE["ink"])

        painter.fillRect(rect, bg)
        painter.setPen(QPen(border_c, 1))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))

        painter.setFont(self._axis_font())
        metrics = painter.fontMetrics()
        line_height = metrics.height()
        painter.setPen(QColor(SLATE["secondary"]))
        title = metrics.elidedText(self._title, Qt.ElideRight, max(1, rect.width() - 24))
        painter.drawText(12, 6, max(1, rect.width() - 24), line_height,
                         Qt.AlignLeft | Qt.AlignVCenter, title)

        if not self._points:
            painter.drawText(rect, Qt.AlignCenter, "No matching numeric observations.")
            return

        vals = [v for _, v in self._points]
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * 0.14 if hi != lo else (abs(hi) * 0.1 or 1.0)
        ymin, ymax = lo - pad, hi + pad
        span = max(ymax - ymin, 1e-9)

        y_ticks = [f"{ymax - step / 3.0 * span:.3g}" for step in range(4)]
        left, top, right, bottom, ticks = self._axis_layout(y_ticks)
        plot_w = max(right - left, 1)
        plot_h = max(bottom - top, 1)

        # Latest value readout top-right
        latest = vals[-1]
        unit_suffix = f" {self._unit}" if self._unit else ""
        painter.setPen(line_c)
        latest_text = f"Latest: {latest:.3g}{unit_suffix}  ({len(vals)} pts)"
        painter.drawText(12, line_height + 8, max(1, rect.width() - 24), line_height,
                         Qt.AlignRight | Qt.AlignVCenter,
                         metrics.elidedText(latest_text, Qt.ElideRight, max(1, rect.width() - 24)))

        # Horizontal grid lines & Y-axis ticks
        for step in range(4):
            frac = step / 3.0
            y = top + frac * plot_h
            painter.setPen(QPen(grid_c if step < 3 else border_c, 1))
            painter.drawLine(QPointF(left, y), QPointF(right, y))
            painter.setPen(QColor(SLATE["secondary"]))
            painter.drawText(6, int(y - line_height / 2), left - 12, line_height,
                             Qt.AlignRight | Qt.AlignVCenter, y_ticks[step])

        # Mean dashed baseline
        mean_v = sum(vals) / len(vals)
        mean_y = bottom - ((mean_v - ymin) / span) * plot_h
        dash_pen = QPen(base_c, 1, Qt.DashLine)
        painter.setPen(dash_pen)
        painter.drawLine(QPointF(left, mean_y), QPointF(right, mean_y))

        # Compute polyline points
        count = len(self._points)
        coords: list[QPointF] = []
        for idx, (_, val) in enumerate(self._points):
            x = left + (plot_w * idx / max(count - 1, 1)) if count > 1 else left + plot_w * 0.5
            y = bottom - ((val - ymin) / span) * plot_h
            coords.append(QPointF(x, y))

        # Subtle fill beneath the line
        if len(coords) >= 2:
            poly = QPolygonF([QPointF(coords[0].x(), bottom), *coords, QPointF(coords[-1].x(), bottom)])
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(line_c.red(), line_c.green(), line_c.blue(), 22)))
            painter.drawPolygon(poly)

            painter.setPen(QPen(line_c, 2))
            painter.drawPolyline(QPolygonF(coords))

        # Nodes and X labels
        for idx, pt in enumerate(coords):
            is_last = idx == count - 1
            painter.setBrush(QBrush(line_c if is_last else bg))
            painter.setPen(QPen(line_c, 1.8))
            painter.drawEllipse(pt, 4.0 if is_last else 3.0, 4.0 if is_last else 3.0)
            if idx in ticks:
                painter.setPen(ink_c if is_last else QColor(SLATE["secondary"]))
                box, label = ticks[idx]
                painter.drawText(box, Qt.AlignCenter, label)


class DataRow(QTreeWidgetItem):
    """Keep numbers and timestamps sortable independently of their display units."""

    def __init__(self, cells, sort_values=None):
        super().__init__(cells)
        self.sort_values = sort_values or {}
        for col, value in enumerate(cells):
            self.setToolTip(col, value)

    def __lt__(self, other):
        col = self.treeWidget().sortColumn()
        if col in self.sort_values:
            return self.sort_values[col] < other.sort_values[col]
        return self.text(col).casefold() < other.text(col).casefold()


def data_grid(title, columns):
    table = QTreeWidget()
    table.setObjectName("studyGrid")
    table.setAccessibleName(title)
    table.setHeaderLabels(columns)
    table.setRootIsDecorated(False)
    table.setUniformRowHeights(True)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setTextElideMode(Qt.ElideRight)
    table.setMinimumHeight(142)
    table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    table.header().setSectionResizeMode(QHeaderView.Stretch)
    table.header().setMinimumSectionSize(56)
    table.setSortingEnabled(True)
    table.sortByColumn(-1, Qt.AscendingOrder)
    return table


def search_field(hint):
    field = QLineEdit()
    field.setObjectName("gridSearch")
    field.setAccessibleName(hint)
    field.setPlaceholderText(hint)
    field.setClearButtonEnabled(True)
    field.addAction(icon("search", "muted"), QLineEdit.LeadingPosition)
    field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return field


def filter_grid(table, match):
    first = None
    count = 0
    for i in range(table.topLevelItemCount()):
        item = table.topLevelItem(i)
        visible = match(item)
        item.setHidden(not visible)
        if visible:
            count += 1
            if first is None:
                first = item
    if table.currentItem() is None or table.currentItem().isHidden():
        table.setCurrentItem(first)
    return count


class StudyHome(QScrollArea):
    """The entry surface offers the four ways in, without any project-only controls."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(6, 6, 10, 14)
        layout.setSpacing(14)
        self.content = layout
        self.create_panel = QWidget()
        create = QVBoxLayout(self.create_panel)
        create.setContentsMargins(0, 0, 0, 0)
        create.setSpacing(10)
        self.start_title = label("Where are you starting?", "studyTitle")
        create.addWidget(self.start_title)
        layout.addWidget(self.create_panel)
        routes = QGridLayout()
        routes.setSpacing(9)
        self.routes = []
        for i, ((title, hint, _), symbol) in enumerate(zip(ROUTES, ("flask-conical", "book-open", "chart-no-axes-combined", "check"))):
            tile = QPushButton()
            tile.setObjectName("entryTile")
            tile.setAccessibleName(title)
            tile.setAccessibleDescription(hint)
            tile.setMinimumHeight(86)
            tile.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row = QHBoxLayout(tile)
            row.setContentsMargins(14, 9, 14, 9)
            row.setSpacing(14)
            mark = QLabel()
            mark.setObjectName("entryMark")
            mark.setPixmap(icon(symbol, "accent").pixmap(QSize(23, 23), self.devicePixelRatioF()))
            row.addWidget(mark, 0, Qt.AlignVCenter)
            text = QVBoxLayout()
            text.setAlignment(Qt.AlignVCenter)
            text.setSpacing(4)
            text.addWidget(label(title, "menuName"))
            text.addWidget(label(hint, "introHint"))
            row.addLayout(text, 1)
            for child in tile.findChildren(QLabel):
                child.setAttribute(Qt.WA_TransparentForMouseEvents)
            tile.clicked.connect(lambda _=False, index=i: self.start(index))
            routes.addWidget(tile, i // 2, i % 2)
            self.routes.append(tile)
        create.addLayout(routes)
        self.project_panel = QFrame()
        self.project_panel.setObjectName("card")
        projects = QVBoxLayout(self.project_panel)
        projects.setContentsMargins(16, 14, 16, 14)
        projects.setSpacing(10)
        bar = QHBoxLayout()
        self.count = label("Projects", "deskHeading")
        bar.addWidget(self.count)
        self.blank_space = QWidget()
        self.blank_space.setObjectName("gridTools")
        bar.addWidget(self.blank_space, 1)
        self.query = search_field("Search projects or questions")
        self.query.textChanged.connect(self._filter)
        self.query.returnPressed.connect(self._open_selected)
        bar.addWidget(self.query, 1)
        self.kind = FilterBox()
        self.kind.setAccessibleName("Filter by project type")
        self.kind.addItem("All types", "")
        for mode, name in zip(P.MODES, ("Literature", "Empirical", "Experiment notes")):
            self.kind.addItem(name, mode)
        self.warning = ""
        self.kind.currentIndexChanged.connect(self._filter)
        bar.addWidget(self.kind)
        bar.addWidget(button("Library", lambda: win._open_labs_destination("projects"), "book-open"))
        projects.addLayout(bar)
        self.projects = data_grid("Saved projects", ["Project", "Question", "Type", "Files", "File updated"])
        header = self.projects.header()
        header.setStretchLastSection(False)
        for col in (2, 3, 4):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.resizeSection(0, 168)
        self.projects.sortByColumn(4, Qt.DescendingOrder)
        self.projects.setSelectionMode(QAbstractItemView.SingleSelection)
        self.projects.itemActivated.connect(lambda *_: self._open_selected())
        self.projects.currentItemChanged.connect(self._selection)
        self.projects.itemSelectionChanged.connect(self._selection)
        header.sortIndicatorChanged.connect(self._selection)
        projects.addWidget(self.projects)
        self.info = label("", "hint")
        projects.addWidget(self.info)
        bottom = QHBoxLayout()
        selected = QVBoxLayout()
        selected.setSpacing(4)
        self.selection_title = label("Select a project to open.", "menuName")
        self.selection_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.selection_title.setAccessibleName("Selected project")
        selected.addWidget(self.selection_title)
        self.selection = label("", "hint")
        self.selection.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.selection.setAccessibleName("Selected project details")
        selected.addWidget(self.selection)
        bottom.addLayout(selected, 1)
        self.open_selected = button("Open project", self._open_selected, "folder-open", True)
        self.open_selected.setEnabled(False)
        bottom.addWidget(self.open_selected)
        projects.addLayout(bottom)
        layout.addWidget(self.project_panel)
        quick = QHBoxLayout()
        quick.addWidget(button("Configure AI run", lambda: win._show_labs_tool(win.labs_setup_scroll), "play"))
        quick.addWidget(button("Open draft", lambda: win._open_labs_studio_tab(1), "pencil"))
        quick.addStretch()
        quick.addWidget(button("Quick guide   F1", win._show_labs_guide, "book-open"))
        layout.addLayout(quick)
        layout.addStretch()
        configure_labs_tool_scroll(self, body, "Home")

    def start(self, route):
        if route == 3:
            self.win._open_labs_studio_tab(0)
        else:
            self.win.study.new(route, chosen=True)

    def _selected_project(self):
        item = self.projects.currentItem()
        if item is None or item.isHidden() or not item.isSelected() or not item.data(0, Qt.UserRole):
            return None
        return item

    def _selection(self, *_):
        item = self._selected_project()
        self.open_selected.setEnabled(item is not None)
        if item is None:
            self.selection_title.setText("Select a project to open.")
            self.selection_title.setToolTip("")
            self.selection.setText("Choose a row in the list above.")
            self.selection.setToolTip("")
            self.open_selected.setAccessibleName("Open project")
            self.open_selected.setToolTip("Select a project first.")
            return
        title = f"Selected: {item.text(0)}"
        question = " ".join(item.text(1).split())
        metadata = f"{item.text(2)} | {item.text(3)} files | Updated {item.text(4)}"
        summary = question if len(question) <= 180 else question[:179] + "\u2026"
        self.selection_title.setText(title)
        self.selection_title.setToolTip(title)
        self.selection.setText(f"{metadata}\n{summary}")
        self.selection.setToolTip(f"{title}\n{metadata}\n{question}")
        self.open_selected.setAccessibleName(f"Open project: {item.text(0)}")
        self.open_selected.setToolTip(f"Open {item.text(0)}")
        self.projects.scrollToItem(item, QAbstractItemView.EnsureVisible)

    def _open_selected(self):
        item = self._selected_project()
        if item is not None:
            self.open_project(item.data(0, Qt.UserRole))

    def _filter(self):
        needle, mode = self.query.text().strip().casefold(), self.kind.currentData()
        # A new filter is a new choice. Do not silently make the first result
        # current or keep a selection from a different visible result set.
        previous_block = self.projects.blockSignals(True)
        count = 0
        try:
            self.projects.clearSelection()
            self.projects.setCurrentItem(None)
            for index in range(self.projects.topLevelItemCount()):
                item = self.projects.topLevelItem(index)
                visible = ((not mode or item.data(2, Qt.UserRole) == mode)
                           and needle in (item.text(0) + " " + item.text(1)).casefold())
                item.setHidden(not visible)
                count += int(visible)
        finally:
            self.projects.blockSignals(previous_block)
        self._selection()
        total = self.projects.topLevelItemCount()
        self.count.setText(f"Projects  ·  {count}" if count == total else f"Projects  ·  {count}/{total}")
        self.projects.setVisible(bool(count))
        self.projects.setFixedHeight(42 + min(5, max(1, count)) * 38)
        self.open_selected.setVisible(bool(count))
        self.selection_title.setVisible(bool(count))
        self.selection.setVisible(bool(count))
        self.kind.setVisible(bool(total))
        self.query.setVisible(bool(total))
        self.blank_space.setVisible(not total)
        message = self.warning
        if not count and not message:
            message = ("No matches. Clear the search or choose All types." if total else
                       "Choose a starting point above. Your saved projects will appear here.")
        self.info.setText(message)
        self.info.setVisible(bool(message))

    def refresh(self):
        previous_block = self.projects.blockSignals(True)
        self.projects.clear()
        self.warning = ""
        base = self.win.workspace_panel.base
        self.projects.setSortingEnabled(False)
        try:
            if base and base.is_dir():
                discovery = RW.discover_projects(base)
                if discovery.duplicate_project_ids or discovery.invalid_files:
                    self.warning = "Some projects need attention. Open Library to see workspace notices."
                for record in discovery.projects:
                    if record.project_id in discovery.duplicate_project_ids:
                        continue
                    try:
                        modified = P.unlinked(base, record.relative_path).stat().st_mtime
                    except OSError:
                        self.warning = "A project file is unavailable. Open Library to refresh the list."
                        continue
                    materials = len(record.materials)
                    study_type = P.MODES[1] if record.study_intent == "empirical" else record.mode
                    item = DataRow([record.project_id, record.question,
                        self.kind.itemText(self.kind.findData(study_type)), str(materials),
                        datetime.fromtimestamp(modified).strftime("%d %b %Y")], {3: materials, 4: modified})
                    item.setData(0, Qt.UserRole, record.relative_path)
                    item.setData(2, Qt.UserRole, study_type)
                    item.setIcon(0, icon("folder-open", "accent"))
                    item.setTextAlignment(3, Qt.AlignCenter)
                    self.projects.addTopLevelItem(item)
        except (OSError, ValueError, RuntimeError) as exc:
            self.warning = str(exc)
        finally:
            self.projects.setSortingEnabled(True)
            self.projects.blockSignals(previous_block)
        has_records = bool(self.projects.topLevelItemCount())
        self.content.removeWidget(self.project_panel)
        self.content.insertWidget(0 if has_records else 1, self.project_panel)
        self.start_title.setText("Start another study" if has_records else "Where are you starting?")
        self._filter()

    def open_project(self, path):
        try:
            if self.win._workspace_busy():
                raise ValueError("Finish the current run before switching projects.")
            panel = self.win.workspace_panel.research_panel
            if panel.relative != path or not panel.use_project.isChecked() or P.load_project(panel.base, path) != panel.project:
                panel.load_project(path)
            if panel.project["mode"] == "new_experiment":
                self.win._show_labs_tool(panel)
            else:
                self.win.study.go(-1)
        except (OSError, ValueError, RuntimeError) as exc:
            self.info.setText(str(exc))


class StudyDesk(QScrollArea):
    """Project overview, editable research plan, experiment history and observation plots."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.panel = win.workspace_panel.research_panel
        self.book = None
        self.search_dialog = None
        self.stage = -1
        self.runs = []
        self.fields = {}
        self.approved = set()
        self.approval_warning = ""
        self.dirty = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(650)
        self.timer.timeout.connect(self.flush)
        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(4, 6, 10, 8)
        root.setSpacing(12)
        header = QHBoxLayout()
        self.question = label("", "studyTitle")
        header.addWidget(self.question, 1)
        self.save_state = label("", "hint")
        header.addWidget(self.save_state)
        self.save_button = button("Save notes", self.flush, "save")
        header.addWidget(self.save_button)
        root.addLayout(header)
        self.notice = label("", "labsSetupError")
        self.notice.hide()
        root.addWidget(self.notice)
        self.pages = {}
        for stage, build in ((-1, self._overview), (0, self._idea), (1, self._plan), (2, self._experiment), (3, self._analysis)):
            page = QWidget()
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(12)
            build(box)
            self.pages[stage] = page
            page.hide()
            root.addWidget(page)
        root.addStretch()
        configure_labs_tool_scroll(self, body, "Project workspace")

    def _idea(self, box):
        brief = card(box, "Study brief")
        self.brief = label("")
        brief.addWidget(self.brief)
        actions(brief, button("Edit project details", lambda: self.materials(0), "pencil"))
        checks = card(box, "Is the idea worth pursuing?")
        checks.addWidget(label("Optional planning notes stay in this notebook. Revisit them after reading the papers.", "hint"))
        columns = QHBoxLayout()
        columns.setSpacing(16)
        for key, title, example in (
                ("novelty", "What might be new?", "What would this study add to the work you know?"),
                ("feasibility", "Is it feasible?", "What data, time or permissions would you need?")):
            column = QVBoxLayout()
            self._field(column, key, title, example, 84)
            columns.addLayout(column, 1)
        checks.addLayout(columns)
        discovery = card(box, "Literature search")
        discovery.addWidget(label("Find papers for this question. Review the search terms and indexes first, "
                                  "then choose which results to keep.", "hint"))
        self.find_papers = button("Find papers", self.open_paper_search, "search", True)
        actions(discovery, self.find_papers)
        work = card(box, "AI-assisted research")
        work.addWidget(label("You can work locally through the steps on the left. To run the AI workflow, "
                             "review your materials, permissions and limits first.", "hint"))
        actions(work, button("Configure AI run", lambda: self.win._show_labs_tool(self.win.labs_setup_scroll), "play"))

    def open_paper_search(self):
        from .idea_search_ui import PaperSearchDialog
        if self.search_dialog is not None:
            self.search_dialog.raise_()
            return
        if not self.linked or self.win._workspace_busy():
            self.win.statusBar().showMessage("Open a saved project and wait for active work to finish.", 8000)
            return
        if not self.flush():
            return
        try:
            dialog = PaperSearchDialog(self)
        except (ValueError, OSError, RuntimeError) as exc:
            self._error(exc)
            return
        self.search_dialog = dialog
        dialog.finished.connect(self._search_closed)
        dialog.open()

    def _search_closed(self):
        self.search_dialog.deleteLater()
        self.search_dialog = None

    def _overview(self, box):
        self.metrics = []
        strip = QFrame()
        strip.setObjectName("metricStrip")
        row = QHBoxLayout(strip)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(14)
        for name, hint in (
            ("Materials", "Files in the saved project"),
            ("Linked runs", "All study runs, including earlier inputs"),
            ("Observations", "Validated input snapshot, or a dash when no snapshot is loaded"),
            ("Open issues", "Unresolved review issues from the project index"),
        ):
            if self.metrics:
                rule = QFrame()
                rule.setObjectName("metricDivider")
                rule.setFixedWidth(1)
                row.addWidget(rule)
            cell = QVBoxLayout()
            cell.setSpacing(3)
            caption = label(name, "hint")
            caption.setToolTip(hint)
            cell.addWidget(caption)
            value = label("", "metricValue")
            value.setToolTip(hint)
            cell.addWidget(value)
            self.metrics.append(value)
            row.addLayout(cell, 1)
        box.addWidget(strip)
        route = card(box, "Next step")
        self.recommendation = label("")
        route.addWidget(self.recommendation)
        self.resume = button("Continue", self._continue, "play", True)
        actions(route, self.resume, button("Find papers", self.open_paper_search, "search"),
                button("Configure AI run", lambda: self.win._show_labs_tool(self.win.labs_setup_scroll), "settings-2"))
        lower = QHBoxLayout()
        lower.setSpacing(12)
        journal = card(lower, "Recent activity")
        self.events = QListWidget()
        self.events.setObjectName("studyEvents")
        self.events.setAccessibleName("Project activity")
        self.events.setFixedHeight(135)
        journal.addWidget(self.events)
        usage = card(lower, "Latest run")
        self.run_state = label("", "menuName")
        usage.addWidget(self.run_state)
        self.budget = label("", "hint")
        usage.addWidget(self.budget)
        usage.addStretch()
        actions(usage, button("Run history", self.open_runs, "refresh-cw"))
        box.addLayout(lower)

    def _limits(self):
        self.win._show_labs_tool(self.win.labs_setup_scroll)
        setup = self.win.labs_setup
        if not setup.limits_toggle.isChecked():
            setup.limits_toggle.click()
        self.win.labs_setup_scroll.ensureWidgetVisible(setup.requests)

    def _field(self, layout, key, title, example, height=68):
        layout.addWidget(label(title, "menuName"))
        field = QPlainTextEdit()
        field.setAccessibleName(title)
        field.setPlaceholderText(example)
        field.setFixedHeight(height)
        field.setObjectName("deskEdit")
        field.textChanged.connect(self._edited)
        self.fields[key] = field
        layout.addWidget(field)

    def _plan(self, box):
        columns = QHBoxLayout()
        columns.setSpacing(16)
        main, side = QVBoxLayout(), QVBoxLayout()
        columns.addLayout(main, 3)
        columns.addLayout(side, 2)
        box.addLayout(columns)
        plan = card(main, "Define your approach")
        self.idea_context = label("", "hint")
        plan.addWidget(self.idea_context)
        self._field(plan, "gap", "Research gap", "What have the papers left unanswered? Cite the relevant sources.")
        self._field(plan, "hypothesis", "Objective or hypothesis", "What would support or contradict your idea?")
        self._field(plan, "method", "Method", "Describe your procedure and the data you will use.", 83)
        self._field(plan, "design", "Study design", "Specify baselines, controls, repetitions and stopping rules.")
        self._field(plan, "metrics", "Measures and criteria", "What would answer the question? Include units.")
        main.addStretch()
        sources = card(side, "Reading list")
        self.source_summary = label("", "hint")
        sources.addWidget(self.source_summary)
        for text, cb, symbol in (
                ("Add sources", lambda: self.materials(1), "plus"),
                ("Project library", self.library, "book-open"),
                ("Find papers", self.open_paper_search, "search"),
                ("Read a PDF", self.read_pdf, "folder-open")):
            link = button(text, cb, symbol)
            link.setObjectName("projectLink")
            sources.addWidget(link)
        self.synthesize = button("Draft related work", self.open_project_pilot, "pencil")
        self.synthesize.setObjectName("projectLink")
        self.synthesize.setToolTip("Compare selected references locally or with AI. Review a separate draft before merging.")
        sources.addWidget(self.synthesize)
        notes = card(side, "Notes")
        self._field(notes, "notes", "Included in the first local draft", "Record the citation, page and claim.", 92)
        side.addStretch()

    def _experiment(self, box):
        tools = QHBoxLayout()
        self.protocol = label("", "hint")
        self.protocol.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self.protocol, 1)
        tools.addWidget(button("Saved runs", self.open_runs, "refresh-cw"))
        tools.addWidget(button("Add results", lambda: self.materials(1), "plus"))
        tools.addWidget(button("Experiment tools", self.win._labs_show_experiments, "settings-2", True))
        box.addLayout(tools)
        journal = QHBoxLayout()
        journal.setSpacing(24)
        box.addLayout(journal)
        history = card(journal, "Experiment journal")
        self.journal_empty = label("Add measurements or a linked run to see results here.", "hint")
        history.addWidget(self.journal_empty)
        filters = QHBoxLayout()
        self.run_query = search_field("Search by run or review status")
        self.run_query.textChanged.connect(self._filter_history)
        filters.addWidget(self.run_query, 1)
        self.run_scope = FilterBox()
        self.run_scope.setAccessibleName("Run history filter")
        self.run_scope.addItems(["All runs", "Current inputs", "Needs attention", "With a report"])
        self.run_scope.currentIndexChanged.connect(self._filter_history)
        filters.addWidget(self.run_scope)
        history.addLayout(filters)
        self.history = data_grid("Compare linked runs", ["Run", "Execution", "Review", "Requests", "Tokens"])
        self.history.setFixedHeight(225)
        self.history.setColumnHidden(3, True)
        self.history.setColumnHidden(4, True)
        self.history.setColumnCount(6)
        self.history.headerItem().setText(5, "Recorded")
        self.history.setColumnHidden(5, True)
        self.history.setItemDelegateForColumn(0, JournalDelegate(self.history))
        self.history.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.history.header().resizeSection(0, 178)
        self.run_info = label("", "hint")
        self.history.currentItemChanged.connect(self._run_detail)
        self.history.itemActivated.connect(lambda *_: self._open_run())
        history.addWidget(self.history)
        inspect = card(journal, "Run details")
        inspect.parentWidget().setObjectName("journalDetail")
        journal.setStretch(0, 2)
        journal.setStretch(1, 1)
        inspect.addWidget(self.run_info)
        self._field(inspect, "experiment_notes", "Experiment notes", "Record changes or problems across runs.", 75)
        inspect.addStretch()
        self.open_run = button("Open selected run", self._open_run)
        inspect.addWidget(self.open_run)
        actions(history, button("Refresh", lambda: self.go(2), "refresh-cw"))
        history.addStretch()


    def _analysis(self, box):
        data = card(box, "Observations")
        self.summary = label("", "hint")
        data.addWidget(self.summary)
        self.add_or_validate_data = button("Add or validate data", lambda: self.materials(1), "plus")
        actions(data, self.add_or_validate_data,
                button("Review observations", lambda: self.materials(2), "check"),
                button("Sharing", lambda: self.materials(3), "settings-2"))
        self.groups = FilterBox()
        self.groups.setAccessibleName("Metric, unit and observation group")
        self.groups.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.groups.currentIndexChanged.connect(self._populate_trials)
        self.filters = QWidget()
        self.filters.setObjectName("gridTools")
        filters = QHBoxLayout(self.filters)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.addWidget(self.groups, 3)
        self.obs_query = search_field("Method, run or ID")
        self.obs_query.textChanged.connect(self._filter_trials)
        filters.addWidget(self.obs_query, 2)
        self.obs_scope = FilterBox()
        self.obs_scope.setAccessibleName("Filter observation status")
        self.obs_scope.addItems(["All trials", "Successful", "Failed or excluded", "Approved", "Not approved"])
        self.obs_scope.currentIndexChanged.connect(self._filter_trials)
        filters.addWidget(self.obs_scope)
        data.addWidget(self.filters)
        self.matrix_mode = button("Show trial list", self._filter_trials)
        self.matrix_mode.setCheckable(True)
        filters.addWidget(self.matrix_mode)
        self.matrix = data_grid("Trial matrix", ["Method"])
        self.matrix.setObjectName("trialMatrix")
        self.matrix.setItemDelegate(TrialDelegate(self.matrix))
        self.matrix.header().setDefaultAlignment(Qt.AlignCenter)
        self.matrix.setSortingEnabled(False)
        self.matrix.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.matrix.itemSelectionChanged.connect(self._matrix_detail)
        data.addWidget(self.matrix)
        self.table = data_grid("Measurements", ["Method", "Value", "Run", "Trial ID", "Status", "Approval"])
        self.table.currentItemChanged.connect(self._detail)
        self.table.setFixedHeight(139)
        data.addWidget(self.table)
        self.detail = label("", "observationDetail")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.setMinimumHeight(40)
        data.addWidget(self.detail)
        self.stats_hint = label("", "hint")
        data.addWidget(self.stats_hint)
        self.statistics = data_grid("Approved observations in the current view",
                                    ["Method", "Conditions", "Success", "Failed", "Excluded", "Min", "Median", "Max"])
        self.statistics.setSortingEnabled(False)
        self.statistics.header().setMinimumSectionSize(72)
        self.statistics.header().setSectionResizeMode(1, QHeaderView.Interactive)
        self.statistics.header().resizeSection(1, 160)
        self.statistics.setMinimumHeight(0)
        data.addWidget(self.statistics)
        notes = card(box, "Interpretation")
        self.transfer_table = button("Add approved table to notes", self._add_table, "plus")
        notes.addWidget(self.transfer_table)
        self.propose_table = button("Compare approved table in Writing", self._propose_table, "pencil")
        self.propose_table.setToolTip("Add or refresh the verified results table in a new version of the current draft.")
        notes.addWidget(self.propose_table)
        self.write_from_results = button("Configure AI writing from results", self._writing_phase, "pencil")
        notes.addWidget(self.write_from_results)
        self.write_from_results.hide()
        self._field(notes, "interpretation", "Findings and limitations",
                    "What do these observations show? Record failures, uncertainty and confounders.", 86)

    @property
    def linked(self):
        return bool(self.panel.project and self.panel.use_project.isChecked()
                    and self.panel.base == self.win.workspace_panel.base)

    @property
    def literature(self):
        return (self.linked and self.panel.project["mode"] == P.MODES[0]
                and self.panel.project.get("study_intent") != "empirical")

    def _writing_phase(self):
        presenter = self.win.labs_presenter
        if self.panel.project["mode"] == P.MODES[1]:
            self.win._show_labs_tool(self.win.labs_setup_scroll)
        else:
            presenter.request_empirical_phase(P.MODES[1])

    def new(self, route=0, *, copy_question=False, chosen=False):
        if self.win._workspace_busy():
            self.win.statusBar().showMessage("Finish or stop the active run before creating a project.", 6000)
            return
        question = self.win.txt_question.toPlainText() if copy_question and not self.linked else ""
        dialog = NewStudy(self.win, question, route, chosen=chosen)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def install_navigation(self, layout):
        self.footer = QFrame()
        self.footer.setObjectName("studyFooter")
        row = QHBoxLayout(self.footer)
        row.setContentsMargins(8, 5, 8, 5)
        self.previous = button("Back", lambda: self.go(self.back_stage))
        self.aid = button("Assistant", self.assistant, "message-square")
        self.forward = button("Next", lambda: self.go(self.next_stage), primary=True)
        self.guidance = label("", "hint")
        self.guidance.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.previous)
        row.addWidget(self.guidance, 1)
        row.addWidget(self.aid)
        row.addWidget(self.forward)
        layout.addWidget(self.footer)
        self.footer.hide()
        self.win.labs_studio_panel.tabs.tabBar().hide()
        self.win.labs_studio_panel.lbl_ws.hide()
        self.win.labs_studio_panel.prepare_project_draft = self.prepare_project_draft
        self.win.labs_studio_panel.pilotContextChanged.connect(self.win._sync_studio_shortcuts)

    def project_changed(self, *_):
        if self.search_dialog is not None:
            self.search_dialog.reject()
        self.flush()
        studio = self.win.labs_studio_panel
        if studio.pilot_project and not self._matches_pilot(studio):
            studio.reset_pilot()
        # A hidden page must not expose another project's notes after a workspace switch.
        if self.win.labs_tools.currentWidget() is self:
            self.win._show_labs_tool(self.win.labs_setup_scroll)
        self.win._sync_studio_shortcuts()

    def _matches_pilot(self, studio):
        return bool(self.linked and studio.base == self.panel.base and
                    studio.pilot_project == {"path": self.panel.relative, "sha256": P.sha(self.panel.project)})

    def open_project_pilot(self):
        if not self.flush():
            return
        try:
            self._bind()
            studio = self.win.labs_studio_panel
            studio.set_workspace(self.book.base)
            studio.start_project_pilot({"path": self.panel.relative, "sha256": P.sha(self.panel.project)},
                                       self.panel.project)
            self.win._open_labs_studio_tab(3)
        except (OSError, ValueError, RuntimeError) as exc:
            self._error(exc)

    def prepare_project_draft(self, target):
        """Only create or open the destination after the explicit proposal action."""
        studio = self.win.labs_studio_panel
        if not self._matches_pilot(studio):
            raise ValueError("Reopen this pilot's project before proposing changes.")
        if not self.flush():
            raise ValueError("Save the project notes before opening Writing.")
        self._bind()
        if self.book.outline != target:
            raise ValueError("The destination draft belongs to another project.")
        if studio.w_proposed_text.toPlainText() or studio.w_reason.text().strip() or studio._active_proposal:
            raise ValueError("Finish the open edit in Writing before proposing a section.")
        self._manuscript(4)
        if studio.w_ms_path.text() != target or not studio._draft_store:
            raise ValueError("Could not open the project draft. Check Writing.")

    def sync_navigation(self):
        win = self.win
        page = win.labs_tools.currentWidget()
        in_tools = win.labs_work_area.currentWidget() is win.labs_tools_host
        self.active_key = None
        stage = None
        title = win.lbl_labs_tool_page.text()
        project = self.panel.project["project_id"] if self.linked else ""
        if not in_tools:
            title = ("Run progress", "Run report", "Run artifacts", "Draft checks")[win.crew_tabs.currentIndex()]
        elif page is win.study_home:
            self.active_key = "home"
            title = "Home"
        elif page is win.labs_projects_panel:
            self.active_key = "projects"
            title = "Projects & Library"
        elif page is win.labs_runs_page:
            self.active_key = "runs"
            title = "Saved runs"
        elif page is win.workspace_panel:
            self.active_key = "files"
            title = "Workspace files"
        elif page is self:
            stage = self.stage
            title = STAGES[stage] if stage >= 0 else "Overview"
        elif page is self.panel:
            stage = 3 if self.panel.steps.currentIndex() >= 2 else (0 if self.panel.steps.currentIndex() == 0 else 1)
            if self.panel.steps.currentIndex() == 1 and self.stage in (2, 3):
                stage = self.stage
            title = "Data & permissions"
        elif page is win.labs_setup_scroll:
            title = "Configure AI run"
            if self.linked:
                stage = 0
        elif page is win.labs_studio_panel:
            index = page.tabs.currentIndex()
            stage = {0: 5, 1: 4}.get(index)
            title = ("Review & Export", "Writing", "Selective rerun", "Agent pilot")[index]
            if index == 3 and self._matches_pilot(page):
                stage, title = 1, "Related work"
        elif page is win.labs_utility_stack and win.labs_utility_stack.currentWidget() is win.labs_utility_pages["experiments"][0]:
            stage = 2
            title = "Experiment tools"
        if page is win.labs_studio_panel and stage in (4, 5) and self.linked:
            studio = win.labs_studio_panel
            field = studio.rev_ms_path if stage == 5 else studio.w_ms_path
            if (not self.book or self.book.base != self.panel.base or
                    self.book.key != P.sha([self.panel.relative, project]) or field.text().strip() != self.book.outline):
                stage = None
        if stage is not None and self.linked:
            self.active_key = ("idea", "research", "experiment", "analysis", "writer", "reviewer")[stage] if stage >= 0 else "overview"
            title = f"{project[:24]}    /    {title}"
        win.project_jump.setVisible(self.linked and getattr(win, "_sidebar_mode", "expanded") != "expanded")
        win._sync_project_rail(stage)
        win.study_path.setText(title)
        win.study_path.setToolTip(title)
        visible = self.linked and stage is not None and in_tools
        self.footer.setVisible(visible)
        if not visible:
            return
        self.view_stage = stage
        self.back_stage = 1 if stage == 4 and self.literature else max(-1, stage - 1)
        self.next_stage = 4 if stage == 1 and self.literature else (stage + 1 if stage < 5 else -1)
        if page is self.panel:
            self.next_stage = stage
        if page is win.labs_setup_scroll:
            self.next_stage = -1
        self.previous.setVisible(stage > 0 and page is not self.panel)
        self.forward.setVisible(stage != -1)
        prefix = "Return to " if page is self.panel else "Next · "
        self.forward.setText((prefix + STAGES[self.next_stage].replace("&", "&&")) if self.next_stage >= 0 else "Overview")
        hints = ("Check feasibility and find prior work.", "Identify the gap and plan your study.",
                 "Attach the measurements to your project.", "Check results. Writing creates a local outline.",
                 "Compare, accept and recheck your edits.", "Export your selected draft from Writing.")
        hint = "Use Next step to continue or choose a project step." if stage == -1 else hints[stage]
        if page is self.panel:
            hint = "Save your changes before returning to the project."
        elif stage == 3 and getattr(self, "has_outline", False):
            hint = "Writing will reopen the existing draft. New notes stay separate."
        elif stage == 1 and self.literature:
            hint = "Literature review skips experiments. Writing opens your local draft."
        if page is win.labs_studio_panel:
            hint = "Export a draft or approve a local copy in Export draft." if stage == 5 else "Save your edit before checking the latest version."
            if stage == 1:
                hint = "Review the evidence before proposing a section in Writing."
                self.previous.setVisible(False)
                self.next_stage = 1
                self.forward.setText("Return to Research plan")
        if page is win.labs_setup_scroll:
            hint = "Starting an AI run requires a separate confirmation."
        # Provide step guidance on demand without repeating the active page.
        self.forward.setToolTip(hint)
        self.guidance.setText(hint if page is self.panel or page is win.labs_setup_scroll else "")

    def assistant(self):
        from PySide6.QtWidgets import QCheckBox
        prompts = ("Clarify this question and identify the main assumptions.",
                   "Propose a method, evidence criteria and limitations.",
                   "Suggest controls, repeat trials and measurements.",
                   "What checks would distinguish signal from noise? Do not invent data.",
                   "Suggest an outline separating observations from interpretations.",
                   "Suggest review checks for claims, citations and uncertainty.")
        dialog = QDialog(self.win)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle("Project assistant")
        dialog.resize(510, 350)
        box = QVBoxLayout(dialog)
        box.addWidget(label("Prepare a question for AI Chat", "deskHeading"))
        box.addWidget(label("Edit the message first. No files or notes are attached. You decide when to send in AI Chat.", "hint"))
        field = QPlainTextEdit()
        field.setAccessibleName("Message preview")
        field.setPlainText(prompts[max(0, self.view_stage)])
        box.addWidget(field)
        include = QCheckBox("Include project question")
        box.addWidget(include)
        question = self.panel.project["question"]
        shown = QPlainTextEdit()
        shown.setPlainText(question)
        shown.setReadOnly(True)
        shown.setMaximumHeight(96)
        shown.hide()
        include.toggled.connect(shown.setVisible)
        box.addWidget(shown)

        def transfer():
            message = field.toPlainText().strip()
            if not message:
                return
            if include.isChecked():
                message += "\n\n" + question
            dialog.accept()
            self.win._set_page("ai")
            chat = self.win.txt_chat
            original = chat.toPlainText()
            chat.setPlainText(original + ("\n\n" if original else "") + message)
            chat.setFocus()
        actions(box, button("Open in AI Chat", transfer, "message-square", True), button("Cancel", dialog.reject))
        dialog.open()


    def _edited(self):
        self.dirty = True
        self.save_state.setText("Unsaved changes")
        self.timer.start()

    def _error(self, exc):
        self.notice.setText(str(exc))
        self.notice.show()
        self.win.statusBar().showMessage(str(exc), 10000)

    def flush(self, event="", *, table_digest=None):
        self.timer.stop()
        if not self.book or not (self.dirty or event):
            return True
        fields = {k: widget.toPlainText() for k, widget in self.fields.items()}
        try:
            stage = self.stage if self.stage >= 0 else self.book.state.get("stage", 0)
            self.book.save(fields, event or ("Analysis notes saved" if stage == 3 else "Research plan updated"),
                           stage, table_digest=table_digest)
        except (OSError, ValueError, RuntimeError) as exc:
            self._error(exc)
            self.save_state.setText("Not saved")
            return False
        self.dirty = False
        self.save_state.setText("Saved locally")
        self.notice.hide()
        return True

    def _bind(self):
        panel = self.panel
        if not self.linked:
            raise ValueError("Open a saved project before continuing.")
        if P.load_project(panel.base, panel.relative) != panel.project:
            raise ValueError("This project changed on disk. Reload it in Materials.")
        key = P.sha([panel.relative, panel.project["project_id"]])
        if self.book and self.book.base == panel.base and self.book.key == key:
            return
        self.book = Notebook(panel.base, panel.relative, panel.project)
        for k, field in self.fields.items():
            field.blockSignals(True)
            field.setPlainText(self.book.state.get(k, ""))
            field.blockSignals(False)
        self.save_state.setText("Local notebook")
        self.runs.clear()
        self.run_query.clear()
        self.run_scope.setCurrentIndex(0)
        self.obs_query.clear()
        self.obs_scope.setCurrentIndex(0)

    def go(self, stage):
        """Only navigate. Starting a model, running code or approving data is always explicit."""
        win = self.win
        if getattr(win, "_active_page", None) != "crew":
            win._set_page("crew")
        if not self.flush():
            return
        if stage == 0 and not self.linked:
            self.new(0, copy_question=True)
            return
        if not self.linked:
            if stage == -1:
                win._show_labs_tool(win.labs_projects_panel)
            elif stage in (4, 5):
                win._open_labs_studio_tab(5 - stage)
            else:
                self.new(2 if stage == 3 else 0, copy_question=True)
            return
        self.notice.hide()
        try:
            self._bind()
            self.stage = stage
            self.has_outline = P.unlinked(self.book.base, self.book.outline).exists()
            if stage in (4, 5):
                self._manuscript(stage)
                return
            self.question.setText(self.panel.project["question"][:220])
            self.question.setToolTip(self.panel.project["question"])
            for key, page in self.pages.items():
                page.setVisible(key == stage)
            self.save_button.setVisible(stage in (0, 1, 2, 3))
            self.save_state.setVisible(stage in (0, 1, 2, 3))
            if stage in (-1, 2):
                self._read_runs()
            if stage == 1:
                self.fields["design"].setPlaceholderText(
                    "How will you select, exclude and compare studies?" if self.literature else
                    "Specify baselines, controls, repetitions and stopping rules.")
                self._show_context(self.idea_context, (("Idea", "novelty"), ("Feasibility", "feasibility")))
                count = len(self.panel.project["materials"])
                self.source_summary.setText(("1 material in this project" if count == 1 else f"{count} materials in this project")
                                            if count else "Add your first source or search for papers.")
            if stage == 0:
                self.brief.setText("Literature review  ·  Gather and compare published evidence, then write your synthesis."
                                   if self.literature else "Empirical study  ·  Define a method, collect observations and report results.")
            if stage == -1:
                self._overview_data()
            elif stage == 2:
                self._run_data()
            elif stage == 3:
                self._observations()
                self.write_from_results.setVisible(self.panel.project.get("study_intent") == "empirical")
            win._show_labs_tool(self)
            self.verticalScrollBar().setValue(0)
            if stage >= 0 and self.book.state.get("stage") != stage:
                self.flush("Opened " + STAGES[stage])
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            if self.win.labs_tools.currentWidget() is self:
                self.win._show_labs_tool(self.win.labs_setup_scroll)
                self.win.labs_setup.show_error(str(exc))
            self._error(exc)

    def _read_runs(self):
        self.runs = []
        disc = RW.discover_projects(self.book.base)
        pid = self.panel.project["project_id"]
        project = next((p for p in disc.projects if p.project_id == pid and
                        p.relative_path == self.panel.relative), None)
        if not project or pid in disc.duplicate_project_ids:
            raise ValueError("Could not match a unique project. Check the project IDs in Projects.")
        linked, _ = RW.link_workspace_runs(self.book.base, disc)
        self.runs = [r.to_dict() for r in linked.get(pid, ())]
        self.draft = RW.project_draft_summary(self.book.base, project)
        self.issues = self.runs[0]["open_issues"] if self.runs else 0

    def _overview_data(self):
        values = (len(self.panel.project["materials"]), len(self.runs),
                  len(self.panel.registry["observations"]) if self.panel.registry else "—", self.issues)
        for metric, value in zip(self.metrics, values):
            metric.setText(str(value))
        self.events.clear()
        imported_results = (self.panel.project["mode"] == P.MODES[1]
                            and self.panel.project.get("study_intent") != "empirical")
        default_event = ("No saved notes yet. Start with the existing results." if imported_results else
                         "No saved notes yet. Start with the research plan.")
        self.events.addItems(self.book.state["events"] or [default_event])
        run = next((r for r in self.runs if r["project_matches_current"]), None)
        self.run_state.setText("No run for the current inputs")
        self.budget.setText("Check request and length limits before starting an AI run.")
        if run:
            usage = "partial" if not run["usage_complete"] else "recorded"
            self.run_state.setText(f"{run['execution_status'].replace('_',' ').capitalize()}  ·  "
                                   f"{run['readiness_state'].replace('_',' ')}")
            tokens = run["actual_tokens"]
            attempts = run["confirmed_http_attempts"]
            self.budget.setText(f"{run['run_id']}\n{attempts if attempts is not None else '—'} requests   ·   "
                                f"{tokens if tokens is not None else '—'} tokens  ({usage})")
        pending = [r for r in self.runs if r["pending_gates"] or r["resumable"]]
        if pending:
            action = ("View saved runs", "Review the pending approvals or select a run to resume.", self.open_runs)
        elif run and run["has_report"]:
            action = ("Open report", "Inspect the latest run report and check its evidence before exporting.",
                      lambda: self.win._labs_open_run_path(str(P.unlinked(self.book.base, run["rel_dir"]))))
        elif P.unlinked(self.book.base, self.book.outline).is_file():
            version = self.draft.get("version_id", "")
            action = ("Continue writing", self.draft.get("error") or f"Local draft {version} · Check edits before export.",
                      lambda: self.go(4))
        elif imported_results and not self.panel.project["materials"]:
            action = ("Add results", "Add measurements, methods or experiment logs. Validate the inputs before writing.",
                      lambda: self.materials(1))
        elif imported_results and not self.panel.registry:
            action = ("Validate results", "Review the attached materials and validate inputs before writing.",
                      lambda: self.materials(1))
        elif not self.fields["method"].toPlainText().strip():
            action = ("Plan research", "Describe the method and what would count as evidence.", lambda: self.go(1))
        elif not self.literature and not self.panel.registry:
            action = ("Prepare results", "Run an experiment or attach results, then validate the materials.", lambda: self.go(2))
        elif not self.literature and not self._approved():
            action = ("Analyse results", "Inspect the observations before choosing which to approve.", lambda: self.go(3))
        else:
            action = ("Start writing", "Create a local outline or configure an AI run on the Idea page.", lambda: self.go(4))
        self.resume.setText(action[0])
        self.recommendation.setText(action[1])
        self.next_action = action[2]

    def _continue(self):
        self.next_action()

    def _show_context(self, widget, fields, fallback=""):
        lines = [f"{title} · {value}" for title, key in fields
                 if (value := self.fields[key].toPlainText().strip())]
        compact = [" ".join(line.split()) for line in lines]
        widget.setText("\n".join(line[:90] + ("…" if len(line) > 90 else "") for line in compact) or fallback)
        widget.setToolTip("\n".join(lines))
        widget.setVisible(bool(lines or fallback))

    def _run_data(self):
        self._show_context(self.protocol, (("Method", "method"), ("Design", "design"), ("Criteria", "metrics")),
                           "Set your method in Research plan.")
        self.journal_empty.setVisible(not self.runs)
        self.journal_empty.setText("No linked runs yet. Open Analysis to inspect imported measurements.")
        self.history.clear()
        self.history.setSortingEnabled(False)
        for run in self.runs:
            text = run["run_id"] + ("" if run["project_matches_current"] else " · earlier inputs")
            token = run["actual_tokens"]
            requests = run["confirmed_http_attempts"]
            item = DataRow([text, run["execution_status"].replace("_", " ").capitalize(),
                run["readiness_state"].replace("_", " ").capitalize(),
                "—" if requests is None else str(requests),
                "—" if token is None else f"{token:,}" + ("" if run["usage_complete"] else "*")],
                {3: requests if requests is not None else -1, 4: token if token is not None else -1})
            stamp = str(run.get("ts") or "").replace("T", " ")
            item.setText(5, stamp[:16] or "—")
            item.setToolTip(5, stamp)
            item.setIcon(0, icon("check" if run["execution_status"] == "complete" else "refresh-cw", "accent"))
            item.setData(0, Qt.UserRole, run["rel_dir"])
            item.setData(1, Qt.UserRole, run)
            self.history.addTopLevelItem(item)
        self.history.setSortingEnabled(True)
        self._filter_history()

    def _run_detail(self, item):
        if item:
            run = item.data(1, Qt.UserRole)
            gate = ", ".join(run["pending_gates"])
            state = "Waiting for " + gate if gate else f"{run['open_issues']} open issues"
            usage = "Recorded usage" if run["usage_complete"] else "Partial usage"
            if run["actual_tokens"] is not None and not run["usage_complete"]:
                usage = "* Partial usage"
            self.run_info.setText(
                f"{run['run_id']}\n{item.text(5)}\n\n{item.text(1)} · {item.text(2)}\n{state}\n\n"
                f"{usage}\n{item.text(3)} requests · {item.text(4)} tokens")

    def _filter_history(self):
        needle = self.run_query.text().strip().casefold()
        scope = self.run_scope.currentIndex()

        def match(item):
            run = item.data(1, Qt.UserRole)
            needs_review = bool(run["pending_gates"] or run["open_issues"] or run["resumable"]
                                or run["readiness_state"] == "needs_review")
            return ((True, run["project_matches_current"], needs_review, run["has_report"])[scope]
                    and needle in " ".join(item.text(i) for i in range(3)).casefold())

        count = filter_grid(self.history, match)
        self.open_run.setVisible(bool(count))
        self.history.setVisible(bool(count))
        self.run_query.setVisible(bool(self.runs))
        self.run_scope.setVisible(bool(self.runs))
        if not count:
            self.run_info.setText("No matches. Clear your search or select All runs." if self.runs else
                                  "No linked runs yet. Run history appears here after you start a study.")
        else:
            self._run_detail(self.history.currentItem())

    def _open_run(self):
        item = self.history.currentItem()
        if item and item.data(0, Qt.UserRole):
            try:
                self.win._labs_open_run_path(str(P.unlinked(self.book.base, item.data(0, Qt.UserRole))))
            except OSError as exc:
                self._error(exc)

    def _approved(self):
        from . import material_review
        self.approval_warning = ""
        if self.panel.registry and self.panel.inventory:
            try:
                approval = P.load_approval(self.panel.base, self.panel.relative, self.panel.project, self.panel.inventory)
                if approval is None:
                    return set()
                review = material_review.load_review(self.panel.base, self.panel.relative, self.panel.project)
                if not review or review[1:] != (self.panel.inventory, self.panel.registry):
                    raise ValueError("Validation changed.")
                R.verify_approval(self.panel.registry, approval, self.panel.inventory["sha256"])
                return set(approval["selected_ids"])
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                self.approval_warning = "Approval could not be verified. Validate the materials and review the observations again."
        return set()

    def _observations(self):
        registry = self.panel.registry or {}
        rows = registry.get("observations", [])
        self.approved = self._approved()
        self.transfer_table.setVisible(bool(self.approved) and not self.has_outline)
        self.transfer_table.setText("Refresh approved table in notes" if self.book.state.get("copied_table_sha256")
                                    else "Add approved table to notes")
        self.propose_table.setVisible(bool(self.approved) and self.has_outline)
        self.groups.blockSignals(True)
        self.groups.clear()
        for key, group in grouped_trials(rows).items():
            experiment, dataset, split, metric, unit, aggregation = key
            caption = f"{metric} ({unit or 'no unit'})  ·  {dataset} / {split}  ·  {experiment}  ·  {aggregation}"
            self.groups.addItem(caption, group)
        self.groups.blockSignals(False)
        self.table.setVisible(bool(rows))
        self.filters.setVisible(bool(rows))
        self.detail.setVisible(bool(rows))
        if not rows:
            has_measurements = any(material["role"] == "measurements"
                                   for material in self.panel.project["materials"])
            if self.panel.registry is not None:
                self.add_or_validate_data.setText("Review materials")
                self.summary.setText("Validated inputs contain no observations. Check the file and mapping in Materials.")
            elif has_measurements:
                self.add_or_validate_data.setText("Validate saved materials")
                self.summary.setText("Saved measurement files are attached. Validate saved materials in Materials to inspect observations.")
            else:
                self.add_or_validate_data.setText("Add measurements")
                self.summary.setText("No measurement files attached. Add a measurement file and validate it in Materials.")
        else:
            self.add_or_validate_data.setText("Add or validate data")
            failed = sum(r["trial_status"] != "succeeded" for r in rows)
            self.summary.setText(f"Validated snapshot  ·  {len(rows)} observations  ·  {failed} failed or excluded"
                                 f"  ·  {len(self.approved)} approved  ·  {len(registry.get('issues', []))} findings")
        self._populate_trials()

    def _propose_table(self):
        from . import project_results
        studio = self.win.labs_studio_panel
        if not self.flush():
            return
        try:
            self._bind()
            if self.win._workspace_busy():
                raise ValueError("Finish the current task before opening Writing.")
            if studio.w_proposed_text.toPlainText() or studio.w_reason.text().strip() or studio._active_proposal:
                raise ValueError("Finish the open edit in Writing first.")
            if not P.unlinked(self.book.base, self.book.outline).is_file():
                raise ValueError("Reopen Analysis to refresh the draft location.")
            self._manuscript(4)
            if not studio._draft_store or studio.w_ms_path.text() != self.book.outline:
                raise ValueError("Open the matching project draft in Writing.")
            studio._check_origin()
            studio.compare_transfer(project_results.propose(studio._draft_store, self.panel.relative))
            studio.w_status.setText("Verified against the current approval. Accept to save a new version, then recheck.")
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            if self.win.labs_tools.currentWidget() is studio:
                studio.w_status.setText(f"Cannot transfer results · {exc}")
            else:
                self._error(exc)

    def _add_table(self):
        from . import project_results
        try:
            self._bind()
            table, _ = project_results.snapshot(self.book.base, self.panel.relative, self.book.outline)
            field = self.fields["interpretation"]
            notes = field.toPlainText()
            updated = project_results.update_notes(notes, table, self.book.state.get("copied_table_sha256"))
            if updated != notes:
                # A single undo in the editor restores the previous notes.
                cursor = field.textCursor()
                cursor.select(cursor.SelectionType.Document)
                cursor.insertText(updated)
            if self.flush("Copied approved observations to local notes", table_digest=P.sha(table.encode())):
                self.transfer_table.setText("Refresh approved table in notes")
            field.setFocus()
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            self._error(exc)

    def _populate_trials(self):
        self.table.clear()
        self.table.setSortingEnabled(False)
        rows = self.groups.currentData() or []
        if rows:
            self.groups.setToolTip(self.groups.currentText())
            self.table.headerItem().setText(1, "Value" + (f" ({rows[0]['unit']})" if rows[0].get("unit") else ""))
        for row in rows:
            val = row.get("value")
            numeric = Decimal(val) if val is not None else Decimal("-Infinity")
            item = DataRow([row["method"], str(val if val is not None else "—"), row["run_id"],
                            row["id"], row["trial_status"].capitalize(), "Approved" if row["id"] in self.approved else "Not approved"],
                           {1: numeric})
            item.setData(0, Qt.UserRole, row)
            self.table.addTopLevelItem(item)
        self.table.setSortingEnabled(True)
        self._filter_trials()

    def _filter_trials(self):
        needle = self.obs_query.text().strip().casefold()
        scope = self.obs_scope.currentIndex()

        def match(item):
            row = item.data(0, Qt.UserRole)
            success = row["trial_status"] == "succeeded"
            approved = row["id"] in self.approved
            return ((True, success, not success, approved, not approved)[scope]
                    and needle in " ".join((row["id"], row["method"], row["run_id"])).casefold())

        count = filter_grid(self.table, match)
        matrix = not self.matrix_mode.isChecked()
        self.matrix_mode.setText("Show trial list" if matrix else "Show matrix")
        self.table.setVisible(bool(count) and not matrix)
        self.matrix.setVisible(bool(count) and matrix)
        # Sorting the trial list must not reorder matrix columns.
        visible_ids = {self.table.topLevelItem(i).data(0, Qt.UserRole)["id"]
                       for i in range(self.table.topLevelItemCount())
                       if not self.table.topLevelItem(i).isHidden()}
        rows = [row for row in (self.groups.currentData() or []) if row["id"] in visible_ids]
        self._summarize_visible(rows)
        if matrix:
            self._fill_matrix(rows)
        self.table.setFixedHeight(42 + min(7, max(3, count)) * 38)
        if count:
            if matrix:
                self._matrix_detail()
            else:
                self._detail(self.table.currentItem())
        else:
            self.detail.setText("No matches. Clear the search or select All trials.")

    def _summarize_visible(self, rows):
        grid = self.statistics
        grid.clear()
        grid.hide()
        self.stats_hint.setVisible(bool(rows) or bool(self.approval_warning))
        if self.approval_warning:
            self.stats_hint.setText(self.approval_warning)
            return
        selected = self.approved.intersection(row["id"] for row in rows)
        if not selected:
            self.stats_hint.setText("No approved observations in this view. Review observations to include them in the summary.")
            return
        try:
            groups = study_statistics.summarize(rows, selected)
        except ValueError as exc:
            self.stats_hint.setText(f"Summary unavailable · {exc}")
            return
        unit = rows[0].get("unit") or "unit missing"
        self.stats_hint.setText(f"Approved in this view · {len(selected)} of {len(rows)} observations · {unit}. "
                                "Min, median and max use successful observations with matching reported conditions.")
        lookup = {row["id"]: row for row in rows}
        for group in groups:
            ids = group["observation_ids"]
            context = trial_context(lookup[ids[0]])
            values = [group["method"], context, str(group["count"]), str(group["failed"]), str(group["excluded"]),
                      group["minimum"] or "—", group["median"] or "—", group["maximum"] or "—"]
            item = QTreeWidgetItem(values)
            for column, value in enumerate(values):
                item.setToolTip(column, value)
            item.setToolTip(1, context + "\n" + ", ".join(ids))
            grid.addTopLevelItem(item)
        grid.setFixedHeight(46 + min(len(groups), 4) * 38)
        grid.show()

    def _fill_matrix(self, rows):
        self.matrix.clear()
        if not rows:
            return
        methods = {}
        values = []
        for index, row in enumerate(rows):
            try:
                key = study_statistics.comparison_key(row)
            except ValueError:
                # An invalid observation remains inspectable on its own.
                key = index
            methods.setdefault(key, []).append(row)
            if row["trial_status"] == "succeeded":
                values.append(Decimal(row["value"]))
        lo, hi = min(values, default=0), max(values, default=0)
        # Every tier retains a dark, readable numeric label.
        colors = ("#E4F3FF", "#C4E4FF", "#8BC8F8", "#56AAE7", "#126EB6", "#00559C")
        width = max(map(len, methods.values()))
        self.matrix.setColumnCount(width + 2)
        self.matrix.setHeaderLabels(["Method"] + [f"Slot {i+1}" for i in range(width)] + ["Median"])
        for column in range(1, width + 1):
            self.matrix.headerItem().setToolTip(
                column, "Position among visible trials for this method, not the trial ID."
            )
        self.matrix.header().setMinimumSectionSize(76)
        self.matrix.header().setDefaultSectionSize(92)
        self.matrix.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.matrix.header().resizeSection(0, 175)
        for trials in methods.values():
            item = QTreeWidgetItem([trials[0]["method"]])
            item.setToolTip(0, trials[0]["method"] + "\n" + trial_context(trials[0]))
            numbers = []
            for col, row in enumerate(trials, 1):
                item.setData(col, Qt.UserRole, row)
                item.setTextAlignment(col, Qt.AlignCenter)
                value = row["value"] if row["value"] is not None else row["trial_status"]
                item.setToolTip(col, f"Run {row['run_id']} / Trial {row['id']} / {value}")
                if row["trial_status"] != "succeeded":
                    item.setText(col, row["trial_status"].capitalize())
                    continue
                number = Decimal(row["value"])
                numbers.append(number)
                level = int(5 * (number-lo) / (hi-lo)) if lo != hi else 1
                item.setText(col, str(row["value"]))
                item.setBackground(col, QColor(colors[level]))
                item.setForeground(col, QColor("#FFFFFF" if level >= 4 else SLATE["strong"]))
            item.setText(width+1, study_statistics.exact_median(numbers) or "—")
            item.setTextAlignment(width+1, Qt.AlignCenter)
            self.matrix.addTopLevelItem(item)
        self.matrix.setFixedHeight(64 + 40 * min(7, len(methods)))
        self.matrix.setCurrentItem(self.matrix.topLevelItem(0), 1)

    def _matrix_detail(self):
        item = self.matrix.currentItem()
        if item:
            row = item.data(self.matrix.currentColumn(), Qt.UserRole)
            if row:
                self._show_measurement(row)
            else:
                self.detail.setText(item.toolTip(0) + "\nMedian uses successful visible trials, including unapproved ones.")

    def _detail(self, item):
        if item:
            self._show_measurement(item.data(0, Qt.UserRole))

    def _show_measurement(self, row):
        source = row["binding"]
        location = measurement_location(source["location"])
        approval = "Approved" if row["id"] in self.approved else "Not approved"
        val_txt = f"{row['value']} {row.get('unit') or ''}".strip() if row.get("value") is not None else row.get("trial_status", "")
        legend = row.get("reason") or "Scale: darker blue indicates a higher value."
        self.detail.setText(
            f"{row['method']}  ·  {val_txt}  ·  Run {row['run_id']}  ·  Trial {row['id']}  ·  {approval}\n"
            f"Source: {source['material_id']} ({location[:140]})  ·  {legend}"
        )

    def materials(self, index):
        self.flush()
        if index == 1:
            self.panel.import_role.setCurrentIndex(1 if self.stage == 1 else 0)
        self.panel.steps.setCurrentIndex(index)
        self.win._show_labs_tool(self.panel)

    def library(self):
        panel = self.win.labs_projects_panel
        panel.txt_filter.clear()
        panel._selected_project_id = self.panel.project["project_id"]
        self.win._show_labs_tool(panel)

    def open_runs(self):
        self.win._requested_study_filter = "project:" + self.panel.project["project_id"]
        self.win._show_labs_tool(self.win.labs_runs_page)

    def _manuscript(self, stage):
        from .manuscript_reviewer import load_manuscript_and_sources
        studio = self.win.labs_studio_panel
        base, relative = self.book.base, self.book.outline
        path = P.unlinked(base, relative)
        if not path.exists():
            if stage == 5:
                self.win._open_labs_studio_tab(0)
                studio.rev_ms_path.clear()
                studio.rev_sources_path.clear()
                studio.rev_status.setText("Choose the manuscript and evidence to check, or create a project draft in Writing.")
                return
            parts = ["# " + self.panel.project["question"]]
            for title, key in (("Introduction", "hypothesis"), ("Related work", "notes"), ("Research gap", "gap"),
                               ("Methods", "method"), ("Study design", "design"), ("Evaluation criteria", "metrics"),
                               ("Discussion", "interpretation")):
                value = self.fields[key].toPlainText().strip()
                if value or key not in ("gap", "design"):
                    parts.append("## " + title + "\n\n" + (value or "…"))
            parts.append("## Conclusion\n\n…")
            from . import project_results
            initial = "\n\n".join(parts) + "\n"
            project_results.verify_draft(base, relative, initial)
            with WS.metadata_update(base):
                if not path.exists():
                    WS.atomic_write(path, initial.encode("utf8"), base=base)
            self.has_outline = True
            self.flush("Created local outline from planning notes")
        text, _, _ = load_manuscript_and_sources(base, relative)
        self.win._show_labs_tool(studio)
        if stage == 4:
            studio.open_report_history(relative, text)
        else:
            studio.open_latest_review(relative)
        self.win._sync_studio_shortcuts()
        if stage != 4 or studio.w_ms_path.text() == relative:
            self.flush("Opened " + STAGES[stage])

    def read_pdf(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Read a local paper", str(self.book.base), "PDF (*.pdf)")
        if not path:
            return
        try:
            from PySide6.QtPdf import QPdfDocument
            from PySide6.QtPdfWidgets import QPdfView
        except ImportError:
            self._error("The Qt PDF reader is unavailable on this installation.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(Path(path).name)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.resize(820, 680)
        layout = QVBoxLayout(dialog)
        doc = QPdfDocument(dialog)
        if doc.load(path) != QPdfDocument.Error.None_:
            self._error("Could not open this PDF. Check that it is readable and unlocked.")
            dialog.deleteLater()
            return
        view = QPdfView(dialog)
        view.setDocument(doc)
        view.setPageMode(QPdfView.PageMode.MultiPage)
        view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        layout.addWidget(view)
        field = QLineEdit()
        field.setPlaceholderText("Note about the current page")
        layout.addWidget(field)

        def annotate():
            if field.text().strip():
                page = view.pageNavigator().currentPage() + 1
                self.fields["notes"].appendPlainText(f"{Path(path).name}, p. {page} — {field.text().strip()}")
                field.clear()
                self.flush("Saved a PDF page note")
        actions(layout, button("Add to literature notes", annotate, "plus", True), button("Close", dialog.accept))
        dialog.open()
