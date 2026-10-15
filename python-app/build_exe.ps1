# Đóng gói NewsReports thành 1 file .exe (chạy 1 lần, ra dist\NewsReports.exe)
# Yêu cầu: Python + pip (PySide6 đã cài để chạy app).
#
# Hai thứ bắt buộc để exe hiển thị đúng:
#  1. --icon app.ico ............ icon của FILE exe (Explorer).
#  2. --add-data "app.ico;." .... icon của CỬA SỔ/taskbar lúc chạy
#     (app.py đọc qua resource_path(); thiếu dòng này là taskbar hiện icon mặc định).
#  3. --add-data "core/theme.qss;core" .. theme Slate (thiếu là app mở lên màu trắng;
#     app.py có fallback nền tối nhưng vẫn nên bundle cho đúng thiết kế).
#  4. AppUserModelID ............. đã set trong app.py (ctypes) để Windows gom nhóm
#     nút taskbar + hiện icon đúng, kể cả khi ghim (pin) app.
$ErrorActionPreference = "Stop"

Set-Location -LiteralPath $PSScriptRoot
python -m pip install --upgrade pyinstaller
if (Test-Path "dist") { Remove-Item -Recurse -Force "dist" }
if (Test-Path "build") { Remove-Item -Recurse -Force "build" }
python -m PyInstaller --noconfirm --onefile --windowed `
    --icon app.ico `
    --add-data "app.ico;." `
    --add-data "core/theme.qss;core" `
    --hidden-import markdown `
    --name NewsReports `
    app.py
Write-Host "Xong: dist\NewsReports.exe"
