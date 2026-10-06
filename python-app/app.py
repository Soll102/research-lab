"""Entry point — chạy: python app.py"""
import sys
from pathlib import Path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.ui_main import MainWindow

APP_ID = "NewsReports.RadarCongNghe"


def resource_path(name: str) -> Path:
    """Đường dẫn tới file tài nguyên, chạy được cả dạng source lẫn exe onefile.

    PyInstaller onefile bung file vào thư mục tạm và đặt sys._MEIPASS — nếu vẫn
    dùng Path(__file__).parent thì exe sẽ không thấy app.ico/theme.qss dù đã
    --add-data (đây chính là lý do icon taskbar mất + theme rơi khi đóng gói).
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def main():
    # Windows gom nhóm nút taskbar + hiện đúng icon theo AppUserModelID.
    # Không có dòng này, taskbar có thể hiện icon mặc định thay vì app.ico
    # dù file exe đã nhúng icon.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("NewsReports")
    app.setOrganizationName("NewsReports")
    icon = resource_path("app.ico")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    qss = resource_path("core") / "theme.qss"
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
