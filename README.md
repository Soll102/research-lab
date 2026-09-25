# NewsReports — Radar công nghệ (nhánh `design`)

Desktop app PySide6: tin HackerNews / Dev.to + GitHub trending (khớp 1:1 với github.com/trending) + AI chat OpenRouter.

Code nằm trong `python-app/`. Hướng dẫn chi tiết: [python-app/README.md](python-app/README.md).

## Tính năng (bản thiết kế mới — theme Slate)

- **Sidebar trái**: Tin tức / Trending / Papers / AI / Đã lưu / Cài đặt (thay tab trên đầu)
- **Tin tức**: thẻ có badge nguồn màu (HN hổ phách / Dev.to xanh), chọn nhiều tin để AI xử lý, tìm kiếm debounce, lưu tin bằng nút ☆
- **Trending thật**: đọc trực tiếp `github.com/trending` (Ngày / Tuần / Tháng + lọc ngôn ngữ), hiện **"+N sao hôm nay/tuần này/tháng này"**; lỗi mạng tự fallback về Search API
- **Papers nghiên cứu**: 4 nguồn free không cần key — **arXiv** (mới nhất), **HuggingFace Daily Papers** (hot trong ngày), **Semantic Scholar** & **OpenAlex** (nhiều trích dẫn); tìm theo chủ đề + lọc khoảng năm; mở PDF trực tiếp từ thẻ; chọn paper đưa vào AI tóm tắt / gợi ý ý tưởng
- **AI chat liền mạch**: tóm tắt **chi tiết, đầy đủ** → gợi ý ý tưởng → hỏi thêm trong **một luồng hội thoại** (tin + repo + paper cùng lúc); trả lời **streaming** có chống giật (gom chunk + ghim đáy cùng nhịp layout); hỏi nối mạch có ngữ cảnh; chip "Đã chọn" bấm ✕ để bỏ chọn tại chỗ; đổi model nhanh ngay trên trang; lịch sử dạng ngăn kéo; khôi phục 4 lượt chat gần nhất khi mở lại app (bản dài được rút gọn)
- **Đã lưu**: trang riêng tập hợp các tin và paper đã bookmark
- **Icon radar** riêng cho exe (theme Slate)

## Chạy

```powershell
cd python-app
python -m pip install -r requirements.txt
python app.py
```

## Đóng gói exe

```powershell
cd python-app
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --icon app.ico --name NewsReports app.py
```

File exe: `python-app/dist/NewsReports.exe`.
