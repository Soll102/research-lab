# NewsReports — Radar công nghệ (nhánh `design`)

Desktop app PySide6: tin HackerNews / Dev.to + GitHub trending (khớp 1:1 với github.com/trending) + AI chat OpenRouter.

Code nằm trong `python-app/`. Hướng dẫn chi tiết: [python-app/README.md](python-app/README.md).

## Tính năng (bản thiết kế mới — theme Slate)

- **Sidebar trái**: Tin tức / Trending / Papers / AI / Đã lưu / Cài đặt (thay tab trên đầu)
- **Tin tức**: thẻ có badge nguồn màu (HN hổ phách / Dev.to xanh), chọn nhiều tin để AI xử lý, tìm kiếm debounce, lưu tin bằng nút ☆
- **Trending thật**: đọc trực tiếp `github.com/trending` (Ngày / Tuần / Tháng + lọc ngôn ngữ), hiện **"+N sao hôm nay/tuần này/tháng này"**; lỗi mạng tự fallback về Search API
- **Papers nghiên cứu**: 4 nguồn free không cần key — **arXiv** (mới nhất), **HuggingFace Daily Papers** (hot trong ngày), **Semantic Scholar** & **OpenAlex** (nhiều trích dẫn); tìm theo chủ đề + lọc khoảng năm; mở PDF trực tiếp từ thẻ; chọn paper đưa vào AI tóm tắt / gợi ý ý tưởng
- **AI chat (nhiều cuộc trò chuyện)**: cột trái danh sách chat — tạo mới / đổi tên / xuất .md / xóa / tìm kiếm (không dấu); câu trả lời **hiện theo đoạn, mỗi đoạn một lần** (không in từng chữ) với nút **Dừng**; markdown dựng bằng parser riêng nên **không còn lỗi ký tự/dấu thừa**; hỏi tiếp mang đúng ngữ cảnh các lượt trước; đổi model + độ dài ngay trên trang; ô nhập nhiều dòng (Enter gửi, Shift+Enter xuống dòng); chip "Đã chọn" bấm ✕ để bỏ chọn tại chỗ
- **Crew (nghiên cứu tự động, sơ đồ DAG)**: Research Manager chia nhỏ câu hỏi → Literature + Data + Experiment **song song** → Evidence (khẳng định ↔ trích dẫn nguyên văn, kiểm bằng code) → Synthesizer (pattern/gap) → Critic + Idea song song → Writer → Peer Reviewer (Accept/Revise, tối đa 2 vòng); **tự quản lý hạn mức** (18 req/phút, chặn theo 1000 req/ngày UTC, chừa 60 request cho chat, đếm lưu xuống store.json); chuyển model tự động khi model free quá tải; **chống bịa số liệu/trích dẫn bằng code**; chạy code AI viết mặc định tắt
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
