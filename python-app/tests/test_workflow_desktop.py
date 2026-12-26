"""Offline regression coverage for the Workflow page and its two approval gates."""
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from core.workflow_v1 import STEP_ORDER, StepStatus, can_enter_step, new_workflow
from core.workflow_store import WorkflowStore
from core.workflow_engine import ResearchFlowEngine
from core.llm_router import LLMRouter
from test_workflow_engine import _make_full_mock_transport

IDEA, NOVELTY, LITERATURE, GAP, METHOD, DESIGN, PLAN, RESULTS, STATS, DRAFT, REVIEW, SIGN, EXPORT = STEP_ORDER


def papers(*args):
    return [{"id": "one", "title": "Sparse Attention Benchmark 2025"}]


@pytest.fixture
def plan(tmp_path):
    transport, _ = _make_full_mock_transport()
    engine = ResearchFlowEngine(router=LLMRouter(transport=transport), search_fn=papers,
                                store=WorkflowStore(tmp_path / "db"))
    state = new_workflow(run_id="test", workspace_id="default", title="One")
    return engine, engine.run_until_pause(engine.submit_idea(state, idea_text="Sparse attention"))


def test_reject_reopens_method_and_keeps_discovery(plan):
    engine, state = plan
    rejected = engine.approve_gate(state, PLAN, approved=False, note="Add control")
    assert rejected.current_step == METHOD
    assert all(rejected.steps[k] == state.steps[k] for k in STEP_ORDER[:4])
    assert not can_enter_step(rejected, RESULTS)[0]
    assert rejected.steps[DESIGN].status == StepStatus.STALE


def test_gate_checks_contents_and_not_just_cached_digest(plan):
    engine, state = plan
    state = engine.approve_gate(state, PLAN, approved=True)
    state.steps[GAP].payload["primary_gap"] = "Changed"
    assert not can_enter_step(state, RESULTS)[0]


def test_screening_numbers_come_from_candidates(plan):
    _, state = plan
    data = state.steps[LITERATURE].payload
    assert data["total_found"] == len(data["papers"]) == 1
    assert data["excluded_reasons"] == {}


def test_search_deduplicates_with_real_metadata_adapters(monkeypatch):
    from core.workflow_search import LiteratureSearch
    from test_idea_search import response
    from unittest.mock import Mock
    import requests

    send = Mock(side_effect=response)
    monkeypatch.setattr(requests, "get", send)
    search = LiteratureSearch("urban tree canopy", lambda: False)
    result = search("urban tree canopy", 10)
    assert len(result) == len({row["title"] for row in result}) == 2
    assert send.call_count == 4


def test_arxiv_fallback_bounded_and_cancellable(monkeypatch):
    from core.workflow_search import LiteratureSearch
    from core.llm_router import RouterCancelled
    import requests

    calls = []
    def response(url, **kwargs):
        calls.append(url)
        r = requests.Response()
        r.status_code = 200
        r._content_consumed = True
        r._content = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                      b'<id>https://arxiv.org/abs/2301.12345</id><title>Tree canopy</title>'
                      b'</entry></feed>') if 'arxiv' in url else b'{}'
        return r

    monkeypatch.setattr(requests, "get", response)
    monkeypatch.setattr("core.services._polite_arxiv", lambda: None)
    search = LiteratureSearch("tree canopy", lambda: False)
    assert search("tree canopy", 10)[0]["source"] == "arXiv"
    assert 3 <= len(calls) <= 6
    calls.clear()
    with pytest.raises(RouterCancelled):
        LiteratureSearch("tree canopy", lambda: bool(calls))("tree canopy", 10)
    assert len(calls) == 1


@pytest.fixture
def qt(tmp_path, monkeypatch):
    import socket
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QEvent
    from core import config, storage, workspace

    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("Unexpected network"))
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(config, "storage_dir", lambda: tmp_path / "workspace")
    monkeypatch.setattr(workspace, "legacy_runs_dir", lambda: tmp_path / "legacy")
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(storage, "_credential", lambda _: "")
    app = QApplication.instance() or QApplication([])
    existing = set(app.topLevelWidgets())
    yield app
    for window in app.topLevelWidgets():
        if window not in existing and window.isWindow() and window.parent() is None:
            window.close()
            window.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()


def finish(qt, widget):
    assert widget._worker.wait(7000)
    qt.processEvents()
    assert not widget.busy


def test_main_navigation_and_workspace_isolation(qt, monkeypatch, tmp_path):
    from core import ui_main, workspace
    monkeypatch.setattr(ui_main.MainWindow, "_refresh_quota", lambda *_: None)
    win = ui_main.MainWindow(offline_check=True)
    win.resize(1280, 760)
    win.show()
    qt.processEvents()
    assert win.stack.currentWidget() == win.pages["workflow"]
    assert win.workflow._step_list.count() == 13
    assert win.workflow._run_btn.isVisible()
    win.workflow._title_edit.setText("First study")
    win.workflow._idea_edit.setPlainText("Sparse attention")
    win.workflow._save_idea_btn.click()
    win.workflow._run_btn.click()
    assert "API key" in win.workflow._status_lbl.text()
    win.nav["crew"].click()
    assert win.stack.currentWidget() == win.pages["crew"]
    win.nav["workflow"].click()
    assert win.workflow._title_edit.text() == "First study"
    monkeypatch.setattr(workspace, "active_base", lambda: tmp_path / "B")
    win._bind_workflow()
    assert not win.workflow._idea_edit.toPlainText()
    win.close()
    win.deleteLater()


def test_transition_never_blocks_input_or_survives_hiding(qt, monkeypatch):
    from PySide6.QtCore import QAbstractAnimation, Qt
    from PySide6.QtWidgets import QStackedWidget, QPushButton
    from core import loading_skeleton

    stack = QStackedWidget()
    stack.addWidget(QPushButton("A"))
    stack.addWidget(QPushButton("B"))
    overlay = loading_skeleton.PageTransition(stack)
    stack.show()
    qt.processEvents()
    assert not overlay.isVisible()
    monkeypatch.setattr(loading_skeleton, "use_animation", lambda _: True)
    stack.setCurrentIndex(1)
    assert overlay.isVisible() and overlay.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert stack.childAt(stack.rect().center()) == stack.currentWidget()
    stack.setCurrentIndex(0)
    overlay._fade.setCurrentTime(overlay._fade.duration())
    assert not overlay.isVisible()
    stack.setCurrentIndex(1)
    stack.hide()
    stack.show()
    assert not overlay.isVisible() and overlay._fade.state() == QAbstractAnimation.Stopped
    monkeypatch.setattr(loading_skeleton, "use_animation", lambda _: False)
    stack.setCurrentIndex(0)
    assert not overlay.isVisible()


def test_compact_step_navigation_and_reduced_motion(qt, tmp_path, monkeypatch):
    from PySide6.QtCore import QAbstractAnimation, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QScrollArea
    from core import workflow_v1_ui as ui

    panel = ui.WorkflowV1Widget(store=WorkflowStore(tmp_path / "db"), run_root=tmp_path)
    panel.resize(800, 320)
    panel.show()
    qt.processEvents()
    scroll = panel.findChild(QScrollArea, "workflowScroll")
    assert scroll.verticalScrollBar().maximum() > 0
    assert not scroll.horizontalScrollBar().maximum()
    scroll.ensureWidgetVisible(panel._save_idea_btn)
    assert scroll.verticalScrollBar().value() > 0
    assert panel._run_btn.isVisible() and panel._status_lbl.isHidden()
    panel._run_btn.click()
    assert panel._status_lbl.isVisible()
    steps = panel._step_list
    with monkeypatch.context() as enabled:
        enabled.setattr(ui, "use_animation", lambda _: True)
        QTest.keyClick(steps, Qt.Key_Down)
        assert scroll.verticalScrollBar().value() == 0
        assert steps._slide.state() == QAbstractAnimation.Running
        QTest.keyClick(steps, Qt.Key_Down)
        steps._slide.setCurrentTime(steps._slide.duration())
        assert steps.visualItemRect(steps.currentItem()).contains(steps._marker.geometry())
    monkeypatch.setenv("AI_LABS_REDUCE_MOTION", "1")
    QTest.keyClick(steps, Qt.Key_End)
    qt.processEvents()
    assert steps.currentRow() == 12 and steps._slide.state() == QAbstractAnimation.Stopped
    assert steps.visualItemRect(steps.currentItem()).contains(steps._marker.geometry())
    steps.scrollToTop()
    assert not steps._marker.isVisible()
    steps.scrollToBottom()
    assert steps._marker.isVisible()


def test_qt_reopen_edit_approve_and_invalidate(qt, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit
    from core.workflow_v1_ui import WorkflowV1Widget

    transport, calls = _make_full_mock_transport()
    def open_page():
        panel = WorkflowV1Widget(store=WorkflowStore(tmp_path / "db"), run_root=tmp_path,
                                 transport=transport, search_fn=papers)
        panel.show()
        return panel

    widget = open_page()
    widget._idea_edit.setPlainText("Sparse attention")
    widget._run_btn.click()
    assert not widget._new_btn.isEnabled()
    finish(qt, widget)
    assert widget._selected_step() == PLAN
    assert len(calls) == 5
    widget.close()
    widget = open_page()
    assert widget._selected_step() == PLAN and widget._approve_btn.isVisible()
    assert "plan_sha256" in widget._output_view.toPlainText()
    widget._reject_btn.click()
    assert widget._selected_step() == METHOD
    assert widget._edit_btn.isVisible()

    def edit():
        dialog = qt.activeModalWidget()
        dialog.findChildren(QPlainTextEdit)[1].setPlainText("New design")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
    QTimer.singleShot(0, edit)
    widget._edit_btn.click()
    assert widget._selected_step() == DESIGN
    widget._run_btn.click()
    finish(qt, widget)
    assert len(calls) == 6
    assert widget.state().budget.confirmed_http_attempts == 6
    widget._approve_btn.click()
    assert widget._selected_step() == RESULTS
    widget._step_list.setCurrentRow(3)
    QTimer.singleShot(0, edit)
    widget._edit_btn.click()
    state = widget.state()
    assert state.current_step == METHOD
    assert all(state.steps[k].status == StepStatus.STALE for k in [METHOD, DESIGN, PLAN])
    assert PLAN not in state.approvals
    assert not can_enter_step(state, RESULTS)[0]
    widget.close()


def test_novix_composer_modes_and_use_case_cards_populate_step_one(qt, tmp_path):
    from PySide6.QtWidgets import QLabel, QPushButton
    from core.workflow_v1_ui import WorkflowV1Widget

    widget = WorkflowV1Widget(store=WorkflowStore(tmp_path / "db"), run_root=tmp_path,
                              settings=lambda: None)
    widget.resize(1280, 760)
    widget.show()
    qt.processEvents()
    assert len(widget._use_case_cards) == 3
    assert set(widget._mode_buttons) == {"Deep Survey", "Idea Spark", "Method Design", "Auto Analysis"}
    # Removed clutter: no phase eyebrow / step title above Step 01 canvas, no footer budget / Model settings.
    pane_labels = [lbl.text() for lbl in widget._pane.findChildren(QLabel)]
    assert not any("STEP 01" in text or text == "Research Idea" for text in pane_labels)
    assert not any("requests" in lbl.text() and "tokens" in lbl.text() for lbl in widget.findChildren(QLabel))
    assert not any(btn.text() == "Model settings" for btn in widget.findChildren(QPushButton))
    widget._mode_buttons["Deep Survey"].click()
    assert "Deep Survey" in widget._ready_text.text()
    widget._use_case_cards[0].action.click()
    assert widget._title_edit.text() == "Sparse Attention Latency Study"
    assert "block-sparse" in widget._idea_edit.toPlainText().lower()
    assert widget._domain.text() == "Machine Learning Systems"
    assert widget._mode_buttons["Method Design"].isChecked()
    widget._save_idea_btn.click()
    assert widget.state().steps[IDEA].status == StepStatus.COMPLETED
    # Jenni-style Dark Studio toggle, collapsible Research Assistant pane & Export shortcut
    widget._dark_toggle.click()
    assert widget.property("jenniDark") is True
    widget._assist_toggle.click()
    assert not widget._assist_pane.isVisible()
    widget._export_jump_btn.click()
    assert widget._selected_step() == EXPORT
    widget.close()


def test_dark_studio_syncs_main_window_sidebar_and_restores_on_page_switch(qt, monkeypatch):
    from PySide6.QtGui import QColor
    from core import ui_design, ui_main

    monkeypatch.setattr(ui_main.MainWindow, "_refresh_quota", lambda *_: None)
    monkeypatch.setattr(ui_main, "enable_dark_title_bar", lambda *_: False)
    qt.setStyleSheet(ui_design.theme_stylesheet())
    win = ui_main.MainWindow(offline_check=True)
    win.resize(1360, 820)
    win.show()
    qt.processEvents()

    def sidebar_bg():
        img = win.sidebar.grab().toImage()
        dpr = img.devicePixelRatio()
        return img.pixelColor(round((win.sidebar.width() - 12) * dpr), round((win.sidebar.height() // 2) * dpr))

    assert not win.property("jenniDark")
    assert sidebar_bg() == QColor("#F8F8F8")

    win.workflow._dark_toggle.click()
    qt.processEvents()
    assert win.property("jenniDark") is True
    assert sidebar_bg() == QColor("#161618")

    win.nav["crew"].click()
    qt.processEvents()
    assert win.property("jenniDark") is False
    assert sidebar_bg() == QColor("#F8F8F8")

    win.nav["workflow"].click()
    qt.processEvents()
    assert win.property("jenniDark") is True
    assert sidebar_bg() == QColor("#161618")

    win.workflow._dark_toggle.click()
    qt.processEvents()
    assert win.property("jenniDark") is False
    assert sidebar_bg() == QColor("#F8F8F8")
    win.close()
    win.deleteLater()


def test_request_accounting_and_settings(qt, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core import workflow_runtime as runtime
    from core.workflow_v1_ui import WorkflowV1Widget
    from PySide6.QtWidgets import QMessageBox
    from core import budget

    settings = {"workflow_requests": 6, "workflow_tokens": 100000}
    monkeypatch.setattr(runtime.storage, "get_setting", lambda k, default="", **kw: settings.get(k, default))
    monkeypatch.setattr(runtime.storage, "get_model", lambda: "default:free")
    monkeypatch.setattr(runtime.storage, "get_openrouter_api_key", lambda: "synthetic-test-credential")
    monkeypatch.setattr(runtime.model_catalog, "assignments",
                        lambda: {"writer": "strong:free", "reviewer": "cheap:free"})
    monkeypatch.setattr(runtime.model_policy, "require_free_model",
                        lambda *a, **kw: SimpleNamespace(max_out=4096, context=128000))
    monkeypatch.setattr(QMessageBox, "exec", lambda _: QMessageBox.Yes)
    admitted = []
    monkeypatch.setattr(budget.BUDGET, "wait_slot", lambda *a, **kw: admitted.append(a[1]))
    monkeypatch.setattr(budget.BUDGET, "record", lambda *a, **kw: None)
    fake, calls = _make_full_mock_transport()

    def complete(messages, key, model, *, before_post, stats, **kw):
        before_post("test")
        stats.update(http_attempts=1, usage={"usage_complete": True, "prompt": 100, "total": 50})
        return fake(model, messages)["content"]

    monkeypatch.setattr(runtime.services, "chat_complete", complete)
    store = WorkflowStore(tmp_path / "db")
    widget = WorkflowV1Widget(store=store, run_root=tmp_path, workspace_base=tmp_path / "workspace",
                              search_fn=papers)
    widget._idea_edit.setPlainText("Sparse attention")
    widget._run_btn.click()
    finish(qt, widget)
    assert widget._selected_step() == PLAN, widget._status_lbl.text()
    assert admitted == ["cheap:free"] * 3 + ["strong:free"] * 2
    state = store.load_state(widget.state().run_id)
    assert state.budget.max_requests == 6 and state.budget.actual_tokens == 750
    assert state.budget.reserved_requests == state.budget.reserved_tokens == 0
    assert "synthetic-test-credential" not in state.model_dump_json()
    assert not any("synthetic-test-credential" in e.detail for e in store.list_events(state.run_id))
    widget.close()


def test_study_switch_search_and_delete(qt, tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QListWidget, QLineEdit, QMessageBox
    from core.workflow_v1_ui import WorkflowV1Widget

    store = WorkflowStore(tmp_path / "db")
    widget = WorkflowV1Widget(store=store, run_root=tmp_path)
    widget.show()
    for title in ("First", "Second"):
        widget._title_edit.setText(title)
        widget._idea_edit.setPlainText(title + " study")
        widget._save_idea_btn.click()
        if title == "First":
            widget._new_btn.click()
    assert store.count_runs() == 2
    def select():
        dialog = qt.activeModalWidget()
        dialog.findChild(QLineEdit).setText("First")
        results = dialog.findChild(QListWidget)
        if results.count() == 1:
            dialog.accept()
        else:
            dialog.reject()
    QTimer.singleShot(0, select)
    widget._open_btn.click()
    assert widget.state().title == "First"
    assert widget._idea_edit.toPlainText() == "First study"
    assert widget._selected_step() == NOVELTY
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    widget._delete_btn.click()
    assert store.count_runs() == 1
    assert store.list_runs()[0].title == "Second"
    assert not widget._idea_edit.toPlainText()
    widget.close()


def test_stop_and_reopen_preserves_completed_step(qt, tmp_path):
    from threading import Event
    from core.workflow_v1_ui import WorkflowV1Widget

    store = WorkflowStore(tmp_path / "db")
    entered, release = Event(), Event()
    transport, calls = _make_full_mock_transport()

    def delayed(*args, **kwargs):
        entered.set()
        release.wait(4)
        return transport(*args, **kwargs)

    widget = WorkflowV1Widget(store=store, run_root=tmp_path, transport=delayed, search_fn=papers)
    widget._idea_edit.setPlainText("Sparse attention")
    widget._run_btn.click()
    assert entered.wait(3)
    widget._stop_btn.click()
    release.set()
    finish(qt, widget)
    state = store.load_state(widget.state().run_id)
    assert state.steps[NOVELTY].status == StepStatus.COMPLETED
    assert state.current_step == LITERATURE
    assert len(calls) == state.budget.confirmed_http_attempts == 1
    widget._run_btn.click()
    finish(qt, widget)
    assert widget.state().current_step == PLAN
    assert widget.state().budget.confirmed_http_attempts == len(calls) == 5
    widget.close()


def test_title_change_invalidates_old_receipt(plan):
    engine, state = plan
    approved = engine.approve_gate(state, PLAN, approved=True)
    approved.title = "New title"
    assert not can_enter_step(approved, RESULTS)[0]
    updated = engine.submit_idea(approved, idea_text="Sparse attention")
    assert PLAN not in updated.approvals
    assert updated.current_step == NOVELTY


@pytest.mark.parametrize("fmt", ["csv", "json"])
def test_review_columns_and_analyze_offline(qt, tmp_path, fmt, plan, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QFileDialog, QTableWidget
    from core.workflow_v1_ui import WorkflowV1Widget
    engine, state = plan
    engine.approve_gate(state, PLAN, approved=True)
    path = tmp_path / ("table." + fmt)
    rows = [dict(group="AB"[i % 2], score=i, index=i+1, ignored="unused") for i in range(14)]
    path.write_text(json.dumps(rows) if fmt == "json" else
                    "group,score,index,ignored\n" + "".join(
                        f"{r['group']},{r['score']},{r['index']},unused\n" for r in rows), encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
    widget = WorkflowV1Widget(store=engine.store, run_root=tmp_path, workspace_base=tmp_path / "workspace")
    widget.show()
    def select_columns():
        dialog = qt.activeModalWidget()
        if dialog.findChild(QTableWidget).rowCount() != 10 or dialog.metric.currentText() != "score":
            dialog.reject()
            return
        dialog.group.setCurrentText("group")
        dialog.x.setCurrentText("index")
        dialog.confirm.click()
    QTimer.singleShot(0, select_columns)
    widget._import_csv_btn.click()
    assert widget._selected_step() == STATS
    assert "ignored" not in widget.state().steps[RESULTS].payload["rows"][0]
    widget._run_btn.click()
    finish(qt, widget)
    assert widget._selected_step() == DRAFT
    assert widget.state().steps[STATS].payload["total_rows"] == 14
    assert widget.state().budget.confirmed_http_attempts == 5
    widget.close()


def test_bad_table_columns_are_blocked(qt, tmp_path):
    from core.workflow_import import ImportDialog, read_table
    path = tmp_path / "data.csv"
    path.write_text("a,b\nNaN,1\n,2\n")
    dialog = ImportDialog(*read_table(path))
    assert dialog.metric.currentText() == "b"
    dialog.metric.setCurrentText("a")
    assert not dialog.confirm.isEnabled()
    assert "2 rows" in dialog.info.text()
    path.write_text("a,a\n1,2\n")
    with pytest.raises(ValueError):
        read_table(path)
    dialog.close()


def test_ui_review_diff_and_export_use_the_signed_revision(qt, tmp_path, plan):
    import hashlib
    from core.workflow_v1_ui import WorkflowV1Widget
    engine, state = plan
    approved = engine.approve_gate(state, PLAN, approved=True)
    with_data = engine.submit_results(approved, rows=[{"y": 1}, {"y": 2}, {"y": 4}], metric_col="y")
    engine.run_until_pause(with_data)
    widget = WorkflowV1Widget(store=engine.store, run_root=tmp_path)
    assert widget._selected_step() == SIGN
    widget._step_list.setCurrentRow(8)
    assert "Mean" in widget._output_view.toPlainText()
    widget._step_list.setCurrentRow(10)
    assert "Revised Manuscript" in widget._output_view.toPlainText()
    widget._view_mode.setCurrentIndex(2)
    assert "+# Revised Manuscript" in widget._output_view.toPlainText()
    assert widget._view_mode.count() == 5
    widget._view_mode.setCurrentIndex(3)
    assert "Clarify sample size" in widget._output_view.toPlainText()
    widget._step_list.setCurrentRow(11)
    widget._approve_btn.click()
    assert widget._selected_step() == EXPORT
    widget._run_btn.click()
    finish(qt, widget)
    export = tmp_path / "test" / "export"
    tex = (export / "manuscript.tex").read_text("utf-8")
    assert "Revised Manuscript" in tex and "Drafted content" not in tex
    receipt = json.loads((export / "workflow_receipt.json").read_text("utf-8"))
    assert receipt["export_sha256"] == hashlib.sha256((export / "report.md").read_bytes()).hexdigest()
    widget.close()
