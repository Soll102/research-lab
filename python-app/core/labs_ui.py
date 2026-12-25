"""Approved Labs v1: two intents, bounded defaults and real agent activity."""
from __future__ import annotations

import hashlib
import html
import os
import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QTextOption
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QMenu,
    QListWidget, QScrollArea, QWidgetAction,
    QLabel, QPushButton, QRadioButton, QSizePolicy, QSpinBox, QTextBrowser, QVBoxLayout, QWidget,
)

from . import storage, workspace as WS
from .content_safety import check_content, web_link
from .ui_icons import icon


class LabsMenu(QMenu):
    """Keep QMenu keyboard/submenu handling and give each destination a short purpose."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("labsMenu")
        self._highlight = None
        self.hovered.connect(self._select_row)
        self.aboutToHide.connect(lambda: self._select_row(None))

    def heading(self, text):
        label = QLabel(text)
        label.setObjectName("menuHeading")
        label.setAttribute(Qt.WA_TransparentForMouseEvents)
        action = QWidgetAction(self)
        action.setEnabled(False)
        action.setDefaultWidget(label)
        self.addAction(action)

    def destination(self, title, symbol, hint):
        action = QWidgetAction(self)
        action.setText(title)
        action.setStatusTip(hint)
        action.setIcon(icon(symbol, "accent"))
        row = QFrame()
        row.setObjectName("menuDestination")
        row.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.setAccessibleName(title.replace("&&", "&"))
        row.setAccessibleDescription(hint)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 5, 14, 5)
        layout.setSpacing(11)
        mark = QLabel()
        mark.setObjectName("menuMark")
        mark.setPixmap(action.icon().pixmap(QSize(18, 18), self.devicePixelRatioF()))
        layout.addWidget(mark)
        lines = QVBoxLayout()
        lines.setSpacing(0)
        name = QLabel(row.accessibleName())
        name.setObjectName("menuName")
        lines.addWidget(name)
        desc = QLabel(hint)
        desc.setObjectName("hint")
        lines.addWidget(desc)
        layout.addLayout(lines, 1)
        action.setDefaultWidget(row)
        self.addAction(action)
        return action

    def _select_row(self, action):
        row = action.defaultWidget() if isinstance(action, QWidgetAction) else None
        if row is self._highlight:
            return
        for widget in (self._highlight, row):
            if widget is not None:
                widget.setProperty("selected", widget is row)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
        self._highlight = row


# Button names stay in English in both languages so they match the actual controls.
_GUIDE = (
    ("home", "Home", "Tạo hoặc mở dự án", "Start or open a project", (
        ("Ở Home, chọn ý tưởng, tổng quan tài liệu, kết quả có sẵn hoặc bản thảo.",
         "On Home choose an idea, a literature review, existing data or a manuscript."),
        ("Đặt mã dự án và nhập câu hỏi. Chọn Create project để lưu trên máy. Bản thảo có thể mở trực tiếp.",
         "Enter an ID and question. Create project saves them locally. A manuscript can also open directly."),
        ("Dùng các bước bên trái hoặc Next. Lần sau, chọn tên dự án trong Home để xem Overview.",
         "Use the steps on the left or Next. Reopen a project from Home to see its overview."),
    )),
    ("plan", "Research plan", "Lập kế hoạch", "Plan your research", (
        ("Nêu mục tiêu, cách kiểm tra và tiêu chí so sánh. Ghi chú tự lưu theo dự án.",
         "Define an objective, method and comparison criteria. Notes save locally by project."),
        ("Dùng Add sources để chọn tài liệu hoặc Read a PDF để đọc và ghi chú kèm số trang.",
         "Use Add sources for project materials or Read a PDF for page notes."),
        ("Chọn Next để sang thử nghiệm. Dự án tổng quan tài liệu chuyển thẳng sang viết bài.",
         "Choose Next to prepare an experiment. Literature reviews skip directly to writing."),
    )),
    ("experiment", "Experiment", "Thử nghiệm", "Run an experiment", (
        ("Xem lại phương pháp. Dùng Experiment tools để xem xét mã và đầu vào trước khi chạy.",
         "Review the method. Use Experiment tools to check code and inputs before execution."),
        ("Nếu đã có dữ liệu, dùng Add results. Chọn Measurements, chọn tệp và lưu bằng Save materials.",
         "For existing data, use Add results. Choose Measurements, choose the file and Save materials."),
        ("Chọn Validate / freeze inputs, sau đó xem các lần thử ở Analysis.",
         "Select Validate / freeze inputs. Inspect individual trials in Analysis."),
    )),
    ("analysis", "Analysis", "Phân tích dữ liệu", "Analyse results", (
        ("So sánh các phép đo cùng nhóm và đơn vị. Chọn từng dòng để xem vị trí nguồn hoặc lý do thất bại.",
         "Compare like metrics and units. Select a trial to inspect its source or failure reason."),
        ("Vào Review observations để duyệt số liệu. Quyền gửi dữ liệu nằm riêng ở Sharing.",
         "Use Review observations to approve results. Sharing permissions are separate."),
        ("Ghi nhận xét và giới hạn. Lần đầu vào Writing, ứng dụng tạo dàn ý từ ghi chú trên máy.",
         "Record findings and limitations. The first visit to Writing creates an outline from local notes."),
    )),
    ("writer", "Writing", "Sửa và kiểm tra lại", "Revise a draft", (
        ("Từ Reviewer, mở đoạn cần sửa trong Writing. Kiểm tra đường dẫn và phiên bản.",
         "Open a passage from Reviewer in Writing. Check the manuscript path and version."),
        ("Nhập nội dung mới, so sánh thay đổi rồi lưu thành phiên bản mới. Tệp gốc được giữ nguyên.",
         "Enter your edit, compare the changes and save a new version. The original file stays intact."),
        ("Chạy lại kiểm tra trên phiên bản mới. Kết quả đánh giá cũ chỉ áp dụng cho phiên bản đã đọc.",
         "Recheck the new version. Earlier decisions apply only to the version you reviewed."),
    )),
    ("reviewer", "Reviewer", "Kiểm tra bài có sẵn", "Check a manuscript", (
        ("Chọn bản thảo Markdown hoặc văn bản. Kiểm tra phiên bản cần đọc trước khi chạy.",
         "Choose a Markdown or plain text manuscript and confirm which version you want to check."),
        ("Thêm tệp vào Evidence theo thứ tự trích dẫn. Tệp đầu tiên ứng với [1]. Thiếu nguồn thì chưa thể đối chiếu.",
         "Add Evidence files in citation order. The first file corresponds to [1]. Missing sources limit verification."),
        ("Bấm Check locally rồi chọn một phát hiện để xem câu và bằng chứng. Bước này không gọi mô hình.",
         "Select Check locally, then choose a finding to inspect the claim and evidence. This step uses no model."),
    )),
    ("runs", "Saved runs", "Tiếp tục công việc", "Resume your work", (
        ("Tìm theo dự án trong Saved runs. Chọn lượt chạy và xem trạng thái trước khi mở.",
         "Filter Saved runs by project. Select a run and read its status before opening it."),
        ("Mở kết quả để đọc bài. Chỉ dùng Resume nếu muốn tiếp tục một lượt đang dở và có thể phát sinh yêu cầu mới.",
         "Open the results to read the report. Use Resume only to continue unfinished work that may send new requests."),
        ("Để tìm bản đã sửa, vào Writing và chọn đúng tệp bản thảo. Báo cáo trong lượt chạy được lưu riêng.",
         "For edits, open Writing and select the matching manuscript file. Run reports are kept separately."),
    )),
    ("setup", "Research a topic", "Chạy AI tìm tài liệu", "AI topic research", (
        ("Chọn Research a topic. Nhập câu hỏi, phạm vi và kết quả bạn muốn so sánh.",
         "Select Research a topic. Enter your question, scope and the outcomes to compare."),
        ("Vào Settings để chọn nhà cung cấp và mô hình. Xem Limits và kiểm tra tệp đính kèm trước khi gửi.",
         "Choose a provider and model in Settings. Check Limits and any attached files before sending."),
        ("Nhấn Start research. Xem Progress và phản hồi khi Review required xuất hiện. Bài viết vẫn là bản nháp.",
         "Select Start research. Follow Progress and respond to Review required. The result is still a draft."),
    )),
    ("materials", "Write from results", "Chạy AI viết bài", "AI writing from results", (
        ("Trong Configure AI run, chọn Write from results. Nhập câu hỏi rồi mở Review materials.",
         "In Configure AI run, select Write from results. Enter your question and open Review materials."),
        ("Thêm tệp kết quả, kiểm tra và duyệt từng quan sát. Lưu dự án và kiểm tra quyền chia sẻ với nhà cung cấp.",
         "Add your results, inspect and approve the observations. Save the project and check provider permissions."),
        ("Chọn Use this project và quay lại Configure AI run. Kiểm tra tên dự án trước khi bấm Start writing.",
         "Choose Use this project and return to Configure AI run. Confirm the project name before selecting Start writing."),
    )),
)


class LabsGuide(QDialog):
    navigate = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Research Lab · Hướng dẫn / Quick guide")
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("studyTitle")
        header.addWidget(self.title, 1)
        self.language = QPushButton("English")
        self.language.setCheckable(True)
        self.language.setAccessibleName("Ngôn ngữ / Language")
        header.addWidget(self.language)
        layout.addLayout(header)
        content = QHBoxLayout()
        content.setSpacing(14)
        self.topic = QListWidget()
        self.topic.setObjectName("guideTopics")
        self.topic.setAccessibleName("Công việc / Task")
        self.topic.setFixedWidth(238)
        self.topic.setWordWrap(True)
        content.addWidget(self.topic)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        body = QWidget()
        steps = QVBoxLayout(body)
        steps.setContentsMargins(0, 0, 0, 0)
        steps.setSpacing(8)
        self.lines = []
        for index in range(3):
            card = QFrame()
            card.setObjectName("card")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 10, 12, 10)
            row.setSpacing(14)
            number = QLabel(f"0{index+1}")
            number.setObjectName("guideNumber")
            row.addWidget(number, 0, Qt.AlignTop)
            line = QLabel()
            line.setObjectName("guideStep")
            line.setWordWrap(True)
            row.addWidget(line, 1)
            self.lines.append(line)
            steps.addWidget(card, 1)
        scroll.setWidget(body)
        content.addWidget(scroll, 1)
        layout.addLayout(content, 1)
        footer = QHBoxLayout()
        self.close_button = QPushButton()
        self.close_button.clicked.connect(self.reject)
        footer.addWidget(self.close_button)
        footer.addStretch()
        self.go = QPushButton()
        self.go.setObjectName("primary")
        self.go.clicked.connect(self._go)
        footer.addWidget(self.go)
        layout.addLayout(footer)
        self.topic.currentRowChanged.connect(self._render)
        self.language.toggled.connect(self._translate)
        self._translate()

    def show_topic(self, key):
        self.topic.setCurrentRow(next((i for i, task in enumerate(_GUIDE) if task[0] == key), 0))
        self.topic.scrollToItem(self.topic.currentItem())
        self.open()

    def _translate(self):
        lang = int(self.language.isChecked())
        self.language.setText(("English", "Tiếng Việt")[lang])
        self.title.setText(("Hướng dẫn sử dụng", "Quick guide")[lang])
        self.close_button.setText(("Đóng", "Close")[lang])
        current = max(0, self.topic.currentRow())
        self.topic.blockSignals(True)
        self.topic.clear()
        for _, _, vi, en, _steps in _GUIDE:
            self.topic.addItem((vi, en)[lang])
        self.topic.setCurrentRow(current)
        self.topic.blockSignals(False)
        self._render()

    def _render(self):
        lang = int(self.language.isChecked())
        _, label, _, _, steps = _GUIDE[self.topic.currentRow()]
        for line, pair in zip(self.lines, steps):
            line.setText(pair[lang])
        self.go.setText(("Mở " if lang == 0 else "Open ") + label)

    def _go(self):
        self.accept()
        self.navigate.emit(_GUIDE[self.topic.currentRow()][0])


class StartPanel(QFrame):
    """An empty view with explicit ways to get started."""

    def __init__(self, title, hint):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(10)
        self.title = QLabel(title)
        self.title.setObjectName("studyTitle")
        layout.addWidget(self.title)
        self.hint = QLabel(hint)
        self.hint.setObjectName("guideStep")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.actions = QHBoxLayout()
        self.actions.addStretch()
        layout.addLayout(self.actions)

    def add_button(self, text, symbol, callback):
        button = QPushButton(text)
        primary = self.actions.count() == 1
        button.setObjectName("primary" if primary else "resumeLink")
        button.setIcon(icon(symbol, "accent_ink" if primary else "accent"))
        button.clicked.connect(callback)
        self.actions.insertWidget(self.actions.count() - 1, button)
        return button


class DraftReader(QTextBrowser):
    """One selectable document for the entire draft, independent of paragraph count."""

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Research draft")
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._open_web_link)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setStyleSheet("QTextBrowser { background: transparent; border: none; padding: 0; font-size: 15px; }")
        self.document().setDefaultStyleSheet(
            "p { margin: 0 0 12px 0; }"
            "pre { white-space: pre-wrap; font-family: Consolas, monospace; font-size: 13px; }"
        )

    @staticmethod
    def _open_web_link(url):
        if web_link(url.toString()):
            QDesktopServices.openUrl(url)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_column()

    def _fit_column(self):
        margin = max(24, (self.viewport().width() - 1080) / 2)
        frame = self.document().rootFrame()
        fmt = frame.frameFormat()
        if fmt.leftMargin() != margin or fmt.topMargin() != 20:
            fmt.setLeftMargin(margin)
            fmt.setRightMargin(margin)
            fmt.setTopMargin(20)
            fmt.setBottomMargin(24)
            frame.setFrameFormat(fmt)

    def show_draft(self, text):
        from . import chat, md
        if not text:
            self.clear()
        else:
            def render(block):
                if block.kind == "code":
                    return f"<pre>{html.escape(block.text)}</pre>"
                if block.kind == "quote":
                    return f"<blockquote><i>{md.render_inline(block.text)}</i></blockquote>"
                return f"<p>{md.block_html(block)}</p>"

            self.setHtml("".join(map(render, chat.blocks_of(text))))
        self._fit_column()
        self.verticalScrollBar().setValue(0)


WORKFLOWS = ("literature_synthesis", "paper_from_existing_results")
DEFAULTS = dict(long_run=True, deep_report=True, article_quality=True,
                gates_enabled=True, run_experiments=False, allow_run=False,
                budget_mode="balanced", max_papers=8, section_words=800,
                context_chars=180000, power=False, power_step_timeout=180,
                max_run_seconds=1200, max_tokens=1000000)


def run_options(workflow: str, words: int, requests: int) -> dict:
    if workflow not in WORKFLOWS:
        raise ValueError("Choose one of the two Labs workflows.")
    if words not in (3000, 6000, 12000) or type(requests) is not int or not 20 <= requests <= 400:
        raise ValueError("The word target or model request limit is invalid.")
    return {**DEFAULTS, "task_kind": "survey" if workflow == WORKFLOWS[0] else "paper",
            "autonomous_web": workflow == WORKFLOWS[0],
            "article_words": words, "max_requests": requests}


def attach_text_files(paths, base: Path, current: list[str]) -> list[str]:
    """Stage only explicitly selected text, without overwriting workspace files."""
    pending = []
    for value in paths:
        path = Path(value)
        if path.suffix.lower() not in WS.TEXT_EXT:
            raise ValueError(f"Choose a text, CSV, JSON, or log file: {path.name}")
        with path.open("rb") as stream:
            data = stream.read(WS.MAX_READ_BYTES + 1)
        if len(data) > WS.MAX_READ_BYTES:
            raise ValueError(f"File exceeds the 2 MB limit: {path.name}")
        check_content((path.name, data.decode("utf-8-sig")))
        digest = hashlib.sha256(data).hexdigest()
        rel = f"notes/attached/{digest[:16]}-{path.name}"
        target = WS._jail(rel, base=base)
        if target.exists() and target.read_bytes() != data:
            raise ValueError(f"Attachment has changed: {path.name}")
        pending.append((rel, target, data))
    selected = list(dict.fromkeys(current + [rel for rel, _, _ in pending]))
    if len(selected) > 8:
        raise ValueError("A run supports up to 8 attachments.")
    for _, target, data in pending:
        if not target.exists():
            WS.atomic_write(target, data)
    return selected


class SaveNotice(QFrame):
    """Keep a secondary save failure actionable without restarting a study."""

    def __init__(self, run_task, parent=None):
        super().__init__(parent)
        self._run_task = run_task
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        self.message.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.message, 1)
        self.open_folder = QPushButton("Open folder")
        self.repair = QPushButton("Update history")
        self.repair.setToolTip("Verify this saved result and update recent history without calling a model.")
        self.repair.clicked.connect(self._repair)
        layout.addWidget(self.open_folder)
        layout.addWidget(self.repair)
        self.clear()

    def clear(self):
        self._target = None
        self.hide()

    def show_result(self, folder, record, *, reopened=False):
        self.clear()
        if not folder:
            return
        run_id, commit = record.get("run_id"), record.get("commit_id")
        pending = record.get("index_pending", False)
        if reopened and run_id and commit:
            try:
                row = storage.get_crew_run(run_id)
                pending = not row or row.get("commit_id") != commit
            except (OSError, ValueError, RuntimeError):
                pending = True
        if record.get("save_failed"):
            notice = str(record.get("save_error") or "Check available disk space and folder permissions.")
        elif pending and run_id and commit:
            self._target = (str(folder), run_id, commit)
            saved = "Report saved." if record.get("has_report") else "Run saved."
            notice = saved + " This result is missing from recent history."
        else:
            missing = [label for key, label in (
                ("header", "run list"), ("usage_report", "usage report"),
                ("readiness", "review summary"), ("diagnostics", "diagnostics"),
                ("reproduce", "reproduction guide"), ("lessons", "lessons"),
            ) if record.get(key + "_pending")]
            if not missing:
                return
            notice = "Result saved. Could not update " + ", ".join(missing) + "."
        self.message.setText(notice)
        self.repair.setVisible(self._target is not None)
        self.repair.setEnabled(True)
        self.show()

    def _repair(self):
        from .run_finalize import repair_index

        target = self._target
        if not target or not self.repair.isEnabled():
            return
        folder, run_id, commit_id = target
        self.repair.setEnabled(False)
        self.message.setText("Checking this saved report…")

        def success(_result):
            if self._target is target:
                self._target = None
                self.repair.hide()
                self.message.setText("Recent history updated. No model requests were sent.")

        def failed(reason):
            if self._target is target:
                self.repair.setEnabled(True)
                self.message.setText(f"Could not update recent history. {reason[:200]}")

        self._run_task(repair_index, success, folder, expected_run_id=run_id,
                       expected_commit_id=commit_id, modal=False, on_error=failed)


class LabsSetup(QFrame):
    workflowChanged = Signal(str)
    attachRequested = Signal()
    materialsRequested = Signal()
    removeRequested = Signal(str)
    retentionRequested = Signal()

    def __init__(self, question, parent=None):
        super().__init__(parent)
        self.setObjectName("labsSetup")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        intro = QHBoxLayout()
        title = self.study_title = QLabel("What do you want to research?")
        title.setObjectName("studyTitle")
        intro.addWidget(title, 1)
        self.guide = QPushButton("Hướng dẫn  /  Quick guide    F1")
        self.guide.setObjectName("guideLink")
        self.guide.setIcon(icon("book-open", "accent"))
        intro.addWidget(self.guide)
        layout.addLayout(intro)
        self.model_hint = QFrame()
        self.model_hint.setObjectName("setupNotice")
        notice = QHBoxLayout(self.model_hint)
        notice.setContentsMargins(14, 6, 8, 6)
        info = QLabel("Choose an OpenRouter model before starting. Local review works offline.")
        info.setObjectName("guideStep")
        info.setWordWrap(True)
        notice.addWidget(info, 1)
        self.choose_model = QPushButton("Choose model")
        self.choose_model.setObjectName("guideLink")
        notice.addWidget(self.choose_model)
        self.model_hint.hide()
        layout.addWidget(self.model_hint)
        self.choices = QButtonGroup(self)
        self.radios = {}
        self.workflow_descriptions = {}
        workflows = QHBoxLayout()
        workflows.setSpacing(8)
        for index, (key, title, description) in enumerate((
            (WORKFLOWS[0], "Research a topic", "Find sources, check evidence, and draft a report."),
            (WORKFLOWS[1], "Write from results", "Use your measurements, methods, and logs to draft a paper."),
        )):
            radio = QRadioButton(title)
            radio.setMinimumHeight(38)
            radio.setObjectName("labsWorkflow")
            radio.setToolTip(description)
            self.choices.addButton(radio, index)
            self.radios[key] = radio
            self.workflow_descriptions[key] = description
            workflows.addWidget(radio, 1)
        self.review_existing = QPushButton("Review existing manuscript")
        self.review_existing.setIcon(icon("check", "accent"))
        self.review_existing.setMinimumHeight(38)
        self.review_existing.setToolTip("Open a local draft in Reviewer without starting a research run.")
        workflows.addWidget(self.review_existing, 1)
        layout.addLayout(workflows)
        self.workflow_description = QLabel()
        self.workflow_description.setObjectName("hint")
        self.workflow_description.setWordWrap(True)
        layout.addWidget(self.workflow_description)
        selected = storage.get_setting("labs_workflow_v1", WORKFLOWS[0])
        selected = selected if isinstance(selected, str) and selected in WORKFLOWS else WORKFLOWS[0]
        self.radios[selected].setChecked(True)
        self.choices.idToggled.connect(lambda _, checked: self._changed() if checked else None)
        self.question_label = QLabel("Research question or task")
        self.question_label.setObjectName("menuName")
        self.question_label.setBuddy(question)
        layout.addWidget(self.question_label)
        self.question = question
        self._project_name = ""
        self._busy = False
        question.setPlaceholderText("Example: Compare two attention methods.")
        layout.addWidget(question)
        help_text = self.question_note = QLabel("State what you want to find out and define the scope. Reports are written in English.")
        help_text.setObjectName("hint")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        options = QHBoxLayout()
        options.setSpacing(8)
        self.attach = QPushButton("Attach files")
        self.attach.setIcon(icon("plus"))
        self.attach.setMinimumHeight(34)
        self.attach.clicked.connect(self.attachRequested)
        options.addWidget(self.attach)
        self.materials = QPushButton("Review materials")
        self.materials.setMinimumHeight(34)
        self.materials.clicked.connect(self.materialsRequested)
        options.addWidget(self.materials)
        self.limits_toggle = QPushButton("Limits")
        self.limits_toggle.setCheckable(True)
        self.limits_toggle.setMinimumHeight(34)
        self.limits_toggle.clicked.connect(self._toggle_limits)
        options.addWidget(self.limits_toggle)
        self.retention = QPushButton("Data && retention")
        self.retention.setObjectName("labsRetentionButton")
        self.retention.setMinimumHeight(34)
        self.retention.setToolTip("Review stored run data, retention and local diagnostics.")
        self.retention.clicked.connect(self.retentionRequested)
        options.addWidget(self.retention)
        options.addStretch(1)
        self.plan = QPushButton("Save idea && plan")
        self.plan.setObjectName("primary")
        self.plan.setMinimumHeight(34)
        options.addWidget(self.plan)
        layout.addLayout(options)
        self.attachment_note = QLabel()
        self.attachment_note.setTextFormat(Qt.PlainText)
        self.attachment_note.setWordWrap(True)
        self.attachment_note.setObjectName("hint")
        layout.addWidget(self.attachment_note)
        self.files_layout = QVBoxLayout()
        self.files_layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.files_layout)
        self.limits = QWidget()
        form = QFormLayout(self.limits)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.words = QComboBox()
        for number in (3000, 6000, 12000):
            self.words.addItem(f"{number:,} words", number)
        saved_words = self.words.findData(storage.get_setting("labs_words_v1", 3000))
        self.words.setCurrentIndex(max(0, saved_words))
        self.requests = QSpinBox()
        self.requests.setRange(20, 400)
        saved_requests = storage.get_setting("labs_requests_v1", 80)
        self.requests.setValue(saved_requests if type(saved_requests) is int and 20 <= saved_requests <= 400 else 80)
        form.addRow("Target length", self.words)
        form.addRow("Maximum model requests", self.requests)
        self.limits.setVisible(False)
        layout.addWidget(self.limits)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setObjectName("studyLimits")
        layout.addWidget(self.summary)
        resume = QHBoxLayout()
        resume.setSpacing(10)
        self.projects = QPushButton("Projects && library")
        self.saved_runs = QPushButton("Saved runs")
        self.open_history = QPushButton("Draft history")
        for button, symbol in ((self.projects, "folder-open"), (self.saved_runs, "refresh-cw"),
                               (self.open_history, "pencil")):
            button.setObjectName("resumeLink")
            button.setIcon(icon(symbol, "accent"))
            button.setMinimumHeight(36)
            resume.addWidget(button, 1)
        resume_title = QLabel("Continue your work")
        resume_title.setObjectName("sectionhead")
        layout.addSpacing(2)
        layout.addWidget(resume_title)
        layout.addLayout(resume)
        self.error = QLabel()
        self.error.setTextFormat(Qt.PlainText)
        self.error.setObjectName("labsSetupError")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        layout.insertWidget(1, self.error)
        layout.addStretch(1)
        self.words.currentIndexChanged.connect(self._limits_changed)
        self.requests.valueChanged.connect(self._limits_changed)
        self._limits_changed()
        self._update_workflow()

    def workflow(self):
        return WORKFLOWS[self.choices.checkedId()]

    def _changed(self):
        storage.set_setting("labs_workflow_v1", self.workflow())
        self._update_workflow()
        self.workflowChanged.emit(self.workflow())

    def show_project(self, name=""):
        self._project_name = name
        self._update_workflow()

    def _update_workflow(self):
        existing = self.workflow() == WORKFLOWS[1]
        linked = bool(self._project_name)
        self.study_title.setTextFormat(Qt.PlainText)
        self.study_title.setWordWrap(True)
        self.study_title.setText(self._project_name if linked else "What do you want to research?")
        self.plan.setText("Research plan" if linked else "Save idea && plan")
        self.question.setReadOnly(self._busy or linked)
        self.materials.setVisible(existing or linked)
        self.materials.setText("Edit in Materials" if linked else "Review materials")
        self.attach.setVisible(not existing and not linked)
        self.workflow_description.setText(self.workflow_descriptions[self.workflow()])
        self.question_label.setText("Writing question" if existing else "Research question or task")
        if linked:
            self.question_note.setText("This saved project supplies the question. Uncheck “Use this project” in Materials to return to your draft.")
            self.attachment_note.setText(f"Project: {self._project_name} · Review inputs and sharing in Materials.")
            return
        self.question.setPlaceholderText("Example: How does batch size affect the measured response time?"
                                         if existing else "Example: Compare two attention methods.")
        self.question_note.setText("Enter a question, then open Review materials to add results and save your project."
                                   if existing else "State what you want to find out and define the scope. Reports are written in English.")
        self.attachment_note.setText(
            "Approve observations and confirm sharing before you start."
            if existing else "Optional. The selected files are sent to the model when you start.")

    def _toggle_limits(self, opened):
        self.limits.setVisible(opened)
        self.limits_toggle.setText("Hide limits" if opened else "Limits")

    def _limits_changed(self, *_):
        storage.set_settings({"labs_words_v1": self.words.currentData(),
                              "labs_requests_v1": self.requests.value()})
        self.summary.setText(f"{self.words.currentData():,} words   ·   Up to {self.requests.value()} model requests"
                             f"   ·   {DEFAULTS['max_tokens']:,} tokens   ·   {DEFAULTS['max_run_seconds']//60} min"
                             "\nYou review the direction, sources, method and draft.")

    def show_error(self, message=""):
        self.error.setText(message)
        self.error.setVisible(bool(message))

    def show_files(self, files):
        while self.files_layout.count():
            child = self.files_layout.takeAt(0).widget()
            if child:
                child.deleteLater()
        for rel in files:
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(Path(rel).name)
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            layout.addWidget(label, 1)
            remove = QPushButton("Remove from this run")
            remove.setAccessibleName(f"Remove {Path(rel).name} from this run")
            remove.setToolTip("Uncheck this input for the run; the source file is not deleted.")
            remove.clicked.connect(lambda _=False, path=rel: self.removeRequested.emit(path))
            layout.addWidget(remove)
            self.files_layout.addWidget(row)

    def set_busy(self, busy):
        self._busy = busy
        self.question.setReadOnly(busy or bool(self._project_name))
        for control in (*self.radios.values(), self.attach, self.materials, self.limits):
            control.setEnabled(not busy)
        for index in range(self.files_layout.count()):
            self.files_layout.itemAt(index).widget().setEnabled(not busy)


@lru_cache(maxsize=1)
def _system_reduced_motion():
    if sys.platform == "win32":
        try:
            import ctypes
            enabled = ctypes.c_int(1)
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
                return not bool(enabled.value)
        except (AttributeError, OSError):
            pass
    return False


def reduced_motion():
    return bool(storage.get_setting("reduce_motion", False)
                or os.environ.get("AI_LABS_REDUCE_MOTION") == "1"
                or _system_reduced_motion())


class AgentIndicator(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "idle"
        self.angle = 0
        self.setFixedSize(28, 28)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)

    def _tick(self):
        self.angle = (self.angle + 360 * 33 / 1100) % 360
        self.update()

    def set_state(self, state):
        self.state = state
        self.timer.stop()
        if state == "running" and self.isVisible() and not reduced_motion():
            self.timer.start()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.set_state(self.state)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = {"running": "#B48A20", "succeeded": "#2E704F", "error": "#A34444"}.get(self.state, "#657487")
        painter.setPen(QPen(QColor(color), 2, Qt.SolidLine, Qt.RoundCap))
        if self.state == "running":
            painter.drawArc(QRectF(4, 4, 20, 20), int(-self.angle * 16), 250 * 16)
        elif self.state == "succeeded":
            painter.drawLine(6, 14, 11, 19)
            painter.drawLine(11, 19, 22, 7)
        elif self.state == "error":
            painter.drawEllipse(QRectF(4, 4, 20, 20))
            painter.drawLine(14, 8, 14, 14)
            painter.drawPoint(14, 19)
        elif self.state == "paused":
            painter.drawLine(10, 7, 10, 21)
            painter.drawLine(18, 7, 18, 21)
        else:
            painter.drawEllipse(QRectF(4, 4, 20, 20))
            if self.state == "waiting":
                painter.drawLine(14, 8, 14, 14)
                painter.drawLine(14, 14, 18, 16)


class AgentRow(QWidget):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("labsAgentRow")
        self.state = "idle"
        self._fill = QColor("#FFFFFF")
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(180)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self._set_fill)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(12)
        self.indicator = AgentIndicator()
        layout.addWidget(self.indicator, 0, Qt.AlignTop)
        body = QVBoxLayout()
        body.setSpacing(2)
        self.title = QLabel(title)
        self.title.setWordWrap(True)
        self.title.setObjectName("labsAgentTitle")
        self.description = QLabel("Not started")
        self.description.setWordWrap(True)
        self.description.setTextFormat(Qt.PlainText)
        body.addWidget(self.title)
        body.addWidget(self.description)
        layout.addLayout(body, 1)

    def _set_fill(self, value):
        self._fill = QColor(value)
        self.update()

    def set_state(self, state, detail=""):
        self.state = state
        self.indicator.set_state(state)
        labels = {"idle": "Not started", "running": "In progress", "succeeded": "Complete",
                  "error": "Failed", "waiting": "Awaiting your review", "paused": "Stopped"}
        self.description.setText(labels[state] + (f" · {detail}" if detail else ""))
        self.setAccessibleName(self.title.text() + ": " + self.description.text())
        target = QColor({"succeeded": "#CAF1D8", "error": "#F6ECEC"}.get(state, "#FFFFFF"))
        self.animation.stop()
        if self.isVisible() and not reduced_motion():
            self.animation.setStartValue(self._fill)
            self.animation.setEndValue(target)
            self.animation.start()
        else:
            self._set_fill(target)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._fill)
        painter.drawRoundedRect(QRectF(self.rect()), 8, 8)


class AgentProgress(QWidget):
    NODE_PHASE = {"manager": 0, "literature": 1, "data": 1, "evidence": 2,
                  "verify": 2, "synthesizer": 2, "design": 2, "critic": 2,
                  "experiment": 2, "analysis": 2, "imported_analysis": 2,
                  "idea": 2, "writer": 3, "reviewer": 3}
    GATE_PHASE = {"research_plan": 0, "literature": 1, "plan": 2, "quality": 3}

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.rows = [AgentRow(title) for title in ("Direction", "Sources", "Method", "Draft")]
        for row in self.rows:
            layout.addWidget(row)
        self.active = {}
        self.last_phase = None
        self.failed_phases = set()

    def reset(self):
        self.active.clear()
        self.failed_phases.clear()
        self.last_phase = None
        for row in self.rows:
            row.set_state("idle")

    def restore(self, progress):
        completed = progress.get("completed_nodes") or []
        for node in ("manager", "literature", "critic", "reviewer"):
            if node in completed:
                self.rows[self.NODE_PHASE[node]].set_state("succeeded", "Saved progress")
        pending = progress.get("pending_gates") or []
        if pending:
            self.gate(pending[0])

    def activity(self, node, state, title=""):
        if node not in self.NODE_PHASE:
            return
        phase = self.NODE_PHASE[node]
        self.last_phase = phase
        if state == "running":
            self.failed_phases.discard(phase)
            self.active[node] = title
        else:
            self.active.pop(node, None)
            if state == "error":
                self.failed_phases.add(phase)
        peers = [name for key, name in self.active.items() if self.NODE_PHASE[key] == phase]
        next_state = "error" if phase in self.failed_phases else "running" if peers else state
        self.rows[phase].set_state(next_state,
                                   ", ".join(peers) if peers else title)

    def gate(self, stage, state="waiting"):
        self.active.clear()
        for row in self.rows:
            if row.state == "running":
                row.set_state("paused")
        if stage in self.GATE_PHASE:
            self.rows[self.GATE_PHASE[stage]].set_state(state)

    def finish(self, state):
        self.active.clear()
        for row in self.rows:
            if row.state == "running" or (row.state == "waiting" and state in ("paused", "error")):
                row.set_state(state)
        if state == "error" and not self.failed_phases and self.last_phase is not None:
            self.rows[self.last_phase].set_state("error")
