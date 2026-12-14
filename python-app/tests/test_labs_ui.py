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
from core import config, storage, ui_design, ui_main, workspace, crew_protocol as PROTOCOL
_secret_guard.stop()
from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QPushButton, QScrollArea,
    QStackedWidget, QWidget,
)

APP = QApplication.instance() or QApplication([])
ui_design.configure_typography(APP)
APP.setStyleSheet(ui_design.theme_stylesheet(True))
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
        self.resize(1500, 800)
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

    def test_autonomous_research_defaults_on_and_is_passed_to_worker(self):
        win = self.window()
        self.assertTrue(win.chk_autonomous.isChecked())
        self.assertFalse(win.chk_exp.isChecked())
        win.txt_question.setPlainText("Collect and compare public evidence about urban warming.")
        win._on_crew_start()
        self.assertTrue(FakeCrewWorker.instances[-1].options["autonomous_web"])
        self.assertFalse(FakeCrewWorker.instances[-1].options["run_experiments"])
        first_worker = FakeCrewWorker.instances[-1]
        first_worker.running = False
        first_worker.done.emit({"status": "stopped", "calls": 0, "tokens": 0})
        first_worker.finished.emit()
        win.chk_autonomous.setChecked(False)
        self.assertFalse(storage.get_setting("crew_autonomous_web", True))
        win._on_crew_start()
        self.assertEqual(len(FakeCrewWorker.instances), 2)
        self.assertFalse(FakeCrewWorker.instances[-1].options["autonomous_web"])

    def test_semi_autonomous_is_the_default_and_preference_persists(self):
        storage.set_setting("crew_gates", False)  # former default is migrated
        win = self.window()
        self.assertTrue(win.chk_gate.isChecked())
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertTrue(worker.options["gates_enabled"])
        worker.running = False
        worker.done.emit({"status": "stopped", "calls": 0, "tokens": 0})
        win.chk_gate.setChecked(False)
        self.assertFalse(storage.get_setting("crew_semi_autonomous", True))
        self.assertFalse(self.window().chk_gate.isChecked())
        win._on_crew_start()
        self.assertFalse(FakeCrewWorker.instances[-1].options["gates_enabled"])

    def test_review_exposes_draft_and_stops_the_running_indicator(self):
        run = self.saved_run("run-review", {"schema": 1, "status": "awaiting_approval"})
        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        win._on_gate({"stage": "quality", "title": "Final draft review", "run_dir": str(run),
                      "summary": "Inspect the draft before completing this run.",
                      "limits": {"max_requests": 80, "budget_mode": "balanced", "experiments": False},
                      "artifacts": ["08_report.md", "readiness.json"]})
        self.assertTrue(win.gate_panel.isVisible())
        self.assertFalse(win._crew_activity_timer.isActive())
        self.assertFalse(win.hud.active)
        self.assertIn("Awaiting your approval", win.lbl_crew_run_status.text())
        self.assertIn("80 requests", win.lbl_gate_body.text())
        self.assertIn("Saved report", win._crew_report)
        self.assertEqual(win.crew_tabs.currentIndex(), 1)
        count = win.crew_artifacts_layout.count()
        win.btn_gate_ok.click()
        self.assertTrue(worker.decision)
        self.assertTrue(win._crew_activity_timer.isActive())
        self.assertTrue(win.hud.active)
        worker.running = False
        worker.done.emit({"status": "awaiting_approval", "dir": str(run), "calls": 1, "tokens": 10})
        self.assertFalse(win.gate_panel.isVisible())
        self.assertFalse(win._crew_activity_timer.isActive())
        self.assertIn("Resume", win.lbl_crew_run_status.text())
        self.assertEqual(win.crew_artifacts_layout.count(), count)

    def test_resume_keeps_saved_human_review_when_setup_is_autonomous(self):
        run = self.saved_run("run-semi-autonomous", {
            "schema": 1, "status": "awaiting_approval", "semi_autonomous": True,
            "gates_required": True, "options": {"question": "Continue the saved research question."}})
        storage.set_setting("crew_semi_autonomous", False)
        win = self.window()
        self.assertFalse(win.chk_gate.isChecked())
        win._on_crew_start(resume_from=str(run))
        self.assertTrue(FakeCrewWorker.instances[-1].options["gates_enabled"])

    def test_close_cancels_active_research_and_waits_for_saved_progress(self):
        from PySide6.QtGui import QCloseEvent
        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        event = QCloseEvent()
        win.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertTrue(worker.stop_flag["stop"])
        self.assertTrue(win.isVisible())
        worker.running = False
        worker.done.emit({"status": "stopped", "calls": 0, "tokens": 0})
        worker.finished.emit()
        APP.processEvents()
        self.assertFalse(win.isVisible())

    def test_polish_findings_are_loaded_and_shown_in_the_ui(self):
        win = self.window()
        path = self.base / "qc_findings.json"
        path.write_text(json.dumps([{"line": 7, "severity": "high", "message": "Missing citation"}]),
                        encoding="utf-8")
        win._polish_result = {"qc_path": str(path)}
        win._render_polish_findings()
        self.assertIn("7: Missing citation", win.lbl_qc.toolTip())

    def test_conversation_click_is_handled_by_the_same_filter_as_scrolling(self):
        from PySide6.QtCore import QEvent
        win = self.window()
        label = QLabel("Saved conversation")
        label.setProperty("cid", "saved-conversation")
        with patch.object(win, "_select_conversation") as select:
            self.assertTrue(win.eventFilter(label, QEvent(QEvent.MouseButtonPress)))
            select.assert_called_once_with("saved-conversation")
        label.deleteLater()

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

    def test_benchmark_results_remain_scrollable_in_compact_layout(self):
        win = self.window()
        panel = win.pipeline_benchmark_panel
        scroll = win.pipeline_benchmark_scroll
        win.labs_tools.setCurrentWidget(scroll)
        for width in (768, 1024, 1440):
            win.resize(width, 800)
            APP.processEvents()
            scroll.ensureWidgetVisible(panel.results)
            APP.processEvents()
            self.assertGreaterEqual(panel.results.height(), 140)
            self.assertGreater(scroll.viewport().height(), 0)
            self.assertTrue(panel.results.isVisible())
        self.assertEqual(win.labs_tools.tabText(win.labs_tools.indexOf(scroll)), "Benchmark")

    def test_unvalidated_draft_is_not_green_done(self):
        win = self.window()
        for status, validated in (("needs_review", False), ("ok", False), ("ok", None)):
            win._on_crew_done({"status": status, "validation_passed": validated, "calls": 3, "tokens": 100})
            self.assertIn("Draft needs review", win.crew_timeline.text())
            self.assertEqual(win.lbl_crew_run_status.property("state"), "warning")
            self.assertFalse(win._crew_activity_timer.isActive())

    def test_labs_task_spins_while_running_and_marks_completed_steps_green(self):
        from types import SimpleNamespace

        win = self.window()
        win.txt_question.setPlainText("Compare evidence across published studies.")
        win._on_crew_start()
        self.assertEqual(win.lbl_crew_run_status.property("state"), "running")
        self.assertTrue(win._crew_activity_timer.isActive())
        first_frame = win.lbl_crew_run_status.text()
        win._tick_crew_run_status()
        self.assertNotEqual(win.lbl_crew_run_status.text(), first_frame)

        win._on_crew_step(SimpleNamespace(
            ok=True, title="Literature review", model="demo-model", seconds=1.0,
            tokens=12, note="completed", reasoning="", output=""))
        self.assertIn("Literature review", win.crew_timeline.text())
        self.assertIn(ui_design.SLATE["success"], win.crew_timeline.text())
        self.assertEqual(win.lbl_crew_run_status.property("state"), "running")
        self.assertTrue(win._crew_activity_timer.isActive())

        win._on_crew_done({"status": "ok", "validation_passed": True,
                           "calls": 3, "tokens": 100})
        self.assertEqual(win.lbl_crew_run_status.property("state"), "success")
        self.assertIn("validated", win.lbl_crew_run_status.text())
        self.assertFalse(win._crew_activity_timer.isActive())
        win.crew_tabs.setCurrentIndex(1)
        self.assertTrue(win.lbl_crew_run_status.isVisible())

    def test_light_theme_is_the_white_formal_default(self):
        with patch.object(storage, "get_setting", side_effect=lambda key, default="": default):
            styles = ui_design.theme_stylesheet()
        self.assertIn("QMainWindow { background: #FFFFFF; }", styles)
        self.assertIn("color: #344255", styles)
        self.assertEqual(ui_design.SLATE["success"], "#247248")
        ui_design.theme_stylesheet(True)

    def test_labs_tabs_do_not_draw_native_white_baselines(self):
        win = self.window()
        self.assertFalse(win.labs_tools.tabBar().drawBase())
        self.assertFalse(win.crew_tabs.tabBar().drawBase())

    def test_model_role_choice_is_saved_restored_and_sent_to_worker(self):
        win = self.window()
        role = "writer"
        chosen = ui_main.budget.ROLE_MODELS[role][-1]
        combo = win.labs_model_role_combos[role]
        combo.setCurrentIndex(combo.findData(chosen))
        self.assertEqual(storage.get_setting("labs_role_models"), {role: chosen})
        restored = self.window()
        self.assertEqual(restored.labs_model_role_combos[role].currentData(), chosen)
        win.txt_question.setPlainText("Compare evidence from published research.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["role_models"][role][0], chosen)
        self.assertGreaterEqual(len(worker.options["role_models"][role]), 2)
        self.assertEqual(ui_main.budget.ROLE_MODELS[role][0], "nvidia/nemotron-3.5-super-vl:free")
        combo.setCurrentIndex(0)
        self.assertEqual(storage.get_setting("labs_role_models"), {})

    def test_scan_controls_sync_settings_and_scan_interval_persists(self):
        win = self.window()
        page = win._build_settings_page()
        win.chk_labs_model_scan.setChecked(False)
        self.assertFalse(win.chk_model_refresh.isChecked())
        self.assertFalse(storage.get_setting("models_auto_refresh"))
        win.chk_model_refresh.setChecked(True)
        self.assertTrue(win.chk_labs_model_scan.isChecked())
        win.cbo_labs_model_scan_hours.setCurrentIndex(win.cbo_labs_model_scan_hours.findData(12))
        self.assertEqual(storage.get_setting("models_scan_hours"), 12)
        page.deleteLater()

    def test_automatic_scan_scheduler_only_starts_when_due(self):
        from core import model_catalog
        win = self.window()
        with patch.object(win, "_on_model_refresh") as start:
            with patch.object(model_catalog, "automatic_scan_due", return_value=False):
                win._maybe_scan_models()
            start.assert_not_called()
            with patch.object(model_catalog, "automatic_scan_due", return_value=True):
                win._maybe_scan_models()
            start.assert_called_once_with()

    def test_catalog_scan_is_shared_and_refreshes_removed_role_choices(self):
        from core import model_catalog

        class DeferredScan(QObject):
            done = Signal(object)
            failed = Signal(str)
            finished = Signal()
            instances = []

            def __init__(self, fn):
                super().__init__()
                self.fn = fn
                self.instances.append(self)

            def start(self):
                pass

            def finish(self):
                try:
                    self.done.emit(self.fn())
                except Exception as exc:
                    self.failed.emit(str(exc))
                self.finished.emit()

        win = self.window()
        old = "recursive/flint-v1.0:free"
        storage.set_setting("labs_role_models", {"writer": old})
        win._refresh_labs_model_role_options()
        new = "vendor/new-free:free"
        original_sync = model_catalog.sync_catalog
        payload = {"data": [{"id": new, "context_length": 32000,
                             "pricing": {"prompt": "0", "completion": "0"}}]}
        with patch.object(ui_main.budget, "FREE_MODELS", dict(ui_main.budget.FREE_MODELS)), \
             patch.object(ui_main.budget, "ROLE_MODELS", {r: list(p) for r, p in ui_main.budget.ROLE_MODELS.items()}), \
              patch.object(ui_main, "Worker", DeferredScan), \
              patch.object(model_catalog.model_health, "probe_model", return_value={"ok": True}), \
             patch.object(model_catalog, "sync_catalog", lambda: original_sync(lambda: payload)):
            win.btn_labs_model_scan.click()
            win._on_model_refresh()
            self.assertEqual(len(DeferredScan.instances), 1)
            self.assertFalse(win.btn_labs_model_scan.isEnabled())
            DeferredScan.instances[0].finish()
            self.assertTrue(win.btn_labs_model_scan.isEnabled())
            self.assertEqual(storage.get_setting("labs_role_models"), {})
            self.assertEqual(win.labs_model_role_combos["writer"].findData(old), -1)
            self.assertGreaterEqual(win.labs_model_role_combos["writer"].findData(new), 0)
            self.assertIn("removed", win.lbl_labs_model_catalog.text())
            self.assertIn(old, win.lbl_labs_model_catalog.toolTip())

    def test_role_picker_scrolls_within_narrow_panel(self):
        from PySide6.QtTest import QTest
        win = self.window()
        win.labs_tools.setCurrentWidget(win.labs_model_roles_page)
        win.labs_splitter.setSizes([320, 800])
        APP.processEvents()
        QTest.qWait(50)
        self.assertEqual(win.labs_model_roles_scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(win.labs_model_roles_scroll.verticalScrollBar().maximum(), 0)

    def test_labs_responsive_tabs_remain_selectable_on_narrow_windows(self):
        from PySide6.QtTest import QTest

        win = self.window()
        self.assertEqual(win.labs_splitter.orientation(), Qt.Horizontal)
        self.assertTrue(win.labs_tools_picker.isVisible())
        materials = next(i for i in range(win.labs_tools.count())
                         if win.labs_tools.tabToolTip(i) == "Research materials")
        win.labs_tools_picker.setCurrentIndex(materials)
        self.assertEqual(win.labs_tools.currentIndex(), materials)
        win.labs_tools.setCurrentIndex(0)
        self.assertEqual(win.labs_tools_picker.currentIndex(), 0)

        win.resize(760, 700)
        APP.processEvents()
        QTest.qWait(50)
        APP.processEvents()
        self.assertEqual(win.labs_splitter.orientation(), Qt.Vertical)
        self.assertTrue(win.labs_tools.tabBar().isVisible())
        self.assertTrue(win.labs_tools.tabBar().usesScrollButtons())

        win.resize(1500, 800)
        APP.processEvents()
        QTest.qWait(50)
        self.assertEqual(win.labs_splitter.orientation(), Qt.Horizontal)

    def test_settings_redesign_keeps_controls_and_persists_values(self):
        win = self.window()
        page = win._build_settings_page()
        self.assertIsInstance(page, QScrollArea)
        page.resize(1100, 800)
        page.show()
        APP.processEvents()
        self.assertEqual(page.widget().objectName(), "settingsPage")
        self.assertGreaterEqual(page.widget().width(), page.viewport().width() - 1)
        self.assertEqual(win.cbo_provider.currentData(), "openrouter")
        for name in ("txt_key", "txt_model", "txt_custom_base", "txt_custom_key",
                     "txt_custom_model", "txt_custom_context", "txt_custom_output",
                     "txt_gh", "txt_aa", "chk_model_refresh", "btn_model_refresh",
                     "txt_probe", "btn_probe", "lbl_models", "lbl_probe", "lbl_saved"):
            self.assertTrue(hasattr(win, name), name)

        win.txt_key.setText("offline-updated-key")
        win.txt_model.setText("offline/provider-model")
        win.txt_gh.setText("offline-github-token")
        win.txt_aa.setText("offline-leaderboard-key")
        win.lbl_model = QLabel()
        save = next(button for button in page.findChildren(QPushButton)
                    if button.text() == "Save")
        save.click()
        self.assertEqual(storage.get_openrouter_api_key(), "offline-updated-key")
        self.assertEqual(storage.get_setting("openrouter_model"), "offline/provider-model")
        self.assertEqual(storage.get_github_token(), "offline-github-token")
        self.assertEqual(storage.get_aa_key(), "offline-leaderboard-key")
        self.assertEqual(win.lbl_saved.text(), "Saved!")
        page.close()
        page.deleteLater()

    def test_usage_summary_stays_neutral_and_readable_when_low(self):
        win = self.window()
        with patch.object(ui_main.budget.BUDGET, "snapshot", return_value={
                "calls": 970, "day_used": 970, "cap": 1000,
                "day_remaining": 30, "crew_remaining": 20, "chat_reserve": 10,
                "by_model": {}, "save_failed": False}):
            win._render_quota_bar()
        self.assertEqual(win.lbl_quota.objectName(), "usageSummary")
        self.assertIn("LOW", win.lbl_quota.text())
        self.assertEqual(win.lbl_quota.styleSheet(), "")

    def test_sidebar_redesign_keeps_every_navigation_destination(self):
        win = self.window()
        sidebar = win._build_sidebar()
        self.assertEqual(set(win.nav), {key for key, _label in ui_main.NAV_ITEMS})
        self.assertEqual(sidebar.width(), 220)
        self.assertEqual(
            {label.text() for label in sidebar.findChildren(QLabel)
             if label.objectName() == "navGroup"},
            {"DISCOVER", "WORKSPACE", "PREFERENCES"},
        )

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
                             role_models={"writer": ["nvidia/nemotron-3.5-super-vl:free"]},
                             resume_from="offline-run")
        self.assertEqual(worker.args["section_words"], 1800)
        self.assertEqual(worker.args["article_words"], 12000)
        self.assertEqual(worker.args["role_models"], {"writer": ["nvidia/nemotron-3.5-super-vl:free"]})
        self.assertFalse(worker.args["allow_run"])
        self.assertTrue(worker.args["semi_autonomous"])
        self.assertIsNotNone(worker.args["gate"])
        self.assertEqual(worker.resume_from, "offline-run")
        self.assertFalse(worker.isRunning())
        worker.deleteLater()

    def test_pdf_export_caption_and_proposed_name_use_current_report_readiness(self):
        run = self.saved_run("run-20261029-160000", {"schema": 1, "status": "needs_review"})
        win = self.window()
        win._refresh_labs_runs()
        win._open_labs_run()
        report = win._crew_report
        ready = run / "readiness.json"
        receipt = {"schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION,
                   "state": "reviewed_draft", "report_sha256": PROTOCOL.digest(report),
                   "publication_ready": False}
        for label, value, expected, tip in (
                ("verified", receipt, "Export PDF", "not approve"),
                ("needs_review", {**receipt, "state": "needs_review"}, "Export draft PDF", "still needs review"),
                ("stale", {**receipt, "report_sha256": PROTOCOL.digest(report + "changed")},
                 "Export draft PDF", "different report version"),
                ("missing", None, "Export draft PDF", "No current review could be verified"),
                ("malformed", "[false]", "Export draft PDF", "No current review could be verified"),
                ("old workflow", {**receipt, "workflow_version": 0},
                 "Export draft PDF", "No current review could be verified")):
            with self.subTest(label=label):
                if value is None:
                    ready.unlink(missing_ok=True)
                else:
                    ready.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
                # Recheck the caption even if the Markdown render is cached.
                win._render_crew_report()
                self.assertEqual(win.btn_crew_pdf.text(), expected)
                self.assertIn(tip, win.btn_crew_pdf.toolTip())
                with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=("", "")) as dialog, \
                        patch.object(ui_main, "report_to_pdf") as render:
                    win.btn_crew_pdf.click()
                _, title, default, _ = dialog.call_args.args
                self.assertEqual(title, "Export report PDF" if label == "verified" else expected)
                self.assertEqual(Path(default).name.endswith("-draft.pdf"), label != "verified")
                render.assert_not_called()

    def test_pdf_export_rechecks_after_render_and_keeps_local_save_behavior(self):
        run = self.saved_run("run-20261029-160000", {"schema": 1, "status": "needs_review"})
        win = self.window()
        win._refresh_labs_runs()
        win._open_labs_run()
        report_file = run / "08_report.md"
        exact = report_file.read_text(encoding="utf-8")
        ready = run / "readiness.json"
        reviewed = {"schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION,
                    "state": "reviewed_draft", "report_sha256": PROTOCOL.digest(exact),
                    "publication_ready": False}
        ready.write_text(json.dumps(reviewed), encoding="utf-8")
        win._render_crew_report()
        self.assertEqual(win.btn_crew_pdf.text(), "Export PDF")

        # The displayed/held content changed since the caption was rendered.
        # Export must recheck the exact, untrimmed content before asking to save.
        current = exact + "\n"
        win._crew_report = current
        picked = self.base / "my-copy"
        before = ready.read_bytes(), report_file.read_bytes()
        with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(picked), "")) as dialog, \
                patch.object(ui_main, "report_to_pdf") as render, \
                patch.object(ui_main.QDesktopServices, "openUrl"):
            win.btn_crew_pdf.click()
        self.assertEqual(dialog.call_args.args[1], "Export draft PDF")
        self.assertEqual(win.btn_crew_pdf.text(), "Export draft PDF")
        self.assertIn("different report version", win.btn_crew_pdf.toolTip())
        render.assert_called_once_with(current, str(picked.with_suffix(".pdf")))
        self.assertEqual(before, (ready.read_bytes(), report_file.read_bytes()))
        self.assertIn("Draft PDF exported", win.statusBar().currentMessage())

    def test_resume_limits_retain_pending_human_only_quality_gate(self):
        from core.run_budget import RunBudget
        budget = RunBudget(max_requests=1)
        budget.reserve("one", 1, 1)
        run = self.saved_run("run-20261029-140000", {
            "schema": 1, "status": "paused", "production_budget": budget.snapshot()})
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        marker = {"schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION,
                  "status": "awaiting_approval", "gates_required": True,
                  "production_budget": {"requests": 1, "max_requests": 1}}
        for phase, gate, enabled in (("layers", "literature", False), ("final_gate", "quality", True)):
            marker["progress"] = {"phase": phase, "pending_gates": [gate]}
            (run / "context" / "resume.json").write_text(json.dumps(marker), encoding="utf-8")
            self.assertEqual(ui_main.MainWindow._labs_checkpoint_resumable(run), enabled)

    def test_run_success_does_not_label_unvalidated_content_as_complete(self):
        win = self.window()
        win._on_crew_done({"status": "needs_review", "execution_status": "complete",
                           "validation_passed": False})
        self.assertIn("Run complete. Draft needs review", win.lbl_crew_run_status.text())
        self.assertEqual(win.lbl_crew_run_status.property("state"), "warning")
        win._on_crew_done({"status": "needs_review", "execution_status": "error",
                           "production_usage": {"requests": 13, "max_requests": 13}})
        self.assertIn("Run request limit reached", win.lbl_crew_run_status.text())
        win._on_crew_done({"status": "awaiting_approval", "pending_gates": ["literature"],
                           "production_usage": {"requests": 13, "max_requests": 13}})
        self.assertIn("Run request limit reached", win.lbl_crew_run_status.text())
        self.assertNotIn("Resume", win.crew_timeline.text())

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
