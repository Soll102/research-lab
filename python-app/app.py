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


def main():
    # Windows groups taskbar buttons + shows the correct icon per AppUserModelID.
    # Without this line, the taskbar may show the default icon instead of app.ico
    # even though the exe has the icon embedded.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("AI Labs")
    app.setApplicationDisplayName("AI Labs")
    app.setOrganizationName("AI Labs")
    icon = resource_path("app.ico")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    qss = resource_path("core") / "theme.qss"
    if qss.exists():
        app.setStyleSheet(qss.read_text(encoding="utf-8"))
    else:
        # onefile exe missing data file (forgot --add-data) → fallback dark background,
        # never let the app turn white because the theme is lost
        app.setStyleSheet(
            "QMainWindow, QWidget { background: #0F1013; color: #E8EAED; "
            "font-family: 'Segoe UI'; font-size: 13px; }"
        )
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
