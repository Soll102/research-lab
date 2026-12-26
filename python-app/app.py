"""Entry point — run: python app.py"""
import sys
import time
from pathlib import Path

APP_ID = "ResearchLab.Research"
_SELFTEST_APP = None

sys.path.insert(0, str(Path(__file__).resolve().parent))


def resource_path(name: str) -> Path:
    """Path to a resource file, works both as source and as a onefile exe.

    PyInstaller onefile unpacks files into a temp dir and sets sys._MEIPASS — if
    we kept using Path(__file__).parent, the exe would not find app.ico/theme.qss
    even with --add-data (this is exactly why the taskbar icon was lost and the
    theme fell off when packaging).
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def _mk_app():
    from PySide6.QtWidgets import QApplication
    global _SELFTEST_APP
    if _SELFTEST_APP is None:
        from core.ui_design import configure_font_rendering
        configure_font_rendering()
        _SELFTEST_APP = QApplication.instance() or QApplication([])
    return _SELFTEST_APP


def _run_selftest_checks() -> list:
    """Run every packaging check once; returns [(name, ok, detail), ...]."""
    checks: list = []

    def chk(name, fn):
        try:
            detail = fn() or ""
            checks.append((name, True, str(detail)))
        except Exception as e:  # noqa: BLE001
            checks.append((name, False, f"{type(e).__name__}: {e}"))

    def require_file(name):
        if not resource_path(name).is_file():
            raise FileNotFoundError(f"Missing bundled resource: {name}")
        return "OK"

    chk("theme.qss bundled", lambda: require_file("core/theme.qss"))
    chk("app.ico bundled", lambda: require_file("app.ico"))
    chk("window + HUD", _chk_window)
    chk("matplotlib chart", _chk_chart)
    chk("PDF (serif + abstract)", _chk_pdf)
    return checks


def _chk_window():
    _mk_app()
    from core.config import APP_DISPLAY_NAME
    from core.ui_main import MainWindow
    w = MainWindow(offline_check=True)
    w._set_page("crew")
    w.show()
    _mk_app().processEvents()
    w.hud.refresh()
    title = w.windowTitle()
    if not w.close():
        raise RuntimeError("Window did not close cleanly")
    if not title.startswith(APP_DISPLAY_NAME):
        raise RuntimeError(f"unexpected window title: {title!r}")
    return f"{title!r}, HUD ok"


def _chk_chart():
    _mk_app()
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    canvas = FigureCanvasAgg(Figure(figsize=(2, 1)))
    canvas.draw()
    return f"Experiment export backend={type(canvas).__name__}; usage UI is native Qt"


def _chk_pdf():
    import tempfile
    from pathlib import Path
    from core.ui_main import report_to_pdf
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "selftest.pdf"
        report_to_pdf("# T\n\n## Abstract\n\nA short abstract body.\n", str(out))
        size = out.stat().st_size
    if size < 1000:
        raise RuntimeError(f"PDF is too small: {size} bytes")
    return f"{size} bytes"


def _apply_qt_identity(app):
    from core.config import APP_DISPLAY_NAME
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setOrganizationName(APP_DISPLAY_NAME)
    app.setApplicationDisplayName(APP_DISPLAY_NAME)


def _report_profile_lock_busy(message: str, *, selftest: bool) -> None:
    if selftest:
        stream = sys.stderr if sys.stderr is not None else sys.stdout
        if stream is not None:
            print(f"LOCKED  {message}", file=stream, flush=True)
        return
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        QApplication.instance() or QApplication([])
        QMessageBox.critical(None, "Research Lab", message)
    except Exception:
        if sys.stderr is not None:
            print(message, file=sys.stderr, flush=True)


def _wait_for_window_workers(win, app, timeout_s: float = 120.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        running = [worker for worker in getattr(win, "_workers", ())
                   if getattr(worker, "isRunning", lambda: False)()]
        if not running:
            return
        app.processEvents()
        time.sleep(0.02)


def _smoke_saved_runs(win, app):
    """Time the real Saved runs action in a disposable smoke-test profile."""
    import json
    from core import config, workspace

    profile = config.data_dir().resolve()
    if workspace.root() != profile / "smoke-workspace" or profile.parent != Path.cwd().resolve():
        raise ValueError("Saved runs smoke test requires its own profile")
    timings = []
    for _ in range(50):
        win._show_labs_tool(win.labs_setup_scroll)
        app.processEvents()
        start = time.perf_counter()
        win._sidebar_quick_buttons["runs"].click()
        app.processEvents()
        # Measure until the catalog is usable, including the worker and Qt dispatch.
        while win._catalog_loading:
            if time.perf_counter() - start > 10:
                raise RuntimeError("Saved runs loading timed out")
            time.sleep(0.005)
            app.processEvents()
        if (not win.labs_runs_page.isVisible() or not win.btn_labs_open_run.isEnabled()
                or not win.cbo_labs_runs.currentData() or win.cbo_labs_runs.count() != win._LABS_RUNS_PAGE_SIZE):
            raise RuntimeError("Saved runs page is not ready")
        timings.append((time.perf_counter() - start) * 1000)
    win.txt_labs_runs_search.setText("unique-tail-marker")
    if Path(win.cbo_labs_runs.currentData()).name != "run-0249":
        raise RuntimeError("Unexpected saved run selection")
    start = time.perf_counter()
    win.btn_labs_open_run.click()
    app.processEvents()
    open_ms = (time.perf_counter() - start) * 1000
    checked = 0
    for version in ("original", "revised", "original"):
        win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData(version))
        app.processEvents()
        text = win.crew_rep_scroll.toPlainText()
        if (not win.crew_rep_scroll.isVisible() or win.cbo_report_version.currentData() != version
                or not text.startswith(version.title() + " paragraph 0.")
                or len(text.splitlines()) != 1000 or text.split() != win._crew_report.split()):
            raise RuntimeError("Saved draft view does not match the selected version")
        checked += 1
    # Frozen GUI executables do not have stdout. Record only counts and timings.
    with (profile / "runs-smoke.json").open("x", encoding="utf8") as output:
        json.dump({"elapsed_ms": timings, "runs": len(win._labs_runs_all),
                   "open_ms": open_ms, "versions_checked": checked,
                   "tail_matches": len(win._labs_runs_filtered)}, output)


def main(*, benchmark_tools=None):
    selftest = "--selftest" in sys.argv
    smoke_runs = sys.argv[1:] == ["--smoke-test", "--saved-runs"]
    smoke = sys.argv[1:] == ["--smoke-test"] or smoke_runs
    # Windows groups taskbar buttons + shows the correct icon per AppUserModelID.
    # Without this line, the taskbar may show the default icon instead of app.ico
    # even though the exe has the icon embedded.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
    from core import profile_lock
    try:
        profile_lock.acquire_profile_lock()
    except profile_lock.ProfileLockBusy as exc:
        _report_profile_lock_busy(str(exc), selftest=selftest)
        raise SystemExit(2)
    exit_code = 0
    try:
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication
        from core.config import APP_DISPLAY_NAME
        from core.ui_design import configure_font_rendering, configure_typography
        configure_font_rendering()
        app = QApplication(sys.argv)
        _apply_qt_identity(app)
        configure_typography(app)
        icon = resource_path("app.ico")
        if icon.exists():
            app.setWindowIcon(QIcon(str(icon)))
        qss = resource_path("core") / "theme.qss"
        if qss.exists():
            from core import storage
            from core.ui_design import theme_stylesheet
            app.setStyleSheet(theme_stylesheet(storage.get_setting("theme", "light") == "dark"))
        else:
            # Even the packaging fallback keeps the clean light research workspace.
            app.setStyleSheet(
                "QMainWindow, QWidget { background: #FFFFFF; color: #344255; "
                "font-family: 'Segoe UI'; font-size: 13px; }"
            )
        if selftest:
            # A windowed PyInstaller build has no stdout. The process status remains
            # authoritative; the regular event-loop smoke check below is separate.
            results = _run_selftest_checks()
            bad = sum(1 for _, okv, _ in results if not okv)
            if sys.stdout is not None:
                for name, okv, detail in results:
                    print(f"{'PASS' if okv else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))
                print("SELFTEST " + ("OK" if not bad else f"FAILED ({bad})"), flush=True)
            exit_code = 1 if bad else 0
        else:
            from core.ui_main import MainWindow
            win = MainWindow(benchmark_tools=benchmark_tools, offline_check=smoke)
            if smoke:
                # Only suppress automatic network work, not Qt startup or teardown.
                win._set_page("crew")
            # Full window from the first frame: the default size is 1920x1080 and the
            # window starts maximized so it fills the screen (restore-down still
            # returns to 1920x1080).
            win.showMaximized()
            if smoke:
                from PySide6.QtCore import QTimer

                def verify_window():
                    if smoke_runs:
                        try:
                            _smoke_saved_runs(win, app)
                        except Exception:
                            if sys.stderr is not None:
                                import traceback
                                traceback.print_exc()
                            app.exit(1)
                            return
                    if not win.isVisible() or not win.pages["crew"].isVisible() or not win.close():
                        app.exit(1)

                QTimer.singleShot(200, verify_window)
                QTimer.singleShot(90000 if smoke_runs else 15000, lambda: app.exit(2))
            exit_code = app.exec()
            _wait_for_window_workers(win, app)
    finally:
        profile_lock.release_profile_lock()
    if selftest:
        # The chart check loads Agg; avoid its known Qt teardown conflict.
        import os
        os._exit(exit_code)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
