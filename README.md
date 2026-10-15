# NewsReports — Radar công nghệ (nhánh `design`)

Desktop app PySide6: tin HackerNews / Dev.to + GitHub trending (khớp 1:1 với github.com/trending) + AI chat OpenRouter.

Code nằm trong `python-app/`. Hướng dẫn chi tiết: [python-app/README.md](python-app/README.md).

## Tính năng (bản thiết kế mới — theme Slate)

- **Sidebar trái**: Tin tức / Trending / Papers / AI / Đã lưu / Cài đặt (thay tab trên đầu)
- **Tin tức**: thẻ có badge nguồn màu (HN hổ phách / Dev.to xanh), chọn nhiều tin để AI xử lý, tìm kiếm debounce, lưu tin bằng nút ☆
- **Trending thật**: đọc trực tiếp `github.com/trending` (Ngày / Tuần / Tháng + lọc ngôn ngữ), hiện **"+N sao hôm nay/tuần này/tháng này"**; lỗi mạng tự fallback về Search API; ô tìm kiếm repo (Enter để tìm theo từ khóa + lọc ngôn ngữ, ✕ để về trending)
- **Papers nghiên cứu**: 4 nguồn free không cần key — **arXiv** (mới nhất), **HuggingFace Daily Papers** (hot trong ngày), **Semantic Scholar** & **OpenAlex** (nhiều trích dẫn); tìm theo chủ đề + lọc khoảng năm; mở PDF trực tiếp từ thẻ; chọn paper đưa vào AI tóm tắt / gợi ý ý tưởng
- **AI chat (nhiều cuộc trò chuyện)**: cột trái danh sách chat — tạo mới / đổi tên / xuất .md / xóa / tìm kiếm (không dấu); câu trả lời **hiện theo đoạn, mỗi đoạn một lần** (không in từng chữ) với nút **Dừng**; markdown dựng bằng parser riêng nên **không còn lỗi ký tự/dấu thừa**; hỏi tiếp mang đúng ngữ cảnh các lượt trước; đổi model + độ dài ngay trên trang; ô nhập nhiều dòng (Enter gửi, Shift+Enter xuống dòng); chip "Đã chọn" bấm ✕ để bỏ chọn tại chỗ
- **Crew (3 loại nhiệm vụ, sơ đồ DAG)**: chọn **Nghiên cứu** (10 node đầy đủ, có viết code) / **Bài báo khoa học** (khung bài báo) / **Dự báo tương lai** (bỏ nhánh code, khung kịch bản 5–10 năm, mọi số ghi rõ ước tính); ngôn ngữ bài viết theo câu hỏi; tra **8 nguồn paper** (arXiv, Semantic Scholar, OpenAlex, HF, Crossref, PubMed, Europe PMC, DOAJ) + rerank 2 vòng (lọc rẻ bằng code rồi judge LLM theo đợt, trần mỗi nguồn); pool **10 model free** (giá 0/0) tự quét thêm model mới lúc mở app; checkbox **Hiện suy nghĩ AI** xem reasoning/output từng bước ngay khi chạy; chống bịa số liệu/trích dẫn bằng code; nút **Xuất PDF**; chống chữ Hán lọt vào báo cáo; tự tra bổ sung khi tài liệu mỏng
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
