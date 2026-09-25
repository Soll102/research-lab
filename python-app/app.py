"""Entry point — chạy: python app.py"""
import sys
from pathlib import Path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.ui_main import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("NewsReports")
    app.setOrganizationName("NewsReports")
    icon = Path(__file__).resolve().parent / "app.ico"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    qss = Path(__file__).resolve().parent / "core" / "theme.qss"
    if qss.exists():
        app.setStyleSheet(qss.read_text(encoding="utf-8"))
    else:
        # exe onefile thiếu data file (quên --add-data) → fallback nền tối,
        # không bao giờ để app biến trắng vì mất theme
        app.setStyleSheet(
            "QMainWindow, QWidget { background: #0F1013; color: #E8EAED; "
            "font-family: 'Segoe UI'; font-size: 13px; }"
        )
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
