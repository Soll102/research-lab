"""Desktop workspace for the thirteen-step research workflow."""
from __future__ import annotations

import csv
from difflib import unified_diff
from html import escape
from pathlib import Path
import re
import sqlite3
import threading
import uuid
import weakref

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRect, Qt, QThread, Signal, QSize, QSignalBlocker
from PySide6.QtGui import QColor, QTextDocument
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QSplitter, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from . import workspace
from .loading_skeleton import use_animation
from .llm_router import LLMRouter, RouterConfig, RouterError
from .ui_design import SLATE
from .ui_icons import ClearButton, icon
from .workflow_engine import ResearchFlowEngine
from .workflow_import import ImportDialog, read_table
from .workflow_runtime import DesktopTransport, limits, settings_config
from .workflow_search import LiteratureSearch
from .workflow_v1 import (
    GATE_STEPS, PLAN_STEPS, STEP_METADATA, STEP_ORDER, StepId, StepStatus, WorkflowState,
    can_enter_step, compute_manuscript_hash, compute_plan_hash, new_workflow,
)

_LABELS = (
    "Idea", "Feasibility", "Literature", "Research gap",
    "Hypothesis", "Design", "Review plan", "Results",
    "Statistics", "Writing", "Peer review", "Sign-off", "Export",
)
_STATUS = {
    StepStatus.PENDING: "Pending", StepStatus.RUNNING: "Running",
    StepStatus.WAITING_APPROVAL: "Awaiting review", StepStatus.COMPLETED: "Complete",
    StepStatus.APPROVED: "Approved", StepStatus.REJECTED: "Changes requested",
    StepStatus.STALE: "Needs update", StepStatus.FAILED: "Interrupted",
}
_MODES = (
    ("Deep Survey", "book-open", "Literature synthesis"),
    ("Idea Spark", "star", "Novelty & gap analysis"),
    ("Method Design", "flask-conical", "Hypothesis & protocol"),
    ("Auto Analysis", "chart-no-axes-combined", "CSV statistical study"),
)
_USE_CASES = (
    (
        "Sparse Attention Latency Study",
        "Compare block-sparse and dense attention under matched memory budgets on long-context benchmarks.",
        "Machine Learning Systems",
        "Fixed sequence length 8k, latency and accuracy metrics",
        "Method Design",
    ),
    (
        "Federated Clinical Risk Model",
        "Propose a federated learning setup to evaluate predictive accuracy across heterogeneous hospital cohorts.",
        "Biomedical Informatics",
        "Preserve local privacy; report AUROC and 95% CI",
        "Deep Survey",
    ),
    (
        "Urban Canopy Thermal Effect",
        "Quantify street-level cooling differences between dense tree canopy and impervious pavement blocks.",
        "Environmental Science",
        "Two-group and multi-site statistical comparison",
        "Auto Analysis",
    ),
)


def _label(text, style="hint"):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(style)
    return label


def _button(text, action, primary=False, symbol=None):
    button = ClearButton(text)
    if symbol:
        button.setIcon(icon(symbol, "primary" if primary else "nav_ink"))
        button.setIconSize(QSize(16, 16))
    if primary:
        button.setObjectName("primary")
    button.clicked.connect(action)
    return button


def _field(key):
    return key.replace("_", " ").capitalize()


def _details(data):
    """Render untrusted fields as escaped text, never external HTML resources."""
    parts = []
    for key, value in data.items():
        if value in (None, "", [], {}) or key == "papers":
            continue
        if isinstance(value, list):
            value = "\n".join(f"•  {item}" for item in value)
        elif isinstance(value, dict):
            value = "\n".join(f"{k} — {v}" for k, v in value.items())
        parts.append(f"<p><b>{_field(key)}</b><br>{escape(str(value)).replace(chr(10), '<br>')}</p>")
    return "".join(parts)


class _LocalDocument(QTextDocument):
    def loadResource(self, kind, url):
        # Markdown from a model may contain file paths or remote image URLs.
        return None


class _UseCaseCard(QFrame):
    """Clickable starter template card inspired by Novix's Explore Use Cases grid."""

    def __init__(self, title, prompt, mode, on_pick, parent=None):
        super().__init__(parent)
        self.setObjectName("novixUseCaseCard")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setCursor(Qt.PointingHandCursor)
        self._on_pick = on_pick
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(6)
        head = _label(title, "novixCardTitle")
        head.setWordWrap(True)
        body = _label(prompt, "novixCardBody")
        body.setWordWrap(True)
        lay.addWidget(head)
        lay.addWidget(body, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        self.action = _button(f"{mode}  →", on_pick)
        self.action.setObjectName("novixCardLink")
        self.action.setToolTip(f"Load template: {title}")
        foot.addWidget(self.action)
        foot.addStretch(1)
        lay.addLayout(foot)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self._on_pick()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _WorkflowWorker(QThread):
    progress = Signal(object, str)

    def __init__(self, engine, state, parent):
        super().__init__(parent)
        self.engine = engine
        self.state = state
        self.error = ""

    def run(self):
        try:
            if self.state.current_step == StepId.S09_STATISTICS:
                self.state = self.engine.run_step(self.state, StepId.S09_STATISTICS)
            else:
                self.state = self.engine.run_until_pause(self.state)
        except Exception as exc:
            self.error = (str(exc) if isinstance(exc, RouterError)
                          else "Step interrupted. Check the inputs and connection, then retry.")
            try:
                self.state = self.engine.store.load_state(self.state.run_id) or self.state
            except (OSError, ValueError, sqlite3.Error):
                self.error = "Could not recover the last checkpoint. Reopen the study before continuing."


class _StepDelegate(QStyledItemDelegate):
    """Keep the label column still when a two-digit index becomes a status glyph."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        rect = opt.rect
        compact = opt.widget.compact
        selected = bool(opt.state & QStyle.State_Selected)
        dark = bool(getattr(opt.widget, "jenni_dark", False))
        badge = index.data(Qt.UserRole + 1)
        # Keep each step identifiable even when several are completed.
        if compact:
            badge = f"{index.row() + 1:02}"
        if dark:
            badge_color = "#FFFFFF" if selected else "#71717A"
            text_color = "#FFFFFF" if selected else "#A1A1AA"
        else:
            badge_color = SLATE["strong" if selected else "muted"]
            text_color = SLATE["strong" if selected else "secondary"]
        painter.setPen(QColor(badge_color))
        painter.drawText(rect if compact else QRect(rect.x() + 6, rect.y(), 24, rect.height()),
                         Qt.AlignCenter, badge)
        if not compact:
            painter.setPen(QColor(text_color))
            painter.drawText(rect.adjusted(36, 0, -4, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data())
        painter.restore()


class _StepList(QListWidget):
    """Keep the marker attached to the selected row, including during scrolling."""

    def __init__(self):
        super().__init__()
        self.setObjectName("workflowSteps")
        self.compact = False
        self.jenni_dark = False
        self.setItemDelegate(_StepDelegate(self))
        self._marker = QFrame(self.viewport())
        self._marker.setObjectName("workflowMarker")
        self._marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._marker.setFixedSize(3, 16)
        self._marker.hide()
        self._slide = QPropertyAnimation(self._marker, b"pos", self)
        self._slide.setDuration(155)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self.currentRowChanged.connect(lambda _: self._align_marker(animate=True))
        self.verticalScrollBar().valueChanged.connect(lambda _: self._align_marker())

    def _align_marker(self, animate=False):
        self._slide.stop()
        rect = self.visualItemRect(self.currentItem())
        if not rect.isValid() or not rect.intersects(self.viewport().rect()):
            self._marker.hide()
            return
        target = QPoint(1, rect.y() + (rect.height() - self._marker.height()) // 2)
        if animate and self._marker.isVisible() and use_animation(self):
            self._slide.setStartValue(self._marker.pos())
            self._slide.setEndValue(target)
            self._slide.start()
        else:
            self._marker.move(target)
        self._marker.show()

    def showEvent(self, event):
        super().showEvent(event)
        self._align_marker()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._align_marker()

    def hideEvent(self, event):
        self._slide.stop()
        super().hideEvent(event)


class WorkflowV1Widget(QWidget):
    stateChanged = Signal(object)
    darkModeChanged = Signal(bool)

    def __init__(self, *, store, run_root, workspace_id="default", workspace_base=None,
                 settings=None, router_config=None, transport=None, search_fn=None, parent=None):
        super().__init__(parent)
        self._store = store
        self._run_root = Path(run_root)
        self._workspace_id = workspace_id
        self._base = workspace_base
        self._router_config = router_config or RouterConfig()
        self._transport = transport
        self._search_fn = search_fn
        self._stop_event = threading.Event()
        self._worker = None
        self._closing = False
        self._drafts = {}
        self._build_ui(settings)
        rows = store.list_runs(workspace_id=workspace_id, limit=1)
        self.load_state(store.load_state(rows[0].run_id) if rows else self._blank())

    @property
    def busy(self):
        return self._worker is not None

    def _blank(self):
        requests, tokens = limits() if self._base else (self._router_config.max_requests, self._router_config.max_tokens)
        return new_workflow(run_id=f"wf-{uuid.uuid4().hex}", workspace_id=self._workspace_id,
                            title="Untitled study", max_requests=requests, max_tokens=tokens)

    def _build_ui(self, settings):
        self.setObjectName("workflow")
        self.setAttribute(Qt.WA_StyledBackground)
        self._jenni_dark = False
        self.setProperty("jenniDark", False)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Jenni-style slim top bar: study breadcrumb on left, minimal icon controls + Export + Assistant toggle on right
        top_bar = QFrame()
        top_bar.setObjectName("jenniTopBar")
        top = QHBoxLayout(top_bar)
        top.setContentsMargins(14, 7, 14, 7)
        top.setSpacing(6)
        self._study = _label("", "title")
        self._study.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top.addWidget(self._study, 1)
        self._new_btn = _button("New", self._new, symbol="plus")
        self._open_btn = _button("Open…", self._open, symbol="folder-open")
        self._delete_btn = _button("Delete", self._delete, symbol="trash-2")
        for button, title in ((self._new_btn, "New study"), (self._open_btn, "Open study"),
                              (self._delete_btn, "Delete study")):
            button.setToolTip(title)
            button.setAccessibleName(title)
            top.addWidget(button)
        self._dark_toggle = QToolButton()
        self._dark_toggle.setObjectName("stepToggle")
        self._dark_toggle.setCheckable(True)
        self._dark_toggle.setIcon(icon("moon", "nav_ink"))
        self._dark_toggle.setToolTip("Switch Studio Dark / Light mode")
        self._dark_toggle.setAccessibleName("Toggle studio dark mode")
        self._dark_toggle.toggled.connect(self._set_jenni_dark)
        top.addWidget(self._dark_toggle)
        self._export_jump_btn = QPushButton("Export")
        self._export_jump_btn.setObjectName("jenniExportBtn")
        self._export_jump_btn.setIcon(icon("download", "nav_ink"))
        self._export_jump_btn.setIconSize(QSize(14, 14))
        self._export_jump_btn.setToolTip("Jump to Step 13 Export")
        self._export_jump_btn.clicked.connect(lambda: self._step_list.setCurrentRow(len(STEP_ORDER) - 1))
        top.addWidget(self._export_jump_btn)
        self._assist_toggle = QToolButton()
        self._assist_toggle.setObjectName("stepToggle")
        self._assist_toggle.setCheckable(True)
        self._assist_toggle.setChecked(True)
        self._assist_toggle.setIcon(icon("message-square", "nav_ink"))
        self._assist_toggle.setToolTip("Show / hide Research Assistant pane")
        self._assist_toggle.setAccessibleName("Toggle assistant pane")
        top.addWidget(self._assist_toggle)
        root.addWidget(top_bar)

        split = QSplitter(Qt.Horizontal)
        split.setObjectName("workflowSplit")
        split.setChildrenCollapsible(False)
        left = QWidget()
        left.setObjectName("workflowRail")
        rail = QVBoxLayout(left)
        rail.setContentsMargins(8, 10, 6, 8)
        rail.setSpacing(4)
        rail_header = QHBoxLayout()
        rail_header.setContentsMargins(4, 0, 4, 4)
        self._progress = _label("", "sectionhead")
        rail_header.addWidget(self._progress, 1)
        self._step_toggle = QToolButton()
        self._step_toggle.setObjectName("stepToggle")
        self._step_toggle.setIcon(icon("panel-left-close"))
        self._step_toggle.setFocusPolicy(Qt.StrongFocus)
        self._step_toggle.setCheckable(True)
        self._step_toggle.setToolTip("Collapse steps")
        self._step_toggle.setAccessibleName("Collapse steps")
        rail_header.addWidget(self._step_toggle, 0, Qt.AlignCenter)
        rail.addLayout(rail_header)
        self._step_list = _StepList()
        self._step_list.setMinimumWidth(38)
        self._step_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._step_list.setAccessibleName("Research steps")
        self._step_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        for step in STEP_ORDER:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, step.value)
            self._step_list.addItem(item)
        rail.addWidget(self._step_list)
        split.addWidget(left)

        self._pane = QFrame()
        self._pane.setObjectName("workflowPane")
        pane = QVBoxLayout(self._pane)
        pane.setContentsMargins(24, 18, 24, 18)
        pane.setSpacing(8)
        self._edit_bar = QWidget()
        self._edit_bar.setObjectName("workflowFields")
        edit_row = QHBoxLayout(self._edit_bar)
        edit_row.setContentsMargins(0, 0, 0, 0)
        edit_row.addStretch(1)
        self._edit_btn = _button("Edit step", self._edit)
        edit_row.addWidget(self._edit_btn)
        self._edit_bar.hide()
        pane.addWidget(self._edit_bar)

        # Jenni-style distraction-free document canvas for Step 01 (title H1 + section heading + clean body)
        self._idea_frame = QFrame()
        outer = QHBoxLayout(self._idea_frame)
        outer.setContentsMargins(0, 6, 0, 6)
        outer.setSpacing(0)
        outer.addStretch(1)

        center = QWidget()
        center.setObjectName("workflowFields")
        center.setMaximumWidth(680)
        center.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        form = QVBoxLayout(center)
        form.setContentsMargins(4, 2, 4, 2)
        form.setSpacing(10)

        self._title_edit = QLineEdit()
        self._title_edit.setObjectName("jenniDocTitleInput")
        self._title_edit.setPlaceholderText("Untitled Research Study")
        self._title_edit.setMaxLength(150)
        self._title_edit.setAccessibleName("Study title")
        form.addWidget(self._title_edit)

        sec_head = _label("Research Question & Scope", "jenniSectionHeading")
        form.addWidget(sec_head)

        self._idea_edit = QPlainTextEdit()
        self._idea_edit.setObjectName("deskEdit")
        self._idea_edit.setMinimumHeight(110)
        self._idea_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._idea_edit.setAccessibleName("Research question")
        self._idea_edit.setPlaceholderText(
            "In this study, we will investigate… Describe the core question, target population, and expected outcome."
        )
        form.addWidget(self._idea_edit, 1)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self._domain = QLineEdit()
        self._domain.setPlaceholderText("Field / discipline (optional)")
        self._domain.setAccessibleName("Domain")
        self._constraints = QLineEdit()
        self._constraints.setPlaceholderText("Constraints, dataset or metrics (optional)")
        self._constraints.setAccessibleName("Constraints")
        meta_row.addWidget(self._domain, 2)
        meta_row.addWidget(self._constraints, 3)
        form.addLayout(meta_row)

        # Compact Jenni-clean action row + subtle mode selector
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._save_idea_btn = _button("Save draft", self._on_save_idea, symbol="save")
        bar.addWidget(self._save_idea_btn)
        self._ready_text = _label("Saved locally · Method Design", "jenniAssistSub")
        self._ready_text.setWordWrap(True)
        bar.addWidget(self._ready_text, 1)
        self._quick_start_btn = QPushButton("Continue study →")
        self._quick_start_btn.setObjectName("novixSubmitBtn")
        self._quick_start_btn.setAccessibleName("Start study")
        self._quick_start_btn.clicked.connect(self._on_run)
        bar.addWidget(self._quick_start_btn)
        form.addLayout(bar)

        # Subtle mode selector strip (2x2 compact grid so narrow 800px windows never overflow horizontally)
        self._mode_pill = QFrame()
        self._mode_pill.setObjectName("novixActionPill")
        self._mode_pill.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        pill_lay = QGridLayout(self._mode_pill)
        pill_lay.setContentsMargins(4, 4, 4, 4)
        pill_lay.setSpacing(4)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_buttons = {}
        for idx, (label_text, sym, hint) in enumerate(_MODES):
            chip = QPushButton(label_text)
            chip.setObjectName("novixModeChip")
            chip.setCheckable(True)
            chip.setIcon(icon(sym, "nav_ink"))
            chip.setIconSize(QSize(13, 13))
            chip.setToolTip(hint)
            chip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            chip.clicked.connect(lambda _=False, m=label_text, h=hint: self._apply_mode(m, h))
            self._mode_group.addButton(chip, idx)
            self._mode_buttons[label_text] = chip
            pill_lay.addWidget(chip, idx // 2, idx % 2)
        self._mode_buttons["Method Design"].setChecked(True)
        form.addWidget(self._mode_pill)
        form.addStretch(1)

        outer.addWidget(center, 1000)
        outer.addStretch(1)
        pane.addWidget(self._idea_frame, 1)

        self._view_mode = QComboBox()
        self._view_mode.setAccessibleName("Manuscript view")
        self._view_mode.currentIndexChanged.connect(self._show_manuscript)
        pane.addWidget(self._view_mode)
        self._output_view = QTextEdit()
        self._output_view.setDocument(_LocalDocument(self._output_view))
        self._output_view.setReadOnly(True)
        self._output_view.setMinimumHeight(120)
        self._output_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self._output_view.setObjectName("workflowReview")
        pane.addWidget(self._output_view, 1)
        self._csv_frame = QFrame()
        csv = QHBoxLayout(self._csv_frame)
        csv.setContentsMargins(0, 0, 0, 0)
        self._import_csv_btn = _button("Import CSV or JSON…", self._on_import_csv, True)
        csv.addWidget(self._import_csv_btn)
        csv.addStretch()
        pane.addWidget(self._csv_frame)
        self._gate_frame = QFrame()
        gate = QVBoxLayout(self._gate_frame)
        gate.setContentsMargins(0, 0, 0, 0)
        self._gate_note = QLineEdit()
        self._gate_note.setPlaceholderText("Optional note for this decision")
        gate.addWidget(self._gate_note)
        actions = QHBoxLayout()
        self._approve_btn = _button("Approve plan", lambda: self._on_decide_gate(True), True, "check")
        self._reject_btn = _button("Request changes", lambda: self._on_decide_gate(False))
        actions.addStretch()
        actions.addWidget(self._reject_btn)
        actions.addWidget(self._approve_btn)
        gate.addLayout(actions)
        pane.addWidget(self._gate_frame)
        for frame in (self._idea_frame, self._csv_frame, self._gate_frame):
            frame.setObjectName("workflowFields")
        scroll = QScrollArea()
        scroll.setObjectName("workflowScroll")
        scroll.setAccessibleName("Step details")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        self._pane.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        scroll.setWidget(self._pane)
        self._pane.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        split.addWidget(scroll)

        # Jenni-style collapsible right Research Assistant pane (scrolls cleanly on short windows)
        self._assist_pane = QFrame()
        self._assist_pane.setObjectName("jenniAssistPane")
        self._assist_pane.setMinimumWidth(220)
        self._assist_pane.setMaximumWidth(320)
        assist_outer = QVBoxLayout(self._assist_pane)
        assist_outer.setContentsMargins(0, 0, 0, 0)
        assist_outer.setSpacing(0)

        assist_scroll = QScrollArea()
        assist_scroll.setObjectName("workflowScroll")
        assist_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        assist_scroll.setWidgetResizable(True)
        assist_body = QWidget()
        assist_body.setObjectName("workflowFields")
        assist_lay = QVBoxLayout(assist_body)
        assist_lay.setContentsMargins(14, 14, 14, 14)
        assist_lay.setSpacing(10)

        a_head_row = QHBoxLayout()
        a_head_row.setContentsMargins(0, 0, 0, 0)
        a_head_row.addWidget(_label("Research Assistant", "jenniAssistHead"), 1)
        self._assist_close = QToolButton()
        self._assist_close.setObjectName("stepToggle")
        self._assist_close.setIcon(icon("x", "nav_ink"))
        self._assist_close.setToolTip("Hide assistant pane")
        self._assist_close.clicked.connect(lambda: self._assist_toggle.setChecked(False))
        a_head_row.addWidget(self._assist_close)
        assist_lay.addLayout(a_head_row)

        prompt_card = QFrame()
        prompt_card.setObjectName("jenniPromptCard")
        pc_lay = QVBoxLayout(prompt_card)
        pc_lay.setContentsMargins(12, 10, 12, 10)
        pc_lay.setSpacing(4)
        self._assist_step_title = _label("Step 01 · Research Idea", "jenniAssistHead")
        self._assist_step_title.setWordWrap(True)
        self._assist_step_body = _label(
            "Enter a title and research question on the left, or load a starter study below.",
            "jenniAssistSub",
        )
        self._assist_step_body.setWordWrap(True)
        pc_lay.addWidget(self._assist_step_title)
        pc_lay.addWidget(self._assist_step_body)
        assist_lay.addWidget(prompt_card)

        assist_lay.addWidget(_label("Starter Templates", "jenniAssistSub"))
        self._use_case_cards = []
        for title_c, prompt_c, dom_c, cons_c, mode_c in _USE_CASES:
            card = _UseCaseCard(
                title_c,
                prompt_c,
                mode_c,
                lambda _=False, t=title_c, p=prompt_c, d=dom_c, c=cons_c, m=mode_c:
                self._apply_use_case(t, p, d, c, m),
            )
            assist_lay.addWidget(card)
            self._use_case_cards.append(card)
        assist_lay.addStretch(1)
        assist_scroll.setWidget(assist_body)
        assist_outer.addWidget(assist_scroll)
        split.addWidget(self._assist_pane)

        self._assist_toggle.toggled.connect(self._assist_pane.setVisible)

        left.setMinimumWidth(158)
        split.setSizes([168, 660, 272])
        expanded_max = left.maximumWidth()
        self._rail_width = 168

        def toggle_steps(compact):
            if compact:
                self._rail_width = left.width()
            self._progress.setVisible(not compact)
            self._step_list.compact = compact
            self._step_list.viewport().update()
            left.setMinimumWidth(44 if compact else 158)
            left.setMaximumWidth(44 if compact else expanded_max)
            title = "Expand steps" if compact else "Collapse steps"
            ic_color = "#D4D4D8" if self._jenni_dark else "nav_ink"
            self._step_toggle.setIcon(icon("panel-left-open" if compact else "panel-left-close", ic_color))
            self._step_toggle.setAccessibleName(title)
            self._step_toggle.setToolTip(title)
            width = 44 if compact else self._rail_width
            assist_w = self._assist_pane.width() if self._assist_pane.isVisible() else 0
            split.setSizes([width, max(1, split.width() - split.handleWidth() * 2 - width - assist_w), assist_w])

        self._step_toggle.toggled.connect(toggle_steps)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self._status_lbl = _label("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.hide()
        root.addWidget(self._status_lbl)
        footer_bar = QFrame()
        footer_bar.setObjectName("jenniFooterBar")
        footer = QHBoxLayout(footer_bar)
        footer.setContentsMargins(14, 6, 14, 6)
        footer.addStretch(1)
        self._run_btn = _button("Continue", self._on_run, True, "play")
        self._run_btn.setMinimumWidth(128)
        self._stop_btn = _button("Stop", self._on_stop, symbol="square")
        footer.addWidget(self._run_btn)
        footer.addWidget(self._stop_btn)
        root.addWidget(footer_bar)
        self._step_list.currentRowChanged.connect(self._select)
        self._step_list.currentRowChanged.connect(lambda _: scroll.verticalScrollBar().setValue(0))

    def _set_jenni_dark(self, enabled):
        self._jenni_dark = bool(enabled)
        self.setProperty("jenniDark", self._jenni_dark)
        self._step_list.jenni_dark = self._jenni_dark
        ic_color = "#D4D4D8" if self._jenni_dark else "nav_ink"
        self._dark_toggle.setIcon(icon("sun" if self._jenni_dark else "moon", ic_color))
        self._export_jump_btn.setIcon(icon("download", ic_color))
        self._assist_toggle.setIcon(icon("message-square", ic_color))
        self._assist_close.setIcon(icon("x", ic_color))
        self._new_btn.setIcon(icon("plus", ic_color))
        self._open_btn.setIcon(icon("folder-open", ic_color))
        self._delete_btn.setIcon(icon("trash-2", ic_color))
        self._save_idea_btn.setIcon(icon("save", ic_color))
        self._stop_btn.setIcon(icon("square", ic_color))
        self._step_toggle.setIcon(icon("panel-left-open" if self._step_list.compact else "panel-left-close", ic_color))
        for label_text, sym, _ in _MODES:
            self._mode_buttons[label_text].setIcon(icon(sym, ic_color))
        self.style().unpolish(self)
        self.style().polish(self)
        for child in self.findChildren(QWidget):
            child.style().unpolish(child)
            child.style().polish(child)
        self._step_list.viewport().update()
        self.update()
        self.darkModeChanged.emit(self._jenni_dark)

    def _set_status(self, message):
        self._status_lbl.setText(message)
        self._status_lbl.setVisible(bool(message))

    def _apply_mode(self, mode_name, hint):
        if not self._constraints.text().strip():
            self._constraints.setPlaceholderText(f"{mode_name}: {hint}")
        self._sync_ready_indicator()

    def _apply_use_case(self, title, prompt, domain, constraints, mode_name):
        if self.busy:
            return
        self._step_list.setCurrentRow(0)
        self._title_edit.setText(title)
        self._idea_edit.setPlainText(prompt)
        self._domain.setText(domain)
        self._constraints.setText(constraints)
        if mode_name in self._mode_buttons:
            self._mode_buttons[mode_name].setChecked(True)
        self._idea_edit.setFocus()
        self._sync_ready_indicator()

    def _sync_ready_indicator(self):
        if not hasattr(self, "_ready_text"):
            return
        s = getattr(self, "_state", None)
        if self.busy:
            text = "Running current step…"
        elif s and s.current_step in GATE_STEPS and s.steps[s.current_step].status == StepStatus.WAITING_APPROVAL:
            text = "Awaiting your review · Approve gate to continue"
        elif s and any(r.status == StepStatus.FAILED for r in s.steps.values()):
            text = "Step interrupted · Review message and retry"
        else:
            checked = self._mode_group.checkedButton() if hasattr(self, "_mode_group") else None
            mode = f" · {checked.text()}" if checked else ""
            text = f"Saved locally{mode}"
        self._ready_text.setText(text)
        if s and hasattr(self, "_assist_step_title"):
            step = self._selected_step() if self._step_list.currentRow() >= 0 else s.current_step
            meta = STEP_METADATA[step]
            rec = s.steps[step]
            self._assist_step_title.setText(f"Step {meta.number:02d} · {meta.title_en}")
            self._assist_step_body.setText(
                rec.summary or f"Status: {_STATUS[rec.status]}. Use the center workspace to review or advance."
            )

    def state(self):
        return self._state

    def _remember(self):
        self._drafts[self._state.run_id] = (
            self._title_edit.text(), self._idea_edit.toPlainText(), self._domain.text(), self._constraints.text(),
            self._gate_note.text())

    def load_state(self, state: WorkflowState):
        if self.busy or state.workspace_id != self._workspace_id:
            raise ValueError("Cannot switch to this study.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", state.run_id) or set(state.steps) != set(STEP_ORDER):
            raise ValueError("Invalid study.")
        self._state = state
        idea = state.steps[StepId.S01_IDEA].payload
        fields = self._drafts.pop(state.run_id, (
            state.title if idea else "", idea.get("idea", ""), idea.get("domain", ""), idea.get("constraints", ""),
            ""))
        self._title_edit.setText(fields[0])
        self._idea_edit.setPlainText(fields[1])
        for widget, text in zip((self._domain, self._constraints, self._gate_note), fields[2:]):
            widget.setText(text)
        self._set_status("")
        self._refresh_ui()
        self.stateChanged.emit(state)

    def _new(self):
        if not self.busy:
            if self._state.steps[StepId.S01_IDEA].payload:
                self._remember()
            elif self._idea_edit.toPlainText().strip() or self._title_edit.text().strip():
                if QMessageBox.question(self, "New study", "Discard the unsaved idea?", QMessageBox.Yes |
                                        QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                    return
            self.load_state(self._blank())
            self._title_edit.setFocus()

    def _open(self):
        if self.busy:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Open study")
        dialog.resize(610, 440)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText("Find a study by title or run ID")
        results = QListWidget()
        buttons = QDialogButtonBox(QDialogButtonBox.Open | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        results.itemDoubleClicked.connect(dialog.accept)
        layout.addWidget(search)
        layout.addWidget(results)
        layout.addWidget(buttons)

        def refresh():
            results.clear()
            rows = self._store.list_runs(workspace_id=self._workspace_id, query=search.text(),
                                         limit=self._store.count_runs(workspace_id=self._workspace_id))
            for row in rows:
                stage = "Exported" if row.is_finished else _LABELS[STEP_ORDER.index(row.current_step)]
                item = QListWidgetItem(f"{row.title}   ·   {stage}\n{row.updated_at[:16].replace('T', ' ')} UTC   ·   {row.run_id}")
                item.setData(Qt.UserRole, row.run_id)
                results.addItem(item)
            results.setCurrentRow(0)
            buttons.button(QDialogButtonBox.Open).setEnabled(bool(rows))
        search.textChanged.connect(refresh)
        refresh()
        if dialog.exec() and results.currentItem():
            target = results.currentItem().data(Qt.UserRole)
            if self._state.steps[StepId.S01_IDEA].payload:
                self._remember()
            elif any(w.text() for w in (self._domain, self._constraints, self._title_edit)) or self._idea_edit.toPlainText():
                if QMessageBox.question(self, "Open study", "Discard the unsaved idea?", QMessageBox.Yes |
                                        QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                    return
            try:
                self.load_state(self._store.load_state(target))
            except (ValueError, sqlite3.Error, AttributeError):
                self._set_status("Could not open this study. Check the saved record.")
        dialog.deleteLater()

    def _delete(self):
        if self.busy or QMessageBox.question(
                self, "Delete study", "Remove this study and its history from SQLite? Exported files will remain.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        try:
            self._store.delete_run(self._state.run_id)
            self._drafts.pop(self._state.run_id, None)
            self.load_state(self._blank())
        except sqlite3.Error:
            self._set_status("Could not delete the study. Check profile permissions.")

    def _budget_summary(self):
        b = self._state.budget
        tokens = f"{b.actual_tokens:,}" if b.actual_tokens is not None else "—"
        return (f"{b.confirmed_http_attempts} / {b.max_requests} requests    ·    "
                f"{tokens} / {b.max_tokens:,} tokens"
                + (f"    ·    {b.reserved_requests} requests, {b.reserved_tokens:,} tokens held"
                   if b.reserved_requests or b.reserved_tokens else ""))

    def _refresh_ui(self):
        s = self._state
        self._study.setText(s.title)
        self._study.setToolTip(f"{s.title}\n{s.run_id}")
        complete = 0
        for idx, step in enumerate(STEP_ORDER):
            rec = s.steps[step]
            done = rec.status in (StepStatus.COMPLETED, StepStatus.APPROVED)
            complete += int(done)
            badge = "✓" if done else {StepStatus.STALE: "↻", StepStatus.REJECTED: "×",
                                       StepStatus.FAILED: "!", StepStatus.WAITING_APPROVAL: "◆"}.get(
                                           rec.status, "●" if step == s.current_step else f"{idx+1:02}")
            item = self._step_list.item(idx)
            item.setText(_LABELS[idx])
            item.setData(Qt.UserRole + 1, badge)
            item.setData(Qt.AccessibleTextRole, f"Step {idx+1} · {STEP_METADATA[step].title_en} · {_STATUS[rec.status]}")
            item.setToolTip(f"{STEP_METADATA[step].title_en} · {_STATUS[rec.status]}")
            item.setSizeHint(QSize(0, 29))
        self._progress.setText(f"Steps   {complete} / {len(STEP_ORDER)}")
        self._delete_btn.setEnabled(bool(s.steps[StepId.S01_IDEA].payload))
        self._step_list.setCurrentRow(STEP_ORDER.index(s.current_step))
        self._select()
        self._sync_ready_indicator()
        self._run_btn.setVisible(not self.busy)
        self._stop_btn.setVisible(self.busy)

    def _selected_step(self):
        return STEP_ORDER[self._step_list.currentRow()]

    def _show_manuscript(self):
        mode = self._view_mode.currentData()
        if not mode:
            return
        step = self._selected_step()
        draft = self._state.steps[StepId.S10_REPORT_WRITING].payload.get("markdown", "")
        review = self._state.steps[StepId.S11_REVIEW_REVISION].payload
        text = draft if step == StepId.S10_REPORT_WRITING else review.get("markdown", "")
        if mode == "raw":
            self._output_view.setPlainText(text)
        elif mode == "changes":
            changes = unified_diff(draft.splitlines(), text.splitlines(), "Draft", "Revised", lineterm="")
            self._output_view.setPlainText("\n".join(changes) or "No changes to the draft.")
        elif mode.startswith("review-"):
            self._output_view.setHtml(_details(review["reviews"][int(mode.split("-")[1])]))
        else:
            self._output_view.document().setMarkdown(text, QTextDocument.MarkdownDialectGitHub |
                                                    QTextDocument.MarkdownNoHTML)

    def _select(self):
        step = self._selected_step()
        s = self._state
        rec = s.steps[step]
        meta = STEP_METADATA[step]
        idea = step == StepId.S01_IDEA
        waiting = step in GATE_STEPS and rec.status == StepStatus.WAITING_APPROVAL and step == s.current_step
        self._idea_frame.setVisible(idea)
        self._output_view.setVisible(not idea)
        can_edit = step in PLAN_STEPS[1:] and bool(rec.payload) and can_enter_step(s, step)[0]
        self._edit_bar.setVisible(can_edit)
        self._edit_btn.setVisible(can_edit)
        self._csv_frame.setVisible(step == StepId.S08_EXECUTION and can_enter_step(s, step)[0])
        self._gate_frame.setVisible(waiting)
        manuscript = step in (StepId.S10_REPORT_WRITING, StepId.S11_REVIEW_REVISION) and bool(
            rec.payload.get("markdown"))
        self._view_mode.setVisible(manuscript)
        self._run_btn.setEnabled(step != s.current_step or not s.is_finished())
        if step != s.current_step:
            self._run_btn.setText("Go to current step")
        elif step == StepId.S01_IDEA:
            self._run_btn.setText("Review and start…")
        elif step == StepId.S13_EXPORT:
            self._run_btn.setText("Exported" if s.is_finished() else "Export report")
        elif step == StepId.S09_STATISTICS:
            self._run_btn.setText("Analyze locally")
        elif waiting or step == StepId.S08_EXECUTION:
            self._run_btn.setEnabled(False)
            self._run_btn.setText("Awaiting review" if waiting else "Awaiting data")
        else:
            self._run_btn.setText("Continue…")
        if idea:
            self._sync_ready_indicator()
            return
        self._sync_ready_indicator()
        view = self._output_view
        if waiting:
            plan = step == StepId.S07_USER_APPROVAL
            self._approve_btn.setText("Approve plan" if plan else "Sign off")
            self._approve_btn.setEnabled(can_enter_step(s, step)[0])
            self._reject_btn.setEnabled(plan or s.revision_round < s.max_revision_rounds)
            digest = compute_plan_hash(s) if plan else compute_manuscript_hash(s)
            b = s.budget
            body = (f"<b>{'plan' if plan else 'manuscript'}_sha256</b><br><code>{digest}</code>"
                    f"<p>{escape(self._budget_summary())}</p>")
            if plan:
                body += (f"<p>Next, import CSV or JSON for local analysis. Writing and review use up to "
                         f"{6 + 3 * s.max_revision_rounds} model requests within the remaining budget "
                         f"of {max(0,b.max_requests-b.confirmed_http_attempts-b.reserved_requests)} requests. "
                         "You will be asked before sending the title, idea, included papers, plan, statistics, "
                         "draft and feedback to OpenRouter.</p>")
                for key in PLAN_STEPS:
                    body += f"<hr><h3>{STEP_METADATA[key].number:02}   {escape(_LABELS[STEP_ORDER.index(key)])}</h3>"
                    body += _details(s.steps[key].payload)
            else:
                body += "<p>Review the exact draft below. Sign-off enables local export only.</p>"
                body += "<p>" + escape(s.steps[StepId.S11_REVIEW_REVISION].payload["markdown"]).replace("\n", "<br>") + "</p>"
            view.setHtml(body)
        elif step in GATE_STEPS and step in s.approvals:
            view.setHtml(_details(s.approvals[step].model_dump()))
        elif rec.status == StepStatus.FAILED:
            view.setPlainText(f"{rec.error_message}\nReview this step and continue to retry.")
        elif step == StepId.S03_LITERATURE and rec.payload:
            p = rec.payload
            kept = len(p["included_titles"])
            view.setHtml(f"<h3>PRISMA screening</h3><p>{len(p['papers'])} found   ·   "
                         f"{len(p['papers'])-kept} excluded   ·   {kept} included</p>"
                         + _details({k:v for k,v in p.items() if k != "total_found"})
                         + "".join(f"<hr>{_details(paper)}" for paper in p["papers"]))
        elif step == StepId.S08_EXECUTION and (not rec.payload or rec.status == StepStatus.STALE):
            view.setPlainText("Preview up to 10 rows and choose the columns to import. "
                              "Use a UTF-8 CSV with headers or a JSON array of objects (up to 4 MiB)."
                              if can_enter_step(s, step)[0] else "Approve the plan in step 07 to import your results.")
        elif step == StepId.S08_EXECUTION or (step == StepId.S09_STATISTICS and step == s.current_step):
            source = s.steps[StepId.S08_EXECUTION].payload
            view.setHtml(f"<h3>{len(source.get('rows', [])):,} observations</h3>" +
                         _details({k:v for k,v in source.items() if k != "rows"}))
        elif step == StepId.S13_EXPORT and s.is_finished():
            view.setPlainText(f"Report exported to\n{rec.artifact_path}\n\n" + "\n".join(rec.payload["files"]))
        elif manuscript:
            with QSignalBlocker(self._view_mode):
                self._view_mode.clear()
                self._view_mode.addItem("Manuscript", "preview")
                self._view_mode.addItem("Markdown source", "raw")
                if step == StepId.S11_REVIEW_REVISION:
                    self._view_mode.addItem("Changes from step 10", "changes")
                    for i, review in enumerate(rec.payload.get("reviews", [])):
                        self._view_mode.addItem(f"Review {i+1}   ·   {review['score']:g}/10", f"review-{i}")
            self._show_manuscript()
        elif rec.payload.get("tables_markdown"):
            view.document().setMarkdown(rec.payload["tables_markdown"], QTextDocument.MarkdownDialectGitHub |
                                        QTextDocument.MarkdownNoHTML)
        elif rec.payload:
            decision = s.approvals.get(StepId.S07_USER_APPROVAL)
            note = ""
            if step == StepId.S05_HYPOTHESIS_METHOD and decision and decision.decision == "rejected":
                note = f"<p><b>Changes requested</b><br>{escape(decision.reviewer_note)}</p>"
            view.setHtml(note + _details(rec.payload))
        elif step == s.current_step and step in PLAN_STEPS:
            remaining = 7 - meta.number
            view.setHtml(f"<h3>Ready for {_LABELS[meta.number-1].lower()}</h3>"
                         f"<p>Continue to run {remaining} step{'s' if remaining > 1 else ''} "
                         "and pause for plan review at step 07.</p>"
                         "<hr>" + _details(s.steps[STEP_ORDER[meta.number-2]].payload))
        elif step == s.current_step:
            view.setPlainText("Ready for local export." if step == StepId.S13_EXPORT else
                              "Continue to run this step and pause for final review.")
        else:
            view.setPlainText(f"Complete step {meta.number-1:02} to unlock this step.")

    def _engine(self, state, config=None, search=None):
        transport = self._transport
        if config and self._base and not transport:
            transport = DesktopTransport(config, self._stop_event.is_set, self._check_workspace)
        router = LLMRouter(config or self._router_config, budget=state.budget, transport=transport,
                           should_stop=self._stop_event.is_set)
        engine = ResearchFlowEngine(router=router, store=self._store,
                                    run_dir=self._run_root / state.run_id, search_fn=search,
                                    on_progress=lambda step, text: self._worker.progress.emit(step, text))
        if isinstance(transport, DesktopTransport):
            transport.engine = weakref.proxy(engine)
        return engine

    def _check_workspace(self):
        if self._base and workspace.active_base() != self._base:
            raise RouterError("The workspace changed. Reopen this study.")

    def _change(self, fn):
        if self.busy:
            return False
        try:
            self._check_workspace()
            updated = fn(self._engine(self._state))
            self.load_state(updated)
            return True
        except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
            self._set_status(str(exc) if isinstance(exc, (ValueError, RouterError))
                             else "Cannot save this change. Check the file and profile permissions.")
            return False

    def _on_save_idea(self):
        text = self._idea_edit.toPlainText().strip()
        title = self._title_edit.text().strip() or " ".join(text.split())[:80]
        data = dict(idea=text, domain=self._domain.text().strip(), constraints=self._constraints.text().strip())
        old = self._state.steps[StepId.S01_IDEA].payload
        if not text:
            self._set_status("Enter a research question first.")
            return False
        if old and all(old.get(k) == v for k, v in data.items()) and self._state.title == title:
            self._refresh_ui()
            return True
        if old and not self._confirm_edit():
            return False
        state = self._state.model_copy(deep=True)
        state.title = title
        return self._change(lambda engine: engine.submit_idea(state, idea_text=text,
                            domain=data["domain"], constraints=data["constraints"]))

    def _confirm_edit(self):
        return QMessageBox.question(self, "Update study",
            "Saving changes invalidates later results and approvals. Continue?",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes

    def _edit(self):
        step = self._selected_step()
        data = self._state.steps[step].payload
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit " + _LABELS[STEP_ORDER.index(step)].lower())
        dialog.resize(650, 510)
        layout = QVBoxLayout(dialog)
        layout.addWidget(_label("Use one entry per line for lists. Saving changes resets later steps and approvals."))
        form = QFormLayout()
        layout.addLayout(form, 1)
        fields = {}
        for key, value in data.items():
            if key in ("total_found", "queries_used", "papers", "excluded_reasons"):
                continue
            if key == "included_titles":
                field = QListWidget()
                for paper in data["papers"]:
                    item = QListWidgetItem(paper["title"])
                    item.setCheckState(Qt.Checked if paper["title"] in value else Qt.Unchecked)
                    field.addItem(item)
            elif isinstance(value, (float, int)):
                field = QLineEdit(str(value))
            else:
                field = QPlainTextEdit("\n".join(value) if isinstance(value, list) else str(value))
                field.setTabChangesFocus(True)
            fields[key] = field
            form.addRow(_field(key), field)
        error = _label("")
        error.setWordWrap(True)
        layout.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        buttons.rejected.connect(dialog.reject)

        def save():
            result = {k:v for k,v in data.items() if k != "papers"}
            for key, field in fields.items():
                if isinstance(field, QListWidget):
                    result[key] = [field.item(i).text() for i in range(field.count())
                                   if field.item(i).checkState() == Qt.Checked]
                elif isinstance(field, QLineEdit):
                    result[key] = field.text()
                else:
                    text = field.toPlainText().strip()
                    result[key] = [t.strip() for t in text.splitlines() if t.strip()] if isinstance(
                        data[key], list) else text
            if self._change(lambda engine: engine.edit_plan(self._state, step, result)):
                dialog.accept()
            else:
                error.setText("Check required fields, scores (0–10) and list entries.")
        buttons.accepted.connect(save)
        dialog.exec()
        dialog.deleteLater()

    def _on_import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select results", "", "Results (*.csv *.json)")
        if not path:
            return
        try:
            dialog = ImportDialog(*read_table(path), self)
        except (OSError, ValueError, csv.Error, RecursionError) as exc:
            self._set_status(str(exc) if isinstance(exc, ValueError) else "Cannot read this table.")
            return
        if dialog.exec() and (self._state.current_step == StepId.S08_EXECUTION or self._confirm_edit()):
            self._change(lambda engine: engine.submit_results(self._state, **dialog.selection()))
        dialog.deleteLater()

    def _on_decide_gate(self, approved):
        step = self._selected_step()
        if step in GATE_STEPS:
            self._change(lambda engine: engine.approve_gate(self._state, step, approved=approved,
                                                            note=self._gate_note.text()))

    def _on_run(self):
        if self.busy:
            return
        if self._selected_step() != self._state.current_step:
            self._step_list.setCurrentRow(STEP_ORDER.index(self._state.current_step))
            return
        if self._state.current_step == StepId.S01_IDEA and not self._on_save_idea():
            return
        state = self._state.model_copy(deep=True)
        step = state.current_step
        if step in GATE_STEPS or step == StepId.S08_EXECUTION or state.is_finished():
            return
        self._stop_event.clear()
        config = None
        search = self._search_fn
        try:
            self._check_workspace()
            if step not in (StepId.S09_STATISTICS, StepId.S13_EXPORT) and self._base:
                config = settings_config()
                state.budget.max_requests = config.max_requests
                state.budget.max_tokens = config.max_tokens
                if step in PLAN_STEPS:
                    scope = "Study title, idea, domain, constraints, literature, analysis, design and any plan revision note."
                else:
                    scope = "Title, idea, included papers, plan, statistics, draft and feedback."
                if STEP_ORDER.index(step) <= 2 and search is None:
                    idea = state.steps[StepId.S01_IDEA].payload["idea"]
                    search = LiteratureSearch(idea, self._stop_event.is_set, self._check_workspace)
                    scope += ("\n\nOpenAlex, Crossref and arXiv fallback · up to 6 searches in 90 seconds\n"
                              + "\n".join(search.planned))
                box = QMessageBox(self)
                box.setWindowTitle("Review external requests")
                box.setTextFormat(Qt.PlainText)
                box.setText(f"OpenRouter · {state.title}\nScreening: {config.cheap_model}\n"
                            f"Design and writing: {config.strong_model}\n"
                            f"Study limits: {config.max_requests} requests · {config.max_tokens:,} tokens\n\n{scope}")
                box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
                box.button(QMessageBox.Yes).setText("Start")
                box.setDefaultButton(QMessageBox.Cancel)
                if box.exec() != QMessageBox.Yes:
                    return
            engine = self._engine(state, config, search)
        except (ValueError, RuntimeError, OSError) as exc:
            self._set_status(str(exc) if isinstance(exc, (ValueError, RouterError))
                             else "Check your profile and credentials in Settings.")
            return
        self._worker = _WorkflowWorker(engine, state, self)
        self._worker.progress.connect(self._progress_step)
        self._worker.finished.connect(self._finished)
        self._set_busy(True)
        self._set_status("Starting…")
        self._worker.start()

    def _set_busy(self, busy):
        for widget in (self._new_btn, self._open_btn, self._delete_btn, self._step_list, self._pane):
            widget.setEnabled(not busy)
        self._run_btn.setVisible(not busy)
        self._stop_btn.setVisible(busy)
        self._stop_btn.setEnabled(busy)
        self._sync_ready_indicator()

    def _progress_step(self, step, message):
        if self.busy and not self._stop_event.is_set():
            self._step_list.setCurrentRow(STEP_ORDER.index(step))
            self._output_view.setPlainText(message)
            self._set_status(f"Step {STEP_METADATA[step].number:02}   ·   {message}")

    def _on_stop(self):
        self._stop_event.set()
        self._stop_btn.setEnabled(False)
        self._set_status("Stopping and saving progress…")

    def _finished(self):
        worker, self._worker = self._worker, None
        worker.deleteLater()
        self._set_busy(False)
        self.load_state(worker.state)
        if self._stop_event.is_set():
            self._set_status("Stopped. Review the last checkpoint before continuing.")
        elif worker.error:
            self._set_status(worker.error)

    def can_close(self, close):
        if not self.busy:
            return True
        if not self._closing:
            self._closing = True
            self._worker.finished.connect(close)
            self._on_stop()
        return False

    def closeEvent(self, event):
        if not self.can_close(self.close):
            event.ignore()
        else:
            super().closeEvent(event)
