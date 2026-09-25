# NewsReports — bản PySide6 (nhẹ, 1 người dùng)

Desktop app thu thập tin công nghệ + GitHub trending + AI chat OpenRouter.

```
python-app/
  app.py            ← chạy file này
  core/             ← code chính (giao diện, API, lưu trữ, theme)
  app.ico           ← icon radar (dùng khi đóng gói exe)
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

## Tính năng

- **Tin tức** (HackerNews + Dev.to): badge nguồn màu, tìm kiếm debounce 300ms, chọn nhiều tin, bookmark (☆)
- **Trending**: scrape trực tiếp `github.com/trending` → khớp 1:1 với web, có "+N sao" trong kỳ; fallback Search API khi mạng lỗi
- **Papers nghiên cứu**: 4 nguồn free không key — arXiv (mới nhất), HuggingFace Daily Papers (hot trong ngày), Semantic Scholar & OpenAlex (nhiều trích dẫn); tìm theo chủ đề + lọc năm; mở PDF từ thẻ; chọn paper để AI xử lý
- **AI**: một luồng chat liền mạch (tóm tắt **chi tiết, đầy đủ** / ý tưởng / hỏi thêm — tin + repo + paper cùng lúc), streaming từng đoạn có chống giật (gom chunk ~7 lần/giây, ghim đáy cùng nhịp layout), hỏi nối mạch, đổi model nhanh trên header, lịch sử dạng ngăn kéo, khôi phục luồng khi mở lại (rút gọn bản dài)
- **Đã lưu**: tập hợp tin + paper đã bookmark
- Theme: Slate (than trung tính + nhấn xanh `#378ADD`) — đổi màu chỉ cần sửa `core/theme.qss` + `SOURCE_COLORS` trong `core/ui_main.py`

## Test hồi quy

```powershell
cd python-app
python tests/test_core.py
```

13 test chạy offscreen (stub toàn bộ mạng + storage, không đụng store.json thật).
Bản có mạng thật: `RUN_LIVE=1 python tests/test_core.py` (Windows PowerShell: `$env:RUN_LIVE=1; python tests/test_core.py`).

## Cấu hình AI

Mục **Cài đặt** trên thanh bên trái → dán key từ https://openrouter.ai/keys → Lưu.
Model mặc định: `nex-agi/nex-n2.5-pro:free` (đổi nhanh bằng combo trên trang AI).

## Đóng gói .exe

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --icon app.ico --add-data "core/theme.qss;core" --name NewsReports app.py
```

`--add-data` bắt buộc: không có nó, exe thiếu `theme.qss` → app mở lên màu trắng.

Dữ liệu lưu local tại `%LOCALAPPDATA%\NewsReports\store.json`.

**Lưu ý cache**: `store.json` dùng chung cho mọi bản NewsReports trên máy (các biến thể khác cũng ghi vào đây). Cache của bản này dùng tiền tố riêng (`news_`, `trend_v4_`, `papers_v2_`) và mọi giá trị đọc ra đều được ép kiểu an toàn — nhưng nếu bạn phát triển biến thể khác, hãy dùng tiền tố cache riêng để tránh xung đột schema.
