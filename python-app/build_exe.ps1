# Đóng gói AI Labs thành 1 file .exe (chạy 1 lần, ra dist\AI Labs.exe)
# Yêu cầu: Python + pip (PySide6 đã cài để chạy app).
#
# Hai thứ bắt buộc để exe hiển thị đúng:
#  1. --icon app.ico ............ icon của FILE exe (Explorer).
#  2. --add-data "app.ico;." .... icon của CỔ SỔ/taskbar lúc chạy
#     (app.py đọc qua resource_path(); thiếu dòng này là taskbar hiện icon mặc định).
#  3. --add-data "core/theme.qss;core" .. theme Slate (thiếu là app mở lên màu trắng;
#     app.py có fallback nền tối nhưng vẫn nên bundle cho đúng thiết kế).
#  4. AppUserModelID ............. đã set trong app.py (ctypes) để Windows gom nhóm
#     nút taskbar + hiện icon đúng, kể cả khi ghim (pin) app.
#  5. matplotlib ................ chỉ dùng cho xuất biểu đồ thí nghiệm (Agg).
#     TokenHUD dùng Qt native, không nạp matplotlib khi mở giao diện.
#     --hidden-import chỉ đúng backend, KHÔNG dùng
#     --collect-submodules ( nó nuốt cả backend tùy chọn + test + dữ liệu mẫu).
#  6. Cắt PySide6 + pygame ........ PySide6 đóng gói sẵn QtWebEngine, QtQml/Quick,
#     Qt3D, Charts, Multimedia, Pdf... tổng 632MB trong khi app chỉ dùng
#     QtCore/QtGui/QtWidgets/QtPrintSupport/QtSvg. Không cắt thì exe ~900MB.
#  7. --selftest ................ chạy `AI Labs.exe --selftest` để kiểm tra bản
#     đóng gói thật sự khởi động được (sau khi cắt module, dễ gãy lúc chạy).
param([switch]$FastStart)

$ErrorActionPreference = "Stop"

Set-Location -LiteralPath $PSScriptRoot
python -m pip install --upgrade pyinstaller
if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed ($LASTEXITCODE)." }
if (Test-Path "dist") { Remove-Item -Recurse -Force "dist" }
if (Test-Path "build") { Remove-Item -Recurse -Force "build" }

$qtTrim = @(
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick", "PySide6.QtQml", "PySide6.QtQuick",
    "PySide6.QtQuick3D", "PySide6.QtQuickWidgets", "PySide6.Qt3DCore",
    "PySide6.Qt3DRender", "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtSpatialAudio", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning",
    "PySide6.QtSerialPort", "PySide6.QtSensors", "PySide6.QtSql",
    "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtUiTools", "PySide6.QtWebChannel", "PySide6.QtWebSockets",
    "PySide6.QtWebView", "PySide6.QtXml", "PySide6.QtXmlHttpServer",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtNetworkAuth",
    "pygame", "tkinter", "IPython", "tornado", "PyQt5", "PyQt6", "PySide2"
)
$excl = @()
foreach ($m in $qtTrim) { $excl += "--exclude-module"; $excl += $m }

$taskBundleMode = if ($FastStart) { "--onedir" } else { "--onefile" }
python -m PyInstaller --noconfirm $taskBundleMode --windowed `
    --icon app.ico `
    --add-data "app.ico;." `
    --add-data "core/theme.qss;core" `
    --add-data "assets;assets" `
    --add-data "tools/orchestra_worker;tools/orchestra_worker" `
    --add-data "tools/research_worker;tools/research_worker" `
    --hidden-import PySide6.QtSvg `
    --hidden-import markdown `
    --hidden-import matplotlib.backends.backend_agg `
    --collect-data matplotlib `
    @excl `
    --name "AI Labs" `
    app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)." }
if ($FastStart) {
    Write-Host "Xong: dist\AI Labs\AI Labs.exe (no per-launch archive extraction)"
} else {
    Write-Host "Xong: dist\AI Labs.exe"
}
$taskExecutable = if ($FastStart) { '.\dist\AI Labs\AI Labs.exe' } else { '.\dist\AI Labs.exe' }
if (-not (Test-Path -LiteralPath $taskExecutable)) { throw "The build did not produce $taskExecutable." }
Write-Host "Kiem tra: & '$taskExecutable' --selftest"
