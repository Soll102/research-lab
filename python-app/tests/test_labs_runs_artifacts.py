"""UI-02 offline tests: bounded run browser and on-demand artifact reads.

Uses a minimal Labs-only window and disposable profile, with no network, real
credentials, or user workspace.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["NEWSREPORTS_NO_AUTO_MODEL_REFRESH"] = "1"
_TEMP_ROOT = tempfile.TemporaryDirectory(prefix="labs-runs-artifacts-")
_ROOT = Path(_TEMP_ROOT.name)
for _name, _sub in (("LOCALAPPDATA", "local"), ("APPDATA", "roaming"),
                    ("USERPROFILE", "home"), ("HOME", "home"), ("TEMP", "temp"), ("TMP", "temp")):
    os.environ[_name] = str(_ROOT / _sub)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_real_read_text = Path.read_text


def _read_without_secrets(path, *args, **kwargs):
    if path.name == ".env":
        raise PermissionError("Offline UI tests do not read .env")
    return _real_read_text(path, *args, **kwargs)


_secret_guard = patch.object(Path, "read_text", _read_without_secrets)
_secret_guard.start()
from core import config, storage, ui_design, ui_main, workspace  # noqa: E402
_secret_guard.stop()

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QPushButton, QStackedWidget, QWidget,
)

APP = QApplication.instance() or QApplication([])
ui_design.configure_typography(APP)
APP.setStyleSheet(ui_design.theme_stylesheet(True))
ui_main._ensure_pdf_fonts(APP)


class QuietHUD(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(235)

    def set_active(self, on):
        self.active = on


class RunsWindow(ui_main.MainWindow):
    def __init__(self):
        self.benchmark_tools = None
        QMainWindow.__init__(self)
        self._workers = []
        self.nav = {}
        root = QWidget()
        self.setCentralWidget(root)
        row = QHBoxLayout(root)
        self.sidebar = QWidget()
        self.sidebar.setFixedWidth(160)
        row.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        row.addWidget(self.stack, 1)
        self.pages = {"crew": self._build_crew_page(), "news": QWidget()}
        for page in self.pages.values():
            self.stack.addWidget(page)
        self._set_page("crew")
        self.resize(1500, 800)
        self.show()
        APP.processEvents()

    def showEvent(self, event):
        QMainWindow.showEvent(self, event)


def wait_until(predicate, timeout=6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    APP.processEvents()
    return bool(predicate())


class RunsAndArtifactsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=_ROOT)
        self.base = Path(self.temp.name)
        secrets = {}
        backend = SimpleNamespace(
            get=lambda name: secrets.get(name, ""),
            set=secrets.__setitem__,
            delete=lambda name: secrets.pop(name, None),
        )
        self.patches = [
            patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden")),
            patch.object(storage, "_db_path", return_value=self.base / "store.json"),
            patch.object(storage, "_CREDENTIAL_BACKEND", backend),
            patch.object(config, "storage_dir", return_value=self.base / "workspace"),
            patch.object(workspace, "legacy_runs_dir", return_value=self.base / "legacy"),
            patch.object(ui_main, "TokenHUD", QuietHUD),
            patch.object(ui_main.budget, "FREE_MODELS", dict(ui_main.budget._BUNDLED_FREE_MODELS)),
            patch.object(ui_main.budget, "ROLE_MODELS", {
                role: list(models) for role, models in ui_main.budget._DEFAULT_ROLE_MODELS.items()}),
            patch.object(ui_main.MainWindow, "_refresh_quota"),
            patch.object(ui_main.budget.BUDGET, "snapshot", return_value={
                "calls": 0, "cap": 1000, "crew_remaining": 950, "chat_reserve": 50}),
            patch.object(ui_main.budget.BUDGET, "remaining", return_value=950),
        ]
        for item in self.patches:
            item.start()
        storage.set_setting("openrouter_key", "offline-test-key")
        self.windows = []

    def tearDown(self):
        from PySide6.QtCore import QEvent
        for window in self.windows:
            if hasattr(window, "_workers"):
                wait_until(lambda w=window: not any(x.isRunning() for x in w._workers), timeout=3.0)
            window.close()
            window.deleteLater()
            APP.sendPostedEvents(window, QEvent.DeferredDelete)
        APP.processEvents()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def window(self):
        win = RunsWindow()
        self.windows.append(win)
        return win

    def make_run(self, name, *, question="Saved question", status="needs_review",
                 execution_status="complete", project_id="", task_kind="survey",
                 run_id=None, attempt_id=None, report=None, artifacts=None, pending_gates=None):
        path = self.base / "workspace" / "runs" / name
        path.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema": 1, "task_kind": task_kind, "question": question,
            "status": status, "execution_status": execution_status,
            "has_report": bool(report),
        }
        if project_id:
            manifest["project_id"] = project_id
        if pending_gates is not None:
            manifest["pending_gates"] = list(pending_gates)
        if run_id:
            manifest["id"] = run_id
            manifest["run_id"] = run_id
        if attempt_id:
            manifest["attempt_id"] = attempt_id
        if report is not None:
            (path / "08_report.md").write_text(report, encoding="utf-8")
        for filename, text in (artifacts or {}).items():
            target = path / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        (path / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def open_runs_tab(self, win):
        win.labs_tools.setCurrentIndex(
            next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == "Runs"))
        APP.processEvents()

    def test_status_label_shared_across_list_filter_and_detail(self):
        from core.run_presentation import status_label
        cases = [
            ("run-0005-await", {"status": "awaiting_approval", "execution_status": "awaiting_approval",
                                "pending_gates": ["literature"]}, "Awaiting approval"),
            ("run-0004-review", {"status": "needs_review", "execution_status": "complete"},
             "Complete · needs review"),
            ("run-0003-reviewed", {"status": "ok", "execution_status": "complete"}, "Complete · reviewed"),
            ("run-0002-failed", {"status": "error", "execution_status": "error"}, "Failed"),
            ("run-0001-paused", {"status": "paused", "execution_status": "paused"}, "Paused"),
        ]
        paths = {}
        for name, values, _expected in cases:
            paths[name] = self.make_run(name, question=f"Question for {name}", **values)
        win = self.window()
        self.open_runs_tab(win)
        self.assertEqual(len(win._labs_runs_all), len(cases))
        for name, _values, expected in cases:
            header = win._labs_run_header(paths[name])
            self.assertEqual(status_label(header), expected)
            combo_index = win.cbo_labs_runs.findData(str(paths[name]))
            self.assertGreaterEqual(combo_index, 0)
            self.assertTrue(win.cbo_labs_runs.itemText(combo_index).startswith(expected + " · "))
            status_choices = [win.cbo_labs_runs_status.itemText(i)
                              for i in range(win.cbo_labs_runs_status.count())]
            self.assertIn(expected, status_choices)
            win.cbo_labs_runs.setCurrentIndex(combo_index)
            self.assertIn(expected, win.lbl_labs_run.text())
        # Filter by the shared text label, not a separate status taxonomy.
        target = win.cbo_labs_runs_status.findData("Failed")
        self.assertGreaterEqual(target, 0)
        win.cbo_labs_runs_status.setCurrentIndex(target)
        self.assertEqual(win.cbo_labs_runs.count(), 1)
        self.assertEqual(win.cbo_labs_runs.currentData(), str(paths["run-0002-failed"]))
        self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 1 · 1 matching run")

    def test_terminal_run_banner_is_hidden_on_home_and_unrelated_project_but_not_live(self):
        from research_fixtures import project_fixture
        win = self.window()
        base = workspace.ensure_layout()
        project_fixture(base)
        run = self.make_run("run-stopped-context", status="stopped", execution_status="stopped")
        win._crew_run_dir = str(run)
        win._show_labs_result(0)
        win._set_crew_run_status("warning", "Research task stopped.")
        win.save_notice.show_result(str(run), {"save_failed": True, "save_error": "Fixture save error"})
        win._update_labs_navigation()
        self.assertTrue(win.lbl_crew_run_status.isVisible())
        self.assertTrue(win.save_notice.isVisible())
        notice = "User pressed Stop at an approval gate · 2 confirmed HTTP · tokens unknown"
        win._crew_completion_notice_text = notice
        win.statusBar().showMessage(notice)
        win._show_home()
        self.assertTrue(win.lbl_crew_run_status.isHidden())
        self.assertTrue(win.save_notice.isVisible())
        self.assertIn("Run run-stopped-context:", win.save_notice.message.text())
        self.assertNotEqual(win.statusBar().currentMessage(), notice)
        row = next(win.study_home.projects.topLevelItem(i)
                   for i in range(win.study_home.projects.topLevelItemCount())
                   if win.study_home.projects.topLevelItem(i).text(0) == "example")
        win.study_home.projects.setCurrentItem(row)
        win.study_home.open_selected.click()
        self.assertTrue(win.study.linked)
        self.assertTrue(win.lbl_crew_run_status.isHidden())
        win.study.go(3)
        self.assertTrue(win.lbl_crew_run_status.isHidden())
        win.statusBar().showMessage("Independent project feedback")
        win._show_home()
        self.assertEqual(win.statusBar().currentMessage(), "Independent project feedback")
        win._show_labs_result(0)
        self.assertTrue(win.lbl_crew_run_status.isVisible())
        self.assertIn("Research task stopped", win.lbl_crew_run_status.text())
        self.assertTrue(win.save_notice.isVisible())
        win._show_home()
        win.btn_crew_stop.show()
        win._set_crew_run_status("running", "Agents are working on the research task.")
        self.assertTrue(win.lbl_crew_run_status.isVisible())
        win._set_crew_run_status("error", "Active task failure")
        self.assertTrue(win.lbl_crew_run_status.isVisible())
        win.btn_crew_stop.hide()
        win._set_crew_run_status("idle", "Ready")

    def test_saved_stopped_gate_and_exact_live_resume_are_distinct(self):
        from core import crew_protocol, run_presentation, run_spec
        win = self.window()
        base = workspace.ensure_layout()
        run = self.make_run("run-stop-gate", status="stopped", execution_status="stopped",
                            pending_gates=["research_plan"])
        other = self.make_run("run-other-stop", status="stopped", execution_status="stopped",
                              pending_gates=["literature"])
        checkpoint = {"schema": 1, "workflow_version": crew_protocol.WORKFLOW_VERSION,
                      "workspace_id": run_spec.initialize_workspace_identity(base),
                      "workspace_root": str(base), "status": "awaiting_approval",
                      "gates_required": True, "options": {"task_kind": "survey"},
                      "progress": {"phase": "layers", "pending_gates": ["research_plan"]},
                      "production_budget": {"requests": 2, "max_requests": 6}}
        (run / "context").mkdir()
        marker = run / "context" / "resume.json"
        marker.write_text(json.dumps(checkpoint), encoding="utf-8")
        original_manifest = (run / "run.json").read_bytes()
        original_checkpoint = marker.read_bytes()
        self.open_runs_tab(win)
        idx = win.cbo_labs_runs_status.findData("Stopped")
        self.assertGreaterEqual(idx, 0)
        win.cbo_labs_runs_status.setCurrentIndex(idx)
        self.assertEqual(win.cbo_labs_runs.count(), 2)
        win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(run)))
        self.assertTrue(win.cbo_labs_runs.currentText().startswith("Stopped · Research direction gate pending"))
        self.assertIn("Stopped · Research direction gate pending", win.lbl_labs_run.text())
        self.assertTrue(win.btn_labs_resume.isEnabled(), win.lbl_labs_run.text())
        self.assertEqual(run_presentation.status_label({
            "execution_status": "failed", "status": "awaiting_approval",
            "pending_gates": ["research_plan"]}), "Failed")
        self.assertEqual(run_presentation.status_label({
            "execution_status": "awaiting_approval", "pending_gates": ["research_plan"]}), "Awaiting approval")

        # The worker is simulated; this test exercises Qt Saved runs refresh and
        # no model, gate decisions or on-disk state transitions take place.
        win._crew_worker = SimpleNamespace(isRunning=lambda: True)
        win._crew_stop_flag = {"stop": False}
        win._crew_run_dir = str(run)
        win._labs_pending_gate = "research_plan"
        win.gate_panel.show()
        try:
            win._refresh_labs_runs(select_run=str(run))
            self.assertTrue(win.cbo_labs_runs.currentText().startswith(
                "Awaiting approval · Research direction gate pending"))
            self.assertIn("Awaiting approval · Research direction gate pending", win.lbl_labs_run.text())
            self.assertFalse(win.btn_labs_resume.isEnabled())
            other_row = next(row for row in win._labs_runs_all if row["path"] == str(other))
            self.assertEqual(other_row["status"], "Stopped")
            self.assertIn("Literature screening gate pending", other_row["label"])
        finally:
            win._crew_stop_flag["stop"] = True
            win.gate_panel.hide()
            with patch.object(win, "sender", return_value=win._crew_worker):
                win._release_labs_worker()
        self.assertIsNone(win._crew_worker)
        self.assertTrue(win.cbo_labs_runs.currentText().startswith("Stopped · Research direction gate pending"))
        self.assertTrue(win.btn_labs_resume.isEnabled(), win.lbl_labs_run.text())
        self.assertEqual((run / "run.json").read_bytes(), original_manifest)
        self.assertEqual(marker.read_bytes(), original_checkpoint)

    def test_search_includes_question_tail_and_keeps_the_run_label_compact(self):
        from core import run_finalize
        question = "Long question " * 40 + "Tín hiệu\n  cuối 🧪"
        folder = self.make_run("run-search")
        run_finalize.finalize_run(folder, {"id": folder.name, "question": question,
                                         "steps": [{"output": "x" * 150000}]})
        self.make_run("run-legacy", question=question)
        self.make_run("run-unrelated", question="Long question " * 40)
        win = self.window()
        self.open_runs_tab(win)
        with patch.object(ui_main.MainWindow, "_labs_run_header", side_effect=AssertionError):
            win.txt_labs_runs_search.setText("TÍN HIỆU cuối 🧪")
            self.assertEqual(win.cbo_labs_runs.count(), 2)
            self.assertEqual({r["name"] for r in win._labs_runs_filtered}, {"run-search", "run-legacy"})
            self.assertNotIn("cuối", win.cbo_labs_runs.currentText())
            win.txt_labs_runs_search.clear()
            self.assertEqual(win.cbo_labs_runs.count(), 3)

    def test_legacy_shortened_header_loads_on_search_without_rewriting_history(self):
        from core import run_finalize, research_project
        folder = self.make_run("run-old")
        run_finalize.finalize_run(folder, {"id": folder.name, "question": "Topic " * 100 + "needle",
                                         "steps": [{"output": "x" * 150000}]})
        path = folder / "run_header.json"
        header = json.loads(path.read_bytes())
        for key in ("question_bytes", "question_sha256", "sha256"):
            header.pop(key)
        header["sha256"] = research_project.sha(header)
        before = json.dumps(header).encode()
        path.write_bytes(before)
        win = self.window()
        self.open_runs_tab(win)
        self.assertNotIn("needle", win._labs_runs_all[0]["question"])
        self.assertIsNone(getattr(win, "_catalog_cancel", None))
        win.txt_labs_runs_search.setText("needle")
        self.assertTrue(wait_until(lambda: win.cbo_labs_runs.currentData() == str(folder)))
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("needle", win._labs_runs_all[0]["question"])

    def test_deferred_catalog_refresh_drops_previous_selection_and_uses_current_filter(self):
        folder = self.make_run("run-large", question="Legacy " * 20000 + "latest")
        win = self.window()
        with patch.object(win, "_run") as start:
            self.open_runs_tab(win)
            fn, first, pending, cancel = start.call_args.args
            self.assertIn("Loading older runs", win.lbl_labs_runs_page.text())
            old = fn(pending, cancel)
            self.make_run("run-large", question="Legacy " * 20000 + "new-tail")
            win._refresh_labs_runs()
            self.assertTrue(cancel.is_set())
            win.txt_labs_runs_search.setText("new-tail")
            self.assertEqual(start.call_count, 2)
            fn, second, pending, cancel = start.call_args.args
            second(fn(pending, cancel))
            first(old)
            self.assertEqual(win.cbo_labs_runs.currentData(), str(folder))
            self.assertTrue(win._labs_runs_all[0]["question"].endswith("new-tail"))
            self.assertNotIn("Loading older runs", win.lbl_labs_runs_page.text())

    def test_leaving_runs_cancels_metadata_and_replaced_attempt_cannot_update_detail(self):
        folder = self.make_run("run-late", question="Large question " * 12000)
        win = self.window()
        with patch.object(win, "_run") as start:
            self.open_runs_tab(win)
            _, loaded, _, cancel = start.call_args.args
            win.labs_tools.setCurrentIndex(0 if win.labs_tools.currentIndex() else 1)
            self.assertTrue(cancel.is_set())
            loaded({str(folder): {"question": "late result"}})
            self.assertNotIn("late result", win._labs_runs_all[0]["question"])
            win._crew_run_dir = str(folder)
            win._crew_question = "original"
            win._labs_run_headers[str(folder)] = {"attempt_id": "original"}
            win._load_labs_run_detail(str(folder), win._crew_open_seq)
            callback = start.call_args.args[1]
            callback({"attempt_id": "other", "question": "replacement"})
            self.assertEqual(win._crew_question, "original")

    def test_leaving_runs_for_results_or_sidebar_discards_catalog(self):
        folder = self.make_run("run-old", question="Pending " * 20000)
        win = self.window()
        with patch.object(win, "_run") as start:
            self.open_runs_tab(win)
            _, loaded, _, cancel = start.call_args.args
            win._show_labs_result(1)
            self.assertTrue(cancel.is_set())
            loaded({str(folder): {"question": "stale"}})
            self.assertNotIn("stale", win._labs_runs_all[0]["question"])
            win._show_labs_tool(win.labs_runs_page)
            _, loaded, _, cancel = start.call_args.args
            win._set_page("news")
            self.assertTrue(cancel.is_set())
            win._set_page("crew")
            self.assertEqual(start.call_count, 3)
            loaded({str(folder): {"question": "stale"}})
            self.assertNotIn("stale", win._labs_runs_all[0]["question"])

    def test_refresh_invalidates_late_detail_without_attempt_id(self):
        folder = self.make_run("run-replaced", question="Pending " * 20000)
        win = self.window()
        with patch.object(win, "_run") as start:
            self.open_runs_tab(win)
            win.btn_labs_open_run.click()
            detail_ready = start.call_args.args[1]
            self.make_run(folder.name, question="Replacement")
            win._show_labs_tool(win.labs_runs_page)
            detail_ready({"question": "Old result", "task_kind": "paper"})
            self.assertEqual(win._labs_runs_all[0]["question"], "Replacement")
            self.assertNotEqual(win._crew_question, "Old result")

    def test_same_run_name_in_two_workspaces_never_reuses_previous_draft(self):
        from labs_sprint_fixtures import make_sprint_projects
        a, b = make_sprint_projects(self.base)
        for project in (a, b):
            folder = project.base / "runs" / "run-shared"
            folder.mkdir(parents=True)
            (folder / "run.json").write_text(json.dumps({
                "schema": 1, "project_id": project.project_id, "question": project.question,
                "task_kind": "paper", "status": "needs_review", "has_report": True,
            }), encoding="utf8")
            (folder / "08_report.md").write_bytes(project.draft.encode())
        win = self.window()
        for project in (a, b, a):
            workspace.set_root(project.base)
            win._workspace_changed()
            self.assertEqual(win._crew_report, "")
            win._show_labs_tool(win.labs_runs_page)
            self.assertEqual(win.cbo_labs_runs.count(), 1)
            win.btn_labs_open_run.click()
            self.assertEqual(win._crew_question, project.question)
            self.assertEqual(win._crew_report, project.draft)
            self.assertEqual(Path(win._crew_run_dir).parents[1], project.base)

    def test_runs_keyboard_navigation_and_actions_at_supported_sizes(self):
        from PySide6.QtTest import QTest

        first = self.make_run("run-first", question="Studies on weather", report="# Weather")
        self.make_run("run-second", question="Studies on forecasting")
        win = self.window()
        for width, height in ((1000, 760), (1280, 720), (1440, 900)):
            with self.subTest(size=(width, height)):
                win.resize(width, height)
                win._open_labs_destination("runs")
                APP.processEvents()
                self.assertEqual((win.width(), win.height()), (width, height))
                search = win.txt_labs_runs_search
                search.setFocus()
                QTest.keyClicks(search, "forecast")
                self.assertEqual(win.cbo_labs_runs.count(), 1)
                self.assertEqual(Path(win.cbo_labs_runs.currentData()).name, "run-second")
                QTest.keyClick(search, Qt.Key_A, Qt.ControlModifier)
                QTest.keyClick(search, Qt.Key_Backspace)
                self.assertEqual(win.cbo_labs_runs.count(), 2)
                for target in (win.cbo_labs_runs_project, win.cbo_labs_runs_status, win.cbo_labs_runs):
                    QTest.keyClick(win.focusWidget(), Qt.Key_Tab)
                    self.assertIs(win.focusWidget(), target)
                QTest.keyClick(win.cbo_labs_runs, Qt.Key_End)
                self.assertEqual(Path(win.cbo_labs_runs.currentData()).name, "run-first")
                for control in (search, win.cbo_labs_runs, *win.labs_runs_page.findChildren(QPushButton)):
                    self.assertTrue(control.isVisible())
                    inner = control.rect().adjusted(2, 2, -2, -2)
                    self.assertTrue(control.visibleRegion().boundingRect().contains(inner), repr(control))
                QTest.keyClick(win.cbo_labs_runs, Qt.Key_Tab)
                self.assertIs(win.focusWidget(), win.btn_labs_open_run)
                QTest.keyClick(win.btn_labs_open_run, Qt.Key_Space)
                self.assertEqual(win._crew_run_dir, str(first))
                self.assertEqual(win._crew_question, "Studies on weather")
                self.assertEqual(win._crew_report, "# Weather")
                win._show_labs_tool(win.labs_setup_scroll)

    def test_large_catalog_keeps_ui_responsive_and_reads_each_header_once(self):
        from core import run_history
        from PySide6.QtCore import QTimer

        for i in range(60):
            self.make_run(f"run-{i:03}", question=f"Topic {i}")
        win = self.window()
        release = threading.Event()
        started = threading.Event()
        reads = []
        read = run_history.read_run_header

        def blocked(path, **kw):
            reads.append((path, threading.get_ident()))
            started.set()
            if not release.wait(5):
                raise TimeoutError("Catalog occupied the UI thread")
            return read(path, **kw)

        with patch.object(run_history, "read_run_header", side_effect=blocked):
            try:
                self.open_runs_tab(win)
                self.assertTrue(started.wait(2))
                self.assertTrue(win._catalog_loading)
                self.assertFalse(win.btn_labs_open_run.isEnabled())
                self.assertFalse(win.btn_labs_resume.isEnabled())
                win.txt_labs_runs_search.setText("Topic 34")
                tick = threading.Event()
                QTimer.singleShot(0, tick.set)
                self.assertTrue(wait_until(tick.is_set, timeout=1))
            finally:
                release.set()
            self.assertTrue(wait_until(lambda: not win._catalog_loading))
        threads = {ident for _, ident in reads}
        self.assertNotIn(threading.get_ident(), threads)
        self.assertLessEqual(len(threads), 4)
        self.assertEqual(len(reads), 60)
        self.assertEqual(len({path for path, _ in reads}), 60)
        self.assertEqual(win.cbo_labs_runs.count(), 1)
        self.assertEqual(Path(win.cbo_labs_runs.currentData()).name, "run-034")

    def test_filter_scope_is_the_current_workspace(self):
        self.make_run("run-001", question="Old topic", project_id="proj-a")
        win = self.window()
        self.open_runs_tab(win)
        win.txt_labs_runs_search.setText("Old topic")
        win.cbo_labs_runs_project.setCurrentIndex(1)
        win.cbo_labs_runs_status.setCurrentIndex(1)
        win._refresh_labs_runs()
        self.assertEqual(win.txt_labs_runs_search.text(), "Old topic")
        self.assertEqual(win.cbo_labs_runs_project.currentData(), "project:proj-a")
        self.assertEqual(win.cbo_labs_runs_status.currentIndex(), 1)
        workspace.create(self.base / "other")
        win._workspace_changed()
        self.assertEqual(win.txt_labs_runs_search.text(), "")
        self.assertEqual(win.cbo_labs_runs_project.count(), 1)
        self.assertEqual(win.cbo_labs_runs_status.count(), 1)
        self.assertFalse(win.btn_labs_open_run.isEnabled())

    def test_large_catalog_drops_old_success_and_error_after_workspace_switch(self):
        for i in range(55):
            self.make_run(f"run-{i:03}", question="Former workspace")
        win = self.window()
        with patch.object(win, "_run") as start:
            self.open_runs_tab(win)
            _, loaded, _, cancel = start.call_args.args
            failed = start.call_args.kwargs["on_error"]
            win.txt_labs_runs_search.setText("Former workspace")
            other = workspace.create(self.base / "other")
            folder = other / "runs" / "run-001"
            folder.mkdir()
            (folder / "run.json").write_text(json.dumps({"schema": 1, "question": "New workspace"}))
            win._workspace_changed()
            self.assertTrue(cancel.is_set())
            self.assertEqual(win.txt_labs_runs_search.text(), "")
            self.assertEqual(win.cbo_labs_runs.currentData(), str(folder))
            win._show_labs_tool(win.labs_runs_page)
            loaded({"old": {"question": "Former workspace"}})
            failed("obsolete")
            self.assertEqual(win.cbo_labs_runs.currentData(), str(folder))
            self.assertEqual(win._labs_runs_all[0]["question"], "New workspace")
            self.assertTrue(win.btn_labs_open_run.isEnabled())

    def test_250_runs_pagination_filter_and_search_find_1_101_250(self):
        from core import run_history

        for i in range(1, 251):
            values = {
                "question": f"Question number {i} unique topic {i}",
                "status": "ok" if i % 3 == 0 else "needs_review",
                "execution_status": "complete",
                "project_id": "proj-a" if i % 2 == 0 else "proj-b",
            }
            self.make_run(f"run-{i:04d}", **values)
        first, hundred_first, last = (
            self.base / "workspace" / "runs" / "run-0250",
            self.base / "workspace" / "runs" / "run-0150",
            self.base / "workspace" / "runs" / "run-0001",
        )
        win = self.window()
        with patch.object(run_history, "read_run_header", wraps=run_history.read_run_header) as header_spy:
            self.open_runs_tab(win)
            self.assertTrue(wait_until(lambda: not win._catalog_loading))
            self.assertEqual(header_spy.call_count, 250)
            self.assertEqual(len(win._labs_runs_all), 250)
            self.assertEqual(win.cbo_labs_runs.count(), 50)
            self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 5 · 250 matching runs")
            self.assertFalse(win.btn_labs_runs_prev.isEnabled())
            self.assertTrue(win.btn_labs_runs_next.isEnabled())
            self.assertGreaterEqual(win.cbo_labs_runs.findData(str(first)), 0)
            # Search, paging and filtering must not re-read headers from disk.
            refresh_reads = header_spy.call_count
            win.txt_labs_runs_search.setText("unique topic 1")
            self.assertEqual(header_spy.call_count, refresh_reads)
            # 1, 10-19 and 100-199 match: 111 runs, first page holds 50.
            self.assertEqual(win.cbo_labs_runs.count(), 50)
            self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 3 · 111 matching runs")
            win.txt_labs_runs_search.clear()
            # Clearing search keeps the still-selected matching run visible on its page.
            self.assertEqual(win.lbl_labs_runs_page.text(), "Page 2 of 5 · 250 matching runs")
            win.btn_labs_runs_prev.click()
            self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 5 · 250 matching runs")
            # Item #101 (run-0150) is the first row of page 3.
            win.btn_labs_runs_next.click()
            win.btn_labs_runs_next.click()
            self.assertEqual(win.lbl_labs_runs_page.text(), "Page 3 of 5 · 250 matching runs")
            self.assertGreaterEqual(win.cbo_labs_runs.findData(str(hundred_first)), 0)
            self.assertEqual(win.cbo_labs_runs.currentData(), str(hundred_first))
            win.btn_labs_open_run.click()
            self.assertEqual(win._crew_run_dir, str(hundred_first))
            reads_after_open = header_spy.call_count
            self.assertEqual(reads_after_open, refresh_reads + 1)
            # Item #250 (run-0001) is the last row of page 5 and opens normally.
            win.btn_labs_runs_next.click()
            win.btn_labs_runs_next.click()
            self.assertEqual(win.lbl_labs_runs_page.text(), "Page 5 of 5 · 250 matching runs")
            last_index = win.cbo_labs_runs.findData(str(last))
            self.assertGreaterEqual(last_index, 0)
            self.assertFalse(win.btn_labs_runs_next.isEnabled())
            self.assertEqual(header_spy.call_count, reads_after_open)
            win.cbo_labs_runs.setCurrentIndex(last_index)
            win.btn_labs_open_run.click()
            self.assertEqual(win._crew_run_dir, str(last))
        # Case-insensitive search jumps from page 5 to the matching old run (#101).
        win.txt_labs_runs_search.setText("UNIQUE TOPIC 150")
        self.assertEqual(win.cbo_labs_runs.count(), 1)
        self.assertEqual(win.cbo_labs_runs.currentData(), str(hundred_first))
        self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 1 · 1 matching run")
        win.txt_labs_runs_search.setText("run-0007")
        self.assertEqual(win.cbo_labs_runs.count(), 1)
        self.assertEqual(win.cbo_labs_runs.currentData(),
                         str(self.base / "workspace" / "runs" / "run-0007"))
        win.txt_labs_runs_search.clear()
        # Project and status filters combine and stay in memory.
        project_index = win.cbo_labs_runs_project.findData("project:proj-a")
        status_index = win.cbo_labs_runs_status.findData("Complete · reviewed")
        self.assertGreaterEqual(project_index, 0)
        self.assertGreaterEqual(status_index, 0)
        win.cbo_labs_runs_project.setCurrentIndex(project_index)
        self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 3 · 125 matching runs")
        win.cbo_labs_runs_status.setCurrentIndex(status_index)
        # proj-a (even) AND reviewed (divisible by 3) -> multiples of 6 <= 250 -> 41.
        self.assertEqual(win.cbo_labs_runs.count(), 41)
        self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 1 · 41 matching runs")
        # Clear filters and verify the newest run is still reachable and searchable.
        win.cbo_labs_runs_project.setCurrentIndex(0)
        win.cbo_labs_runs_status.setCurrentIndex(0)
        self.assertEqual(win.lbl_labs_runs_page.text(), "Page 1 of 5 · 250 matching runs")
        self.assertEqual(win.cbo_labs_runs.findData(str(first)), 0)

    def test_bounded_artifact_reader_unit_limits_and_cancel(self):
        folder = self.base / "reader"
        folder.mkdir()
        exact = folder / "exact.txt"
        exact.write_bytes(b"x" * 64)
        larger = folder / "larger.txt"
        larger.write_bytes(b"y" * 65)
        crlf = folder / "crlf.txt"
        crlf.write_bytes(b"a\r\nb\rc\n")
        cancel = threading.Event()
        self.assertEqual(ui_main._read_bounded_artifact(str(exact), 64, cancel),
                         {"text": "x" * 64, "size": 64})
        self.assertEqual(ui_main._read_bounded_artifact(str(larger), 64, cancel),
                         {"oversize": True, "size": 65})
        self.assertEqual(ui_main._read_bounded_artifact(str(crlf), 64, cancel),
                         {"text": "a\nb\nc\n", "size": 7})
        cancel.set()
        self.assertEqual(ui_main._read_bounded_artifact(str(exact), 64, cancel), {"cancelled": True})

    def test_ledger_clipboard_and_cache_match_the_visible_preview(self):
        folder = self.base / "workspace" / "runs" / "run-ledger"
        folder.mkdir(parents=True)
        (folder / "run.json").write_text('{"task_kind":"survey"}', encoding="utf-8")
        name = "evidence_ledger.json"
        body = "hidden source text"
        payload = json.dumps({"sources": [{"id": "test_id", "text": body}], "claims": []})
        (folder / name).write_text(payload, encoding="utf-8")
        win = self.window()
        self.open_runs_tab(win)
        win.btn_labs_open_run.click()
        answer = win._artifact_sections[name]
        answer.toggle_btn.click()
        self.assertTrue(wait_until(lambda: answer._artifact_rendered))
        for _ in range(2):
            preview = answer.frame.findChild(QLabel, "code").text()
            with patch.object(ui_main, "QApplication") as app:
                answer.copy_btn.click()
                app.clipboard.return_value.setText.assert_called_once_with(preview)
            self.assertNotIn(body, preview)
            self.assertEqual(json.loads(preview)["sources"][0]["text_chars"], len(body))
            self.assertEqual(answer._artifact_text, preview)
            answer.toggle_btn.click()
            answer.toggle_btn.click()

    def test_invalid_ledger_never_falls_back_to_raw_source_text(self):
        win = self.window()
        for malformed in ('{"sources":[{"text":"hidden"', '{"sources":["hidden"]}'):
            answer = win._crew_section("Evidence Ledger")
            win._populate_crew_artifact(answer, "evidence_ledger.json", malformed)
            self.assertNotIn("hidden", answer.text)
            self.assertIn("Cannot safely preview", answer.text)

    def test_artifacts_read_on_demand_only_and_oversize_is_reported(self):
        folder = self.base / "workspace" / "runs" / "run-0100-artifacts"
        folder.mkdir(parents=True)
        report_text = "# Report\n\nReadable report body.\n"
        literature_text = "# Literature\n\nSecond artifact body.\n"
        (folder / "08_report.md").write_text(report_text, encoding="utf-8")
        (folder / "02_literature.md").write_text(literature_text, encoding="utf-8")
        manifest = {
            "schema": 1, "id": "run-artifacts", "run_id": "run-artifacts",
            "attempt_id": "attempt-artifacts", "task_kind": "survey",
            "question": "Artifact test question", "status": "needs_review",
            "execution_status": "complete", "has_report": True,
        }
        (folder / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        win = self.window()
        with patch.object(ui_main, "_read_bounded_artifact",
                          wraps=ui_main._read_bounded_artifact) as reader:
            self.open_runs_tab(win)
            win.btn_labs_open_run.click()
            APP.processEvents()
            # Opening a run lists sections from metadata; no artifact body is read.
            self.assertEqual(reader.call_count, 0)
            self.assertIn("02_literature.md", win._artifact_sections)
            lit = win._artifact_sections["02_literature.md"]
            self.assertFalse(lit._artifact_rendered)
            self.assertEqual(lit.toggle_btn.property("run_id"), "run-artifacts")
            self.assertEqual(lit.toggle_btn.property("attempt_id"), "attempt-artifacts")
            self.assertTrue(lit.toggle_btn.property("selection_id").startswith("selection-"))
            self.assertFalse(lit._artifact_wrapper.findChildren(QLabel, "msgtext"))
            lit.toggle_btn.click()
            self.assertTrue(wait_until(lambda: lit._artifact_rendered))
            self.assertEqual(reader.call_count, 1)
            self.assertEqual(lit._artifact_text, literature_text)
            labels = lit._artifact_wrapper.findChildren(QLabel, "msgtext")
            self.assertTrue(any("Second artifact body." in label.text() for label in labels))
            count = len(lit._artifact_wrapper.findChildren(QLabel))
            # Collapse and re-expand must reuse in-memory text without another read.
            lit.toggle_btn.click()
            lit.toggle_btn.click()
            self.assertEqual(len(lit._artifact_wrapper.findChildren(QLabel)), count)
            self.assertEqual(reader.call_count, 1)
            # An oversized artifact is reported with exact bytes and an open-folder action.
            oversized = folder / "08d_article_audit.json"
            oversized_size = ui_main.ARTIFACT_READ_LIMIT + 256
            with oversized.open("wb") as stream:
                stream.truncate(oversized_size)
            win._read_crew_artifacts(str(folder))
            audit = win._artifact_sections["08d_article_audit.json"]
            audit.toggle_btn.click()
            self.assertTrue(wait_until(lambda: bool(audit._artifact_oversize)))
            self.assertIn(f"{oversized_size:,} bytes", audit._artifact_oversize)
            self.assertIn(f"{ui_main.ARTIFACT_READ_LIMIT:,}", audit._artifact_oversize)
            buttons = audit.frame.findChildren(QPushButton)
            self.assertTrue(any(button.text() == "Open results folder" for button in buttons))
            self.assertFalse(audit._artifact_rendered)
            reads_after_oversize = reader.call_count
            audit.toggle_btn.click()
            audit.toggle_btn.click()
            self.assertEqual(reader.call_count, reads_after_oversize)

    def test_slow_artifact_callback_from_run_a_never_touches_run_b(self):
        run_a = self.make_run(
            "run-0200-a", question="Run A question", run_id="run-a-id", attempt_id="attempt-a",
            artifacts={"02_literature.md": "CONTENT_A_ONLY\n"})
        run_b = self.make_run(
            "run-0100-b", question="Run B question", run_id="run-b-id", attempt_id="attempt-b",
            artifacts={"02_literature.md": "CONTENT_B_ONLY\n"})
        win = self.window()
        real_reader = ui_main._read_bounded_artifact
        started_a, release_a = threading.Event(), threading.Event()
        slow_calls = []

        def slow_reader(path_str, limit, cancel_event):
            if str(run_a) in path_str and not slow_calls:
                slow_calls.append(path_str)
                started_a.set()
                release_a.wait(6.0)
            return real_reader(path_str, limit, cancel_event)

        with patch.object(ui_main, "_read_bounded_artifact", side_effect=slow_reader):
            self.open_runs_tab(win)
            win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(run_a)))
            win.btn_labs_open_run.click()
            answer_a = win._artifact_sections["02_literature.md"]
            toggle_a = answer_a.toggle_btn
            context_a = answer_a._artifact_context
            toggle_a.click()
            self.assertTrue(wait_until(started_a.is_set))
            # Switch to run B while A's read is still blocked.
            win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(run_b)))
            win.btn_labs_open_run.click()
            self.assertEqual(win._crew_run_dir, str(run_b))
            self.assertIsNone(toggle_a.parentWidget())
            answer_b = win._artifact_sections["02_literature.md"]
            context_b = answer_b._artifact_context
            self.assertNotEqual(context_a, context_b)
            self.assertEqual(context_b[:2], ("run-b-id", "attempt-b"))
            answer_b.toggle_btn.click()
            self.assertTrue(wait_until(lambda: answer_b._artifact_rendered))
            labels_b = answer_b._artifact_wrapper.findChildren(QLabel, "msgtext")
            self.assertTrue(any("CONTENT_B_ONLY" in label.text() for label in labels_b))
            stale_before = win._artifact_stale_dropped
            release_a.set()
            self.assertTrue(wait_until(lambda: win._artifact_stale_dropped > stale_before))
            self.assertTrue(wait_until(lambda: not any(w.isRunning() for w in win._workers)))
            APP.processEvents()
            labels_b = answer_b._artifact_wrapper.findChildren(QLabel, "msgtext")
            text_b = "\n".join(label.text() for label in labels_b)
            self.assertIn("CONTENT_B_ONLY", text_b)
            self.assertNotIn("CONTENT_A_ONLY", text_b)
            self.assertEqual(win._crew_artifact_selection, context_b)
            self.assertIs(win._artifact_sections["02_literature.md"], answer_b)
            self.assertEqual(
                (answer_b.toggle_btn.property("run_id"), answer_b.toggle_btn.property("attempt_id"),
                 answer_b.toggle_btn.property("selection_id")), context_b)
            self.assertIsNone(answer_a._artifact_text)
            self.assertFalse(answer_a._artifact_rendered)
            self.assertNotEqual(answer_b._artifact_context, context_a)

    def test_open_long_question_reads_full_text_off_the_header(self):
        tail = "UNIQUE_LONG_QUESTION_TAIL"
        question = ("Long question start " + ("detail " * 45) + tail).strip()
        self.assertGreater(len(question), 300)
        run = self.make_run("run-0300-long", question=question)
        win = self.window()
        self.open_runs_tab(win)
        win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(run)))
        win.btn_labs_open_run.click()
        # The compact header lists a bounded label; the full text arrives via worker.
        self.assertLess(len(win._crew_question), len(question))
        self.assertNotIn(tail, win._crew_question)
        self.assertTrue(wait_until(lambda: win._crew_question == question))
        self.assertEqual(win._crew_kind, "survey")

    def test_deferred_large_manifest_resolves_kind_question_and_artifact_identity(self):
        tail = "DEFERRED_TAIL_TOKEN"
        question = "Deferred question " + ("context " * 40) + tail
        folder = self.base / "workspace" / "runs" / "run-0400-deferred"
        (folder / "context").mkdir(parents=True)
        (folder / "02_literature.md").write_text("# Literature\n\nDeferred artifact body.\n", encoding="utf-8")
        (folder / "02b_data.md").write_text("# Data\n\nSurvey should hide this.\n", encoding="utf-8")
        manifest = {
            "schema": 1, "id": "run-deferred", "run_id": "run-deferred",
            "attempt_id": "attempt-deferred", "task_kind": "survey",
            "question": question, "status": "needs_review", "execution_status": "complete",
            "has_report": False, "steps": [{"detail": "x" * 140_000}],
        }
        (folder / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.assertGreater((folder / "run.json").stat().st_size, 128 * 1024)
        win = self.window()
        self.open_runs_tab(win)
        self.assertEqual(win.cbo_labs_runs.currentData(), str(folder))
        win.btn_labs_open_run.click()
        # A deferred compact header cannot yet expose the final question, kind or identity.
        self.assertEqual(win._crew_question, "")
        self.assertIn("02b_data.md", win._artifact_sections)
        self.assertTrue(wait_until(lambda: win._crew_question == question))
        self.assertEqual(win._crew_kind, "survey")
        self.assertEqual(win._crew_artifact_kind, "survey")
        self.assertNotIn("02b_data.md", win._artifact_sections)
        lit = win._artifact_sections["02_literature.md"]
        self.assertEqual(lit.toggle_btn.property("run_id"), "run-deferred")
        self.assertEqual(lit.toggle_btn.property("attempt_id"), "attempt-deferred")
        self.assertEqual(win._crew_artifact_selection[:2], ("run-deferred", "attempt-deferred"))
        self.assertIn(tail, win._crew_question)

    def test_runs_controls_fit_small_windows_and_keyboard_order(self):
        self.make_run("run-0100-small", question="Small window question")
        self.make_run("run-0099-small", question="Second small window question")
        win = self.window()
        self.open_runs_tab(win)
        controls = [win.txt_labs_runs_search, win.cbo_labs_runs_project, win.cbo_labs_runs_status,
                    win.cbo_labs_runs, win.btn_labs_runs_prev, win.btn_labs_runs_next,
                    win.btn_labs_open_run, win.btn_labs_resume]
        for width, height in ((1000, 760), (1280, 720), (1440, 900)):
            with self.subTest(size=f"{width}x{height}"):
                win.resize(width, height)
                APP.processEvents()
                page = win.labs_runs_page
                self.assertGreater(page.width(), 0)
                for control in controls:
                    self.assertTrue(control.isVisible())
                    right = control.mapTo(page, control.rect().topRight()).x()
                    bottom = control.mapTo(page, control.rect().bottomLeft()).y()
                    self.assertLessEqual(right, page.width())
                    self.assertLessEqual(bottom, page.height())
                self.assertGreater(win.cbo_labs_runs.width(), 120)
                self.assertLessEqual(win.cbo_labs_runs.width(), page.width())
        # Relative Tab order of the new run-browser controls.
        expected = [win.txt_labs_runs_search, win.cbo_labs_runs_project, win.cbo_labs_runs_status,
                    win.cbo_labs_runs, win.btn_labs_runs_prev, win.btn_labs_runs_next,
                    win.btn_labs_open_run, win.btn_labs_resume]
        chain, widget = [], win.txt_labs_runs_search
        for _ in range(400):
            if widget in expected and widget not in chain:
                chain.append(widget)
            widget = widget.nextInFocusChain()
            if widget is win.txt_labs_runs_search:
                break
        self.assertEqual(chain, expected)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        _TEMP_ROOT.cleanup()
