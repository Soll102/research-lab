# Workflow v1.0 trên Research Lab

Mở ứng dụng bằng `python python-app/app.py`. Trang **Workflow v1.0** mở nghiên cứu cập nhật gần nhất trong workspace hiện tại. **Home** vẫn mở các dự án và công cụ Labs cũ.

## Từ ý tưởng tới kế hoạch

1. Chọn **New study**, điền câu hỏi và các giới hạn. **Save idea** lưu tại máy. **Open study…** tìm theo tiêu đề hoặc mã lượt. **Delete** cần xác nhận và giữ nguyên các tệp đã xuất.
2. Trong **Settings**, lưu khóa OpenRouter và chọn model miễn phí đã xác minh. Workflow dùng các vai trò Reviewer cho sàng lọc và Writer cho thiết kế, viết bài. Vai trò chưa gán dùng model chat. Giới hạn yêu cầu và token áp dụng lũy kế cho một nghiên cứu, kể cả khi mở lại.
3. Chọn **Continue…** hoặc **Review and start…**, kiểm tra model, loại dữ liệu và truy vấn trước khi gửi. Bước 03 dùng OpenAlex, Crossref và có thể dùng arXiv khi thiếu kết quả. Mỗi lượt tìm có tối đa 6 yêu cầu GET trong 90 giây. **Stop** yêu cầu dừng và lưu tiến độ. Một yêu cầu đã gửi vẫn có thể tốn hạn mức.
4. Tại bước 07, kiểm tra các bước 01–06 và mã băm kế hoạch. Chọn **Request changes** để quay về bước 05 hoặc **Approve plan** để nhập kết quả. Muốn sửa một bước, chọn bước đó và **Edit step**. Lưu thay đổi sẽ hủy các phê duyệt phía sau. Bước 01 có nút lưu riêng.

## Kết quả và báo cáo

Tại bước 08, chọn CSV UTF-8 có tiêu đề hoặc JSON dạng mảng các đối tượng đồng nhất. Giới hạn xem trước là 4 MiB, 100 cột và 10 dòng đầu. Ứng dụng kiểm tra toàn bộ các dòng trước khi cho nhập. Chọn cột số cần phân tích, có thể thêm cột nhóm và biến X. Chỉ các cột được chọn được lưu vào hồ sơ.

**Analyze locally** tính thống kê tại máy và dừng trước khi gửi dữ liệu cho bước viết bài. Chọn bước 09 để xem bảng. Kiểm tra cả tên nhóm và thống kê trước khi đồng ý gửi cho OpenRouter. Tại bước 12, đọc lại bản thảo và kiểm chứng số liệu, nguồn trích dẫn. **Sign off** cho phép xuất cục bộ ở bước 13. Bản thảo vẫn cần được đánh giá khoa học độc lập.

Chọn bước 11 và mở **Changes from step 10** để xem các dòng đã thêm hoặc bỏ. Các mục **Review** hiển thị điểm và nhận xét của từng vòng. Có thể đối chiếu **Markdown source** với bản trình bày trước khi ký. Tệp Markdown giữ nguyên văn bản đã duyệt. Tệp LaTeX chuyển tiêu đề và nội dung sang văn bản TeX đơn giản.

Lịch sử SQLite thuộc hồ sơ Windows, được phân theo đường dẫn workspace. Tệp xuất nằm trong `exports/workflow/<run_id>/export` của workspace. Sao chép riêng thư mục xuất sang máy khác chỉ mang theo kết quả.
