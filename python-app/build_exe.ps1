# Đóng gói Research Lab thành 1 file .exe (chạy 1 lần, ra dist\Research Lab.exe)
# Yêu cầu: Windows x64 + Python 3.11+.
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
#  7. requirements-win.lock.txt .. khóa toàn bộ runtime/build dependencies và hashes.
#  8. --hidden-import ............. giữ các module imported dynamically by the
#     existing UI/service code, including local untracked user modules.
param([switch]$FastStart, [switch]$UseInstalledPython)

$ErrorActionPreference = "Stop"

function Get-BuildPythonInfo {
    param([string]$Executable)
    $identityJson = & $Executable -I -B -c "import json, sys, sysconfig; print(json.dumps({'version': list(sys.version_info[:2]), 'platform': sysconfig.get_platform()}))"
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect Python identity ($LASTEXITCODE)." }
    try {
        $info = $identityJson | ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw "Could not parse Python identity for $Executable."
    }
    if ($info.version.Count -ne 2 -or $info.version[0] -ne 3 -or $info.version[1] -lt 11 -or
        $info.platform -cne "win-amd64") {
        throw "Windows x64 Python 3.11+ is required; found $identityJson."
    }
    return $info
}

Set-Location -LiteralPath $PSScriptRoot
$bootstrapPython = (Get-Command python -ErrorAction Stop).Source
$bootstrapInfo = Get-BuildPythonInfo $bootstrapPython
$releaseInputCheck = Join-Path $PSScriptRoot "tools\check_release_inputs.py"
& $bootstrapPython -I -B $releaseInputCheck --root $PSScriptRoot
if ($LASTEXITCODE -ne 0) {
    throw "Release packaging input preflight failed ($LASTEXITCODE); do not publish a partial build."
}

if ($UseInstalledPython) {
    # No venv creation, pip installation or download. Lock verification below
    # refuses to build if this interpreter does not already match exactly.
    $buildPython = $bootstrapPython
} else {
    $buildEnvironment = Join-Path $PSScriptRoot ".venv-win-build"
    $buildPython = Join-Path $buildEnvironment "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $buildPython)) {
        & $bootstrapPython -m venv $buildEnvironment
        if ($LASTEXITCODE -ne 0) { throw "Build venv creation failed ($LASTEXITCODE)." }
    }
    $buildInfo = Get-BuildPythonInfo $buildPython
    if (($buildInfo.version -join '.') -cne ($bootstrapInfo.version -join '.')) {
        throw "Build environment Python differs from the bootstrap interpreter; choose a matching Python before reusing this environment."
    }
    & $buildPython -m pip install --disable-pip-version-check --require-hashes `
        -r (Join-Path $PSScriptRoot "requirements-win.lock.txt")
    if ($LASTEXITCODE -ne 0) { throw "Locked dependency installation failed ($LASTEXITCODE)." }
    & $buildPython -m pip check
    if ($LASTEXITCODE -ne 0) { throw "Locked dependency consistency check failed ($LASTEXITCODE)." }
}

$qtTrim = @(
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick", "PySide6.QtQml", "PySide6.QtQuick",
    "PySide6.QtQuick3D", "PySide6.QtQuickWidgets", "PySide6.Qt3DCore",
    "PySide6.Qt3DRender", "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    # Keep QtPdf and QtPdfWidgets for the local paper reader and page annotations.
    "PySide6.QtSpatialAudio",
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
# Defense for the same nonrelease prefixes rejected by source dependency checks.
# A required import of one is an error before packaging, never a silent omission.
$releaseExcludedNamespaces = @(
    "data", "storage", "dist", "build", "output", "venv", "tests", "benchmarks",
    "experiments", "skills", "__pycache__"
)
foreach ($m in $releaseExcludedNamespaces) { $excl += "--exclude-module"; $excl += $m }

$taskBundleMode = if ($FastStart) { "--onedir" } else { "--onefile" }
$buildMode = if ($FastStart) { "onedir" } else { "onefile" }
$distPath = Join-Path $PSScriptRoot "dist\reproducible"
$workPath = Join-Path $PSScriptRoot "build\reproducible"
New-Item -ItemType Directory -Path $workPath -Force | Out-Null
$sourceSnapshot = Join-Path $workPath "source-inputs.json"
& $buildPython -I -B (Join-Path $PSScriptRoot "tools\write_build_manifest.py") `
    --capture-source --source-root $PSScriptRoot --require-installed-lock --output $sourceSnapshot
if ($LASTEXITCODE -ne 0) { throw "Release source identity preflight failed ($LASTEXITCODE)." }
$sourceIdentity = Get-Content -LiteralPath $sourceSnapshot -Raw | ConvertFrom-Json
$bundleFiles = @()
foreach ($relative in $sourceIdentity.bundle_data) {
    if ($relative -cnotmatch '^[a-zA-Z0-9_./-]+$' -or ($relative -split '/') -contains '..' -or
        $relative.StartsWith('/')) { throw "Invalid manifest data path: $relative" }
    # PyInstaller resolves input paths against --specpath, not the current
    # directory. Only destinations inside the bundle are relative.
    $source = Join-Path $PSScriptRoot $relative
    $destination = Split-Path -Parent $relative
    if ([string]::IsNullOrEmpty($destination)) { $destination = '.' }
    $bundleFiles += "--add-data"
    $bundleFiles += "$source;$destination"
}
if ($bundleFiles.Count -eq 0) { throw "No exact manifest data inputs." }
& $buildPython -I -B -m PyInstaller --noconfirm $taskBundleMode --windowed `
    --distpath $distPath `
    --workpath $workPath `
    --icon (Join-Path $PSScriptRoot "app.ico") `
    --specpath $workPath `
    @bundleFiles `
    --hidden-import PySide6.QtSvg `
    --hidden-import core.feed_http `
    --hidden-import core.labs_ui `
    --hidden-import markdown `
    --hidden-import matplotlib.backends.backend_agg `
    --collect-data matplotlib `
    @excl `
    --name "Research Lab" `
    app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)." }
if ($FastStart) {
    $taskExecutable = Join-Path $distPath "Research Lab\Research Lab.exe"
} else {
    $taskExecutable = Join-Path $distPath "Research Lab.exe"
}
if (-not (Test-Path -LiteralPath $taskExecutable)) { throw "The build did not produce $taskExecutable." }

# Brief viewer output discards record types and mixes CArchive data with PYZ
# names. Inspect the pinned reader's raw TOC; never extract or execute modules.
$archiveCheck = "import sys
from PyInstaller import __version__
from PyInstaller.archive.readers import CArchiveReader, PKG_ITEM_PYZ
from PyInstaller.loader.pyimod01_archive import PYZ_ITEM_MODULE

if __version__ != '6.22.3':
    raise RuntimeError('Archive inspection requires pinned PyInstaller 6.22.3')
package = CArchiveReader(sys.argv[1])
pyz_names = [name for name, entry in package.toc.items() if entry[-1] == PKG_ITEM_PYZ]
if pyz_names != ['PYZ.pyz']:
    raise RuntimeError('Expected exactly one embedded PYZ.pyz Python archive')
pyz = package.open_embedded_archive(pyz_names[0])
for module in ('core.feed_http', 'core.labs_ui'):
    entry = pyz.toc.get(module)
    if (not isinstance(entry, tuple) or len(entry) != 3
            or type(entry[0]) is not int or entry[0] != PYZ_ITEM_MODULE):
        raise RuntimeError('Packaged archive is missing Python module ' + module)
print('Required Python modules verified in embedded PYZ.pyz.')
"
& $buildPython -I -B -c $archiveCheck $taskExecutable
if ($LASTEXITCODE -ne 0) { throw "Could not verify packaged Python modules ($LASTEXITCODE)." }

$manifest = Join-Path $distPath "build-manifest.json"
$taskArtifact = if ($FastStart) { Split-Path -Parent $taskExecutable } else { $taskExecutable }
& $buildPython -I -B (Join-Path $PSScriptRoot "tools\write_build_manifest.py") `
    --artifact $taskArtifact `
    --lock (Join-Path $PSScriptRoot "requirements-win.lock.txt") `
    --source-root $PSScriptRoot --source-snapshot $sourceSnapshot --build-mode $buildMode `
    --require-installed-lock --verify-sandbox-bundle --output $manifest
if ($LASTEXITCODE -ne 0) { throw "Build manifest generation failed ($LASTEXITCODE)." }
Write-Host "Build output: $taskExecutable"
Write-Host "Build manifest: $manifest"
