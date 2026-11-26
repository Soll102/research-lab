"""Offline Labs UI regression tests: python python-app/tests/test_labs_ui.py.

Only the Labs page is built. No application startup, real credentials, network,
workers, sandbox probes or user workspace are used.
"""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["NEWSREPORTS_NO_AUTO_MODEL_REFRESH"] = "1"
_TEMP = tempfile.TemporaryDirectory(prefix="labs-ui-tests-")
_ROOT = Path(_TEMP.name)
# Budget initializes at import; redirect its store before importing core.
os.environ["LOCALAPPDATA"] = str(_ROOT / "local")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_real_read_text = Path.read_text


def _read_without_secrets(path, *args, **kwargs):
    if path.name == ".env":
        raise PermissionError("Offline UI tests do not read .env")
    return _real_read_text(path, *args, **kwargs)


_secret_guard = patch.object(Path, "read_text", _read_without_secrets)
_network_guard = patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden"))
_secret_guard.start()
from core import config, storage, ui_main, workspace, crew_protocol as PROTOCOL
_secret_guard.stop()
from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMainWindow, QPushButton, QStackedWidget, QWidget

APP = QApplication.instance() or QApplication([])
APP.setStyleSheet(Path(ui_main.__file__).with_name("theme.qss").read_text(encoding="utf-8"))
ui_main._ensure_pdf_fonts(APP)


class QuietHUD(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Reserve the same space as the existing chart without rendering one.
        self.setMinimumHeight(235)

    def set_active(self, on):
        self.active = on


class FakeCrewWorker(QObject):
    step = Signal(object)
    gate = Signal(object)
    done = Signal(object)
    finished = Signal()
    instances = []

    def __init__(self, question, key, stop_flag, **kwargs):
        super().__init__()
        self.question = question
        self.key = key
        self.stop_flag = stop_flag
        self.options = kwargs
        self.running = False
        self.instances.append(self)

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

    def decide(self, value):
        self.decision = value


class LabsWindow(ui_main.MainWindow):
    def __init__(self):
        # Deliberately bypass MainWindow startup (feeds, model refresh, settings).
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
        self.pages = {}
        self.pages["crew"] = self._build_crew_page()
        self.pages["news"] = QWidget()
        for page in self.pages.values():
            self.stack.addWidget(page)
        self._set_page("crew")
        self.resize(1180, 800)
        self.show()
        APP.processEvents()

    def showEvent(self, event):
        # No DWM/native window manipulation in an offscreen test.
        QMainWindow.showEvent(self, event)


class LabsUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=_ROOT)
        self.base = Path(self.temp.name)
        self.patches = [
            patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden")),
            patch.object(Path, "read_text", _read_without_secrets),
            patch.object(storage, "_db_path", return_value=self.base / "store.json"),
            patch.object(config, "storage_dir", return_value=self.base / "workspace"),
            patch.object(workspace, "legacy_runs_dir", return_value=self.base / "legacy"),
            patch.object(ui_main, "TokenHUD", QuietHUD),
            patch.object(ui_main, "CrewWorker", FakeCrewWorker),
            patch.object(ui_main.MainWindow, "_refresh_quota"),
            patch.object(ui_main.budget.BUDGET, "snapshot", return_value={
                "calls": 0, "cap": 1000, "crew_remaining": 950, "chat_reserve": 50}),
            patch.object(ui_main.budget.BUDGET, "remaining", return_value=950),
        ]
        for p in self.patches:
            p.start()
        storage.set_setting("openrouter_key", "offline-test-key")
        FakeCrewWorker.instances.clear()
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
            window.deleteLater()
        APP.processEvents()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def window(self):
        window = LabsWindow()
        self.windows.append(window)
        return window

    def test_quota_header_updates_used_and_total_without_manual_refresh(self):
        win = self.window()
        with patch.object(ui_main.budget.BUDGET, "snapshot", return_value={
                "calls": 4, "day_used": 104, "cap": 1000,
                "day_remaining": 896, "crew_remaining": 836, "chat_reserve": 60}):
            win._quota_timer.timeout.emit()
        self.assertIn("<b>104</b>/1000", win.lbl_quota.text())
        self.assertIn("<b>896</b> left", win.lbl_quota.text())
        self.assertIn("left for labs 836", win.lbl_quota.toolTip())
        self.assertIn("07:00 Vietnam", win.lbl_quota.toolTip())

    def test_quota_sync_is_due_on_new_day_and_stops_on_navigation(self):
        win = self.window()
        win._quota_last_attempt = ui_main.time.monotonic()
        win._quota_attempt_day = ui_main.budget.utc_date()
        win._refresh_quota.reset_mock()
        win._tick_quota()
        win._refresh_quota.assert_not_called()
        with patch.object(ui_main.budget, "utc_date", return_value="2099-01-01"):
            win._tick_quota()
        win._refresh_quota.assert_called_once_with(automatic=True)
        self.assertTrue(win._quota_timer.isActive())
        win._set_page("news")
        self.assertFalse(win._quota_timer.isActive())
        win._refresh_quota.reset_mock()
        win._tick_quota()
        win._refresh_quota.assert_not_called()

    def saved_run(self, name, checkpoint):
        path = self.base / "workspace" / "runs" / name
        (path / "context").mkdir(parents=True)
        if checkpoint is not None:
            checkpoint = dict(checkpoint)
            if checkpoint.get("schema") == 1:
                checkpoint.setdefault("workflow_version", PROTOCOL.WORKFLOW_VERSION)
            (path / "context" / "checkpoint.json").write_text(json.dumps(checkpoint), encoding="utf-8")
        (path / "run.json").write_text(json.dumps({"task_kind": "survey"}), encoding="utf-8")
        (path / "08_report.md").write_text("# Saved report\n\nExisting evidence only.", encoding="utf-8")
        return path

    def test_evidence_ledger_preview_omits_large_source_bodies(self):
        win = self.window()
        answer = win._crew_section("Evidence Ledger")
        source_text = "long source body " * 20000
        payload = json.dumps({"sources": [{"id": "demo-source", "text": source_text}], "claims": []})
        win._populate_crew_artifact(answer, "evidence_ledger.json", payload)
        labels = answer.frame.findChildren(QLabel)
        preview = "\n".join(label.text() for label in labels)
        self.assertIn("Source bodies omitted", preview)
        self.assertIn(str(len(source_text)), preview)
        self.assertNotIn(source_text, preview)

    def test_unvalidated_draft_is_not_green_done(self):
        win = self.window()
        for status, validated in (("needs_review", False), ("ok", False), ("ok", None)):
            win._on_crew_done({"status": status, "validation_passed": validated, "calls": 3, "tokens": 100})
            self.assertIn("Draft needs review", win.crew_timeline.text())
            self.assertNotIn("color:#97C459", win.crew_timeline.text())

    def test_labs_tabs_do_not_draw_native_white_baselines(self):
        win = self.window()
        self.assertFalse(win.labs_tools.tabBar().drawBase())
        self.assertFalse(win.crew_tabs.tabBar().drawBase())

    def test_question_stays_inside_narrow_setup_viewport(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        win = self.window()
        text = "Compare research methods. " * 50
        win.txt_question.setPlainText(text)
        for advanced in (False, True):
            win.btn_labs_advanced.setChecked(advanced)
            win.labs_splitter.setSizes([320, 800])
            APP.processEvents()
            QTest.qWait(50)
            position = win.txt_question.mapTo(win.labs_setup_scroll.viewport(), QPoint())
            self.assertLessEqual(position.x() + win.txt_question.width(), win.labs_setup_scroll.viewport().width())
            self.assertEqual(win.txt_question.toPlainText(), text)
            self.assertEqual(win.txt_question.horizontalScrollBar().maximum(), 0)

    def test_old_workflow_checkpoint_is_open_only(self):
        run = self.saved_run("run-old-workflow", {
            "schema": 1, "status": "paused", "workflow_version": PROTOCOL.WORKFLOW_VERSION - 1})
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertEqual(win.cbo_labs_runs.currentData(), str(run))
        self.assertFalse(win.btn_labs_resume.isEnabled())
        self.assertTrue(win.btn_labs_open_run.isEnabled())
        win.btn_labs_open_run.click()
        self.assertIn("Existing evidence only.", win._crew_report)
        self.assertEqual(FakeCrewWorker.instances, [])

    def test_old_resume_metadata_cannot_enable_stale_execution(self):
        # The small metadata file is authoritative in the UI; an incompatible
        # version must not fall back to an apparently current paused checkpoint.
        run = self.saved_run("run-old-resume-metadata", {"schema": 1, "status": "paused"})
        (run / "context" / "resume.json").write_text(json.dumps({
            "schema": 1, "status": "paused", "workflow_version": PROTOCOL.WORKFLOW_VERSION - 1,
            "question": "Old protocol state.", "task_kind": "survey"}), encoding="utf-8")
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertFalse(win.btn_labs_resume.isEnabled())
        self.assertTrue(win.btn_labs_open_run.isEnabled())
        self.assertEqual(FakeCrewWorker.instances, [])

    def test_evidence_first_profile_enables_deep_writer_but_not_execution(self):
        win = self.window()
        self.assertTrue(win.chk_article_quality.isChecked())
        self.assertTrue(win.chk_deep_report.isChecked())
        self.assertFalse(win.chk_exp.isChecked())
        win.chk_article_quality.setChecked(False)
        win.chk_deep_report.setChecked(False)
        win.chk_article_quality.setChecked(True)
        self.assertTrue(win.chk_deep_report.isChecked())
        win.txt_question.setPlainText("A source-grounded scientific article")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertTrue(worker.options["article_quality"])
        self.assertFalse(worker.options["allow_run"])

    def test_setup_scroll_focus_and_navigation(self):
        win = self.window()
        win.resize(1000, 700)
        APP.processEvents()
        self.assertFalse(win.labs_advanced.isVisible())
        win.btn_labs_advanced.click()
        APP.processEvents()
        self.assertTrue(win.labs_advanced.isVisible())
        self.assertGreater(win.labs_setup_scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(win.labs_setup_scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(win.crew_tabs.height(), 350)
        self.assertLessEqual(win.minimumSizeHint().width(), 1000)
        win.labs_tools.setCurrentIndex(1)
        win.btn_crew_stop.setEnabled(True)
        win.btn_labs_focus.click()
        APP.processEvents()
        for panel in (win.labs_tools, win.sidebar, win.labs_workspace_bar, win.labs_hud_panel):
            self.assertFalse(panel.isVisible())
        self.assertTrue(win.btn_crew_run.isVisible())
        self.assertTrue(win.btn_crew_stop.isVisible())
        self.assertTrue(win.btn_crew_stop.isEnabled())
        self.assertTrue(storage.get_setting("labs_focus_results"))
        win._set_page("news")
        self.assertTrue(win.sidebar.isVisible())
        win._set_page("crew")
        self.assertFalse(win.sidebar.isVisible())
        win.btn_labs_focus.click()
        self.assertTrue(win.sidebar.isVisible())
        self.assertTrue(win.labs_tools.isVisible())

    def test_splitter_sizes_persist_and_focus_does_not_save_zeroes(self):
        win = self.window()
        for splitter, key, _ in win._labs_splitters:
            splitter.setSizes([200] * splitter.count())
            splitter.splitterMoved.emit(200, 1)
            from PySide6.QtTest import QTest
            QTest.qWait(300)
            self.assertEqual(storage.get_setting(key), splitter.sizes())
        before = win.labs_splitter.sizes()
        saved = storage.get_setting("labs_panel_sizes")
        win.btn_labs_focus.setChecked(True)
        APP.processEvents()
        win.labs_splitter.splitterMoved.emit(0, 1)
        self.assertEqual(storage.get_setting("labs_panel_sizes"), saved)
        win.btn_labs_focus.setChecked(False)
        APP.processEvents()
        self.assertLessEqual(abs(win.labs_splitter.sizes()[0] - before[0]), 2)
        win.btn_labs_focus.setChecked(True)
        restored = self.window()
        self.assertTrue(restored.btn_labs_focus.isChecked())
        self.assertEqual(restored._labs_normal_sizes["labs_panel_sizes"], saved)
        restored.btn_labs_focus.setChecked(False)
        APP.processEvents()
        self.assertTrue(all(n > 0 for n in restored.labs_splitter.sizes()))
        self.assertTrue(restored.labs_tools.isVisible())

    def test_invalid_layout_settings_and_existing_choices(self):
        storage.set_setting("labs_panel_sizes", [False, "wide"])
        storage.set_setting("labs_progress_sizes", [0, -2, 500])
        storage.set_setting("crew_context_chars", "bad")
        storage.set_setting("crew_article_words", 20000)
        storage.set_setting("crew_gates", True)
        storage.set_setting("crew_deep", True)
        win = self.window()
        self.assertEqual(win.cbo_context_chars.currentData(), 180000)
        self.assertEqual(win.cbo_article_words.currentData(), 20000)
        self.assertTrue(win.chk_gate.isChecked())
        self.assertTrue(win.chk_deep.isChecked())
        self.assertTrue(all(n > 0 for n in win.labs_splitter.sizes()))

    def test_long_run_keeps_execution_opt_in_and_forwards_options(self):
        win = self.window()
        self.assertEqual(win.cbo_article_words.currentData(), 12000)
        self.assertEqual(win.cbo_section_words.currentData(), 1800)
        self.assertFalse(win.chk_long_run.isChecked())
        self.assertFalse(win.chk_exp.isChecked())
        win.chk_long_run.setChecked(True)
        self.assertTrue(win.chk_deep_report.isChecked())
        self.assertFalse(win.chk_deep_report.isEnabled())
        self.assertFalse(win.chk_exp.isChecked())
        self.assertTrue(win.spin_pow_time.isEnabled())
        self.assertEqual(win.cbo_run_requests.currentData(), 250)
        win.cbo_section_words.setCurrentIndex(win.cbo_section_words.findData(2400))
        win.txt_question.setPlainText("Compare evidence for long-document attention.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertTrue(worker.running)
        self.assertTrue(worker.options["long_run"])
        self.assertTrue(worker.options["deep_report"])
        self.assertEqual(worker.options["article_words"], 12000)
        self.assertEqual(worker.options["section_words"], 2400)
        self.assertEqual(worker.options["context_chars"], 180000)
        self.assertEqual(worker.options["max_requests"], 250)
        self.assertEqual(worker.options["power_step_timeout"], 900)
        self.assertFalse(worker.options["allow_run"])
        self.assertFalse(worker.options["run_experiments"])
        self.assertIsNone(worker.options["resume_from"])
        self.assertFalse(win.btn_ws_open.isEnabled())
        win.btn_labs_focus.setChecked(True)
        win._on_gate({"stage": "literature", "summary": "Evidence summary. " * 100,
                      "items": ["Review candidate source. " * 5] * 12})
        APP.processEvents()
        self.assertTrue(win.gate_panel.isVisible())
        self.assertTrue(win.btn_gate_ok.isVisible())
        self.assertLess(win.gate_panel.height(), 250)
        win.btn_gate_ok.click()
        self.assertTrue(worker.decision)
        self.assertFalse(win.gate_panel.isVisible())
        win.btn_crew_stop.click()
        self.assertTrue(worker.stop_flag["stop"])

    def test_worker_constructor_matches_ui_option_contract(self):
        # Construct the real worker, but never start its QThread or research code.
        from core.workers import CrewWorker
        worker = CrewWorker("Offline question", "offline-test-key", {},
                            long_run=True, article_words=12000, section_words=1800,
                            context_chars=180000, max_requests=250,
                            power_step_timeout=900, allow_run=False,
                            resume_from="offline-run")
        self.assertEqual(worker.args["section_words"], 1800)
        self.assertEqual(worker.args["article_words"], 12000)
        self.assertFalse(worker.args["allow_run"])
        self.assertEqual(worker.resume_from, "offline-run")
        self.assertFalse(worker.isRunning())
        worker.deleteLater()

    def test_history_resume_schema_current_permission_and_caps(self):
        resumable = self.saved_run("run-20261029-120000", {
            "schema": 1, "status": "paused",
            "options": {"question": "Saved literature survey question.", "task_kind": "survey"}})
        completed = self.saved_run("run-20261028-120000", {"schema": 1, "status": "complete"})
        old = self.saved_run("run-20261027-120000", {"status": "paused"})
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertEqual(win.cbo_labs_runs.count(), 3)
        for path, enabled in ((completed, False), (old, False), (resumable, True)):
            win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(path)))
            self.assertEqual(win.btn_labs_resume.isEnabled(), enabled)
        # Setup can be blank/different: the worker reconstructs saved question and inputs.
        self.assertTrue(win.cbo_run_requests.isEnabled())
        self.assertTrue(win.spin_pow_time.isEnabled())
        win.txt_question.setPlainText("An unrelated new experiment question.")
        win.cbo_kind.setCurrentIndex(0)
        win.chk_exp.setChecked(False)
        win.cbo_run_requests.setCurrentIndex(win.cbo_run_requests.findData(150))
        win.spin_pow_time.setCurrentIndex(win.spin_pow_time.findData(30))
        win.btn_labs_resume.click()
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["resume_from"], str(resumable))
        self.assertEqual(worker.question, "Saved literature survey question.")
        self.assertEqual(win._crew_question, worker.question)
        self.assertEqual(win._crew_kind, "survey")
        self.assertEqual(worker.options["task_kind"], "survey")
        self.assertEqual(win.txt_question.toPlainText(), "An unrelated new experiment question.")
        self.assertFalse(worker.options["allow_run"])
        self.assertEqual(worker.options["max_requests"], 150)
        self.assertEqual(worker.options["power_step_timeout"], 1800)
        self.assertIsNone(worker.options["workspace_base"])
        self.assertFalse(win.btn_labs_resume.isEnabled())
        self.assertTrue(win.btn_crew_stop.isEnabled())

    def test_workspace_change_refreshes_run_history_immediately(self):
        old = self.saved_run("run-20261029-120000", {"schema": 1, "status": "paused"})
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertEqual(win.cbo_labs_runs.currentData(), str(old))
        new_base = self.base / "new-workspace"
        new_run = new_base / "runs" / "run-20261030-120000"
        (new_run / "context").mkdir(parents=True)
        (new_run / "context" / "resume.json").write_text(
            json.dumps({"schema": 1, "status": "complete"}), encoding="utf-8")
        workspace.set_root(new_base)
        win._workspace_changed()
        self.assertEqual(win.labs_tools.currentIndex(), 1)
        self.assertEqual(win.cbo_labs_runs.count(), 1)
        self.assertEqual(win.cbo_labs_runs.currentData(), str(new_run))
        self.assertEqual(win.cbo_labs_runs.findData(str(old)), -1)
        self.assertFalse(win.btn_labs_resume.isEnabled())

    def test_large_checkpoint_prefers_small_resume_metadata_and_saved_task(self):
        run = self.saved_run("run-20261029-140000", {
            "schema": 1, "status": "paused", "context": "x" * (3 * 1024 * 1024),
            "options": {"question": "Older checkpoint question.", "task_kind": "paper"}})
        metadata_path = run / "context" / "resume.json"
        metadata_path.write_text(json.dumps({
            "schema": 1, "status": "paused", "workflow_version": PROTOCOL.WORKFLOW_VERSION,
            "question": "Saved long-run survey question.", "task_kind": "survey",
            "progress": {"phase": "layers", "next_layer": 2}, "calls": 123}), encoding="utf-8")
        self.assertGreater((run / "context" / "checkpoint.json").stat().st_size, 2 * 1024 * 1024)
        real_open = Path.open

        def metadata_only(path, *args, **kwargs):
            if path == run / "context" / "checkpoint.json":
                raise AssertionError("Small resume metadata must avoid reading the large checkpoint")
            return real_open(path, *args, **kwargs)

        with patch.object(Path, "open", metadata_only):
            win = self.window()
            win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
            self.assertTrue(win.btn_labs_resume.isEnabled())
            win.txt_question.setPlainText("Different question for a future run.")
            win.cbo_kind.setCurrentIndex(3)
            win.btn_labs_resume.click()
            self.assertEqual(win._crew_question, "Saved long-run survey question.")
            self.assertEqual(win._crew_kind, "survey")
            self.assertEqual(FakeCrewWorker.instances[-1].question, win._crew_question)
            self.assertFalse(FakeCrewWorker.instances[-1].options["allow_run"])
        # A complete metadata record must not fall back to a stale paused checkpoint.
        metadata_path.write_text(json.dumps({"schema": 1, "status": "complete"}), encoding="utf-8")
        self.assertFalse(win._labs_checkpoint_resumable(run))

    def test_checkpoint_fallback_and_metadata_size_caps(self):
        run = self.saved_run("run-20261029-150000", {
            "schema": 1, "status": "paused", "context": "x" * (3 * 1024 * 1024),
            "options": {"question": "Fallback saved question.", "task_kind": "forecast"}})
        self.assertTrue(ui_main.MainWindow._labs_checkpoint_resumable(run))
        metadata_path = run / "context" / "resume.json"
        # Oversized metadata is not parsed; the bounded checkpoint is still usable.
        metadata_path.write_text(json.dumps({
            "schema": 1, "status": "complete", "padding": "x" * (64 * 1024)}), encoding="utf-8")
        self.assertTrue(ui_main.MainWindow._labs_checkpoint_resumable(run))
        record = ui_main.MainWindow._labs_resume_metadata(run)
        self.assertEqual(record["options"]["question"], "Fallback saved question.")
        checkpoint_path = run / "context" / "checkpoint.json"
        # Sparse oversized fixture verifies the cap without constructing a giant JSON value.
        with checkpoint_path.open("wb") as source:
            source.truncate(32 * 1024 * 1024 + 1)
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        metadata_path.unlink()
        checkpoint_path.write_text(json.dumps({"status": "paused"}), encoding="utf-8")
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))

    def test_report_reading_and_lazy_artifacts(self):
        run = self.saved_run("run-20261029-130000", None)
        report = "# A long report\n\n" + ("Readable evidence and limitations. " * 30 + "\n\n") * 60
        (run / "08_report.md").write_text(report, encoding="utf-8")
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        win.btn_labs_open_run.click()
        self.assertEqual(win._crew_kind, "survey")
        self.assertEqual(win._crew_report, report)
        self.assertEqual(win.crew_tabs.currentIndex(), 1)
        APP.processEvents()
        self.assertGreater(win.crew_rep_scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(win.crew_rep_scroll.horizontalScrollBar().maximum(), 0)
        labels = win.crew_rep_scroll.widget().findChildren(QLabel)
        self.assertTrue(all(label.maximumWidth() <= 1080 for label in labels))
        self.assertGreater(win.crew_artifacts_layout.count(), 0)
        toggle = win.crew_artifacts_layout.itemAt(0).widget()
        wrapper = win.crew_artifacts_layout.itemAt(1).widget()
        self.assertIsInstance(toggle, QPushButton)
        self.assertFalse(toggle.isChecked())
        self.assertFalse(wrapper.findChildren(QLabel, "msgtext"))
        toggle.click()
        self.assertTrue(wrapper.findChildren(QLabel, "msgtext"))
        count = len(wrapper.findChildren(QLabel))
        toggle.click()
        toggle.click()
        self.assertEqual(len(wrapper.findChildren(QLabel)), count)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        _network_guard.stop()
        _secret_guard.stop()
        _TEMP.cleanup()
