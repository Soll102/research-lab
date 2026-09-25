# Chạy app
python app.py

# Đóng gói .exe 1 file (cần PyInstaller)
python -m pip install pyinstaller
# PowerShell — --add-data BẮT BUỘC: không có theme.qss thì exe mở lên màu trắng
python -m PyInstaller --noconfirm --onefile --windowed --icon app.ico --add-data "core/theme.qss;core" --name NewsReports app.py
# file exe: dist\NewsReports.exe
