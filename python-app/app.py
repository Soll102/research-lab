"""Entry point — chạy: python app.py"""
import sys
from pathlib import Path
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.ui_main import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("NewsReports")
    app.setOrganizationName("NewsReports")
    qss = Path(__file__).resolve().parent / "core" / "theme.qss"
    if qss.exists():
        app.setStyleSheet(qss.read_text(encoding="utf-8"))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
