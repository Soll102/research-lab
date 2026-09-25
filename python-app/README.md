# NewsReports — bản PySide6 (nhẹ, 1 người dùng)

Desktop app thu thập tin công nghệ + GitHub trending + AI tóm tắt & gợi ý ý tưởng.

```
python-app/
  app.py            ← chạy file này
  core/             ← code chính (giao diện, API, lưu trữ, theme)
  .env              ← key của bạn (không push git)
  .env.example      ← mẫu config
  requirements.txt
  build_exe.ps1     ← hướng dẫn đóng gói .exe
```

## Chạy

```powershell
cd python-app
python -m pip install -r requirements.txt
python app.py
```

## Cấu hình AI

Mục **Cài đặt** trên thanh bên trái → dán key từ https://openrouter.ai/keys → Lưu.
Model mặc định: `nex-agi/nex-n2.5-pro:free`.

## Đóng gói .exe

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --icon app.ico --name NewsReports app.py
```

Dữ liệu lưu local tại `%LOCALAPPDATA%\NewsReports\store.json`.
