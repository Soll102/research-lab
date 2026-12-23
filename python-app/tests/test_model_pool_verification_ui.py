"""Offline tests of Settings > Free model catalog > My pool > Test compatibility."""

import unittest
from unittest.mock import patch

import test_labs_ui as fixture
from core import model_catalog, ui_main
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox


MID = "vendor/compat-fixture:free"
SENTINEL = "<private-provider-response> sk-test-not-a-real-key"


class PoolVerificationUiTests(unittest.TestCase):
    def setUp(self):
        env = fixture.LabsUiTests()
        env.setUp()
        self.addCleanup(env.tearDown)
        model_catalog.scan_available_models(lambda: {"data": [
            {"id": MID, "context_length": 8000, "pricing": {"prompt": "0", "completion": "0"}}
        ]})
        model_catalog.set_pool_model(MID)
        with (patch.object(ui_main.MainWindow, "_start_background_work"),
              patch.object(ui_main.MainWindow, "load_news"),
              patch.object(ui_main, "enable_dark_title_bar")):
            self.window = ui_main.MainWindow()
            env.windows.append(self.window)
            self.window.resize(1450, 850)
            self.window.show()
            fixture.APP.processEvents()
            QTest.mouseClick(self.window.nav["settings"], Qt.LeftButton)
            fixture.APP.processEvents()
        self.page = self.window.pages["settings"]
        self.panel = self.window.model_pool_panel
        self.panel.select_pool(MID)
        fixture.APP.processEvents()

    def confirm_from_settings(self, choice):
        self.page.ensureWidgetVisible(self.panel.verify)
        self.assertTrue(self.panel.verify.isVisible())
        self.assertTrue(self.panel.verify.isEnabled())
        seen = []
        timer = QTimer()

        def answer():
            modal = fixture.APP.activeModalWidget()
            if isinstance(modal, QMessageBox):
                seen.append(modal.text())
                timer.stop()
                QTest.mouseClick(modal.button(choice), Qt.LeftButton)

        timer.timeout.connect(answer)
        timer.start(10)
        try:
            QTest.mouseClick(self.panel.verify, Qt.LeftButton)
        finally:
            timer.stop()
        self.assertEqual(len(seen), 1)
        self.assertIn("one fixed", seen[0])
        self.assertIn(MID, seen[0])

    def wait_for_status(self):
        for _ in range(150):
            fixture.APP.processEvents()
            if self.window._model_scan_worker is None:
                break
            QTest.qWait(20)
        self.assertIsNone(self.window._model_scan_worker)
        self.assertTrue(self.panel.verify.isEnabled())
        self.assertTrue(self.panel.action_status.isVisible())
        self.assertEqual(self.panel.action_status.textFormat(), Qt.PlainText)
        status = self.panel.action_status.text()
        self.assertNotIn(SENTINEL, status)
        self.assertNotIn("sk-test", status)
        return status

    def test_cancel_does_not_probe_scan_or_enqueue(self):
        with (patch.object(model_catalog, "verify_pool_model") as probe,
              patch.object(model_catalog, "scan_available_models") as scan):
            self.confirm_from_settings(QMessageBox.Cancel)
            QTest.qWait(30)
        probe.assert_not_called()
        scan.assert_not_called()
        self.assertIsNone(getattr(self.window, "_model_scan_worker", None))

    def test_actual_clicks_report_actionable_failures_without_raw_text(self):
        cases = {
            "missing_key": "No OpenRouter API key is saved",
            "credential_store": "Windows credential store",
            "authentication": "OpenRouter rejected authentication",
            "credit": "account credit restriction",
            "access": "did not allow this route",
            "quota": "blocked this test at its request limit",
            "timeout": "test timed out",
            "network": "Check your internet connection",
            "rate_limited": "rate-limited",
            "shared_pool_busy": "free provider route is busy",
            "stale_catalog": "Scan the free catalog",
            "invalid_model": "not an eligible free model ID",
            "pool_changed": "no longer enabled in My pool",
            "context_changed": "provider, key or pool selection changed",
            "busy": "catalog operation is already running",
            "cancelled": "test was stopped",
            "service": "upstream provider",
            "incompatible": "did not support the compatibility test",
            "reasoning_required": "A new confirmed test in this app session",
            "empty_response": "no complete test reply",
            "internal": "note the model ID and time",
        }
        for category, expected in cases.items():
            with self.subTest(category=category):
                error = model_catalog.PoolVerificationError(category)
                with (patch.object(model_catalog, "verify_pool_model", side_effect=error) as probe,
                      patch.object(model_catalog, "scan_available_models") as scan):
                    self.confirm_from_settings(QMessageBox.Yes)
                    status = self.wait_for_status()
                    self.assertIn(expected, status)
                    self.assertIn(MID, status)
                    self.assertEqual("Scan the free catalog" in status, category == "stale_catalog")
                    probe.assert_called_once()
                    self.assertEqual(probe.call_args.args, (MID,))
                    scan.assert_not_called()

    def test_failed_model_row_and_unknown_exception_use_safe_copy(self):
        for result, expected in (
            ({"verification": "temporarily_unavailable", "verification_reason": "rate_limited",
              "details": SENTINEL}, "rate-limited"),
            ({"verification": "incompatible", "verification_reason": "incompatible",
              "details": SENTINEL}, "did not support the compatibility test"),
            ({"verification": "temporarily_unavailable", "verification_reason": SENTINEL},
             "note the model ID and time"),
            (RuntimeError(f"bogus credential detail: {SENTINEL}"), "note the model ID and time"),
        ):
            with self.subTest(expected=expected):
                args = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
                with patch.object(model_catalog, "verify_pool_model", **args) as probe:
                    self.confirm_from_settings(QMessageBox.Yes)
                    self.assertIn(expected, self.wait_for_status())
                    probe.assert_called_once()
                    self.assertFalse(self.panel.use.isEnabled())

    def test_backend_401_guides_key_save_without_retesting_or_poisoning_model(self):
        auth = {"ok": False, "provider_error": {
            "http_status": 401, "code": 401, "message": SENTINEL}, "error": SENTINEL}
        with (patch.object(model_catalog.model_health, "probe_model", return_value=auth) as probe,
              patch.object(model_catalog, "scan_available_models") as scan):
            self.confirm_from_settings(QMessageBox.Yes)
            status = self.wait_for_status()
            self.assertIn("OpenRouter rejected authentication (401)", status)
            self.assertIn("Settings and select Save", status)
            self.assertEqual(self.panel.pool.item(0, 1).text(), "Not tested")
            self.assertFalse(self.panel.use.isEnabled())
            self.assertNotIn(MID, model_catalog.model_health.records())
            probe.assert_called_once()
            scan.assert_not_called()
