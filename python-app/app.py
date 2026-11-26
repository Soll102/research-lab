"""Entry point — run: python app.py"""
import sys
from pathlib import Path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.ui_main import MainWindow

APP_ID = "AILabs.Research"


def resource_path(name: str) -> Path:
    """Path to a resource file, works both as source and as a onefile exe.

    PyInstaller onefile unpacks files into a temp dir and sets sys._MEIPASS — if
    we kept using Path(__file__).parent, the exe would not find app.ico/theme.qss
    even with --add-data (this is exactly why the taskbar icon was lost and the
    theme fell off when packaging).
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def _run_selftest_checks() -> list:
    """Run every packaging check once; returns [(name, ok, detail), ...]."""
    checks: list = []

    def chk(name, fn):
        try:
            detail = fn() or ""
            checks.append((name, True, str(detail)))
        except Exception as e:  # noqa: BLE001
            checks.append((name, False, f"{type(e).__name__}: {e}"))

    chk("theme.qss bundled",
        lambda: "OK" if (resource_path("core") / "theme.qss").is_file()
        else "MISSING theme.qss")
    chk("app.ico bundled",
        lambda: "OK" if resource_path("app.ico").is_file() else "MISSING app.ico")
    chk("window + HUD", _chk_window)
    chk("matplotlib chart", _chk_chart)
    chk("PDF (serif + abstract)", _chk_pdf)
    return checks


def _mk_app():
    from PySide6.QtWidgets import QApplication
    global _SELFTEST_APP
    if _SELFTEST_APP is None:
        from core.ui_design import configure_font_rendering
        configure_font_rendering()
        _SELFTEST_APP = QApplication.instance() or QApplication([])
    return _SELFTEST_APP


_SELFTEST_APP = None


def _chk_window():
    _mk_app()
    from core.ui_main import MainWindow, enable_dark_title_bar
    w = MainWindow()
    w._set_page("crew")
    w.show()
    _mk_app().processEvents()
    n = w.hud.refresh() or 0
    title = w.windowTitle()
    w.close()
    if "AI Labs" not in title:
        raise RuntimeError(f"window title sai: {title!r}")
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
    out = str(Path(tempfile.mkdtemp()) / "selftest.pdf")
    report_to_pdf("# T\n\n## Abstract\n\nA short abstract body.\n", out)
    size = Path(out).stat().st_size
    if size < 1000:
        raise RuntimeError(f"PDF qua nho: {size} bytes")
    return f"{size} bytes"


def main():
    selftest = "--selftest" in sys.argv
    # Windows groups taskbar buttons + shows the correct icon per AppUserModelID.
    # Without this line, the taskbar may show the default icon instead of app.ico
    # even though the exe has the icon embedded.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
    from core.ui_design import configure_font_rendering, configure_typography
    configure_font_rendering()
    app = QApplication(sys.argv)
    app.setApplicationName("AI Labs")
    app.setApplicationDisplayName("AI Labs")
    app.setOrganizationName("AI Labs")
    configure_typography(app)
    icon = resource_path("app.ico")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    qss = resource_path("core") / "theme.qss"
    if qss.exists():
        from core import storage
        from core.ui_design import theme_stylesheet
        app.setStyleSheet(theme_stylesheet(storage.get_setting("theme", "dark") != "light"))
    else:
        # onefile exe missing data file (forgot --add-data) → fallback dark background,
        # never let the app turn white because the theme is lost
        app.setStyleSheet(
            "QMainWindow, QWidget { background: #0F1013; color: #E8EAED; "
            "font-family: 'Segoe UI'; font-size: 13px; }"
        )
    win = MainWindow()
    # Full window from the first frame: the default size is 1920x1080 and the
    # window starts maximized so it fills the screen (restore-down still
    # returns to 1920x1080).
    win.showMaximized()
    if selftest:
        # --selftest đã tự dựng/thử cửa sổ; in kết quả ra stdout rồi thoát,
        # không vào vòng lặp sự kiện (chạy headless/CI không cần GUI lâu).
        results = _run_selftest_checks()
        for name, okv, detail in results:
            print(f"{'PASS' if okv else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))
        bad = sum(1 for _, okv, _ in results if not okv)
        print("SELFTEST " + ("OK" if not bad else f"FAILED ({bad})"))
        sys.stdout.flush()
        # os._exit bỏ qua teardown của Qt/matplotlib: nếu không, PySide6 + Agg
        # hay sập lúc thoát (STATUS_STACK_BUFFER_OVERRUN) và trả về mã lỗi dù
        # mọi kiểm tra đã PASS.
        import os as _os
        _os._exit(1 if bad else 0)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
