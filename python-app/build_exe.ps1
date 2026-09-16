# Chạy app
python app.py

# Đóng gói .exe 1 file (cần PyInstaller)
python -m pip install pyinstaller
# PowerShell:
python -m PyInstaller --noconfirm --onefile --windowed --name NewsReports app.py
# file exe: dist\NewsReports.exe
