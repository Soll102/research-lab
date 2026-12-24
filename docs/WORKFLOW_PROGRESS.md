# Research Lab — kế hoạch và nhật ký chạy

**Cập nhật ngày 24/12/2026 • Nhánh `codex/research-workflows` • Đang kiểm thử, chưa phát hành**

Đây là nơi theo dõi chung sau mỗi lượt chạy. [Kế hoạch ban đầu](2026-12-23-research-lab-plan.md) mô tả tiêu chí nghiệm thu. [Biên bản đối chiếu](2026-12-23-workflow-verification.md) ghi hiện trạng ban đầu.

## Đang làm và bước tiếp theo

Ưu tiên hiện tại là xác nhận cả hai workflow trên dữ liệu thử, đối chiếu ngân sách khi khôi phục và chạy lại bộ kiểm tra phát hành. Các kết quả theo nhóm có thể dùng chung ca kiểm thử. Không cộng số ca giữa các hàng.

| Mốc | Trạng thái | Bằng chứng và việc còn lại |
|---|---|---|
| M1 • Đóng gói và kiểm tra Windows | Đang xác minh | Hai kiểu gói ở `3cdc31e` đã qua kiểm tra khởi động và thoát. Đang dựng lại tại `56ce885`. |
| M2 • Lưu kết quả, lịch sử, câu hỏi | Đã triển khai | Có RunSummary, lịch sử tải theo nhu cầu, RunSpec và sửa chỉ mục. Cần kiểm tra lại sau DATA-03. |
| DATA-01, PRIV-01, DATA-02a | Đã có kiểm thử | Khóa ghi, xem trước dữ liệu gửi, sao lưu và khôi phục. Cần xác nhận lại trong bộ kiểm tra cuối. |
| M3 • PRIV-02, DATA-03 | Đạt kiểm thử theo nhóm | Quyền ghi prompt `1edfba9`, chặn Resume `5bcfd6f`, bảo vệ tệp đích `0500f31`, nhất quán biên nhận `7310060`. Định danh workspace vẫn phụ thuộc đường dẫn. |
| DATA-02b • Cache riêng | Đạt kiểm thử theo nhóm | Tách cache, giới hạn 64 MiB hoặc 1.000 mục, bảo vệ bookmark, TTL và dữ liệu offline tối đa 30 ngày. p95 lưu thiết lập 4,136 ms với cache 20 MiB. Cần dựng lại gói. |
| Hai workflow dùng model miễn phí | Chạy xong, chưa đạt chất lượng | Survey4 và paper4 đã lưu, đều cần rà soát. Đã tính chi phí vòng sửa trước tại `6602b8a`. Cần cải thiện cách model gắn trích dẫn với từng nhận định. |
| M4–M6 và phát hành | Chưa nghiệm thu | Kiến trúc, truy nguồn từng câu, lịch sử phiên bản, ma trận AT-01–10, CI trên máy chủ, ký gói và thử quay lui. |

## Lượt dùng API thật

Dùng hai model OpenRouter `nvidia/nemotron-3.5-super-vl:free` và `nvidia/nemotron-3.5-lightning:free` với mức giá tối đa bằng 0. Dữ liệu thử gồm hai phép đo tổng hợp và bài báo công khai. Người vận hành kiểm thử xác nhận các mốc để kiểm tra luồng. Không có phê duyệt khoa học hay công bố. Số yêu cầu và token là lũy kế từng run, kể cả khi tiếp tục. Không cộng lại các hàng cùng mã.

| Run | Yêu cầu | Token đã ghi nhận | Kết quả | Việc tiếp theo |
|---|---:|---:|---|---|
| paper1 | 72 | 417.514 | Đã lưu sau khi phục hồi. 34/34 nhận định đã đánh giá, còn 34 vấn đề. | Rà soát diễn giải, trích dẫn và đơn vị. |
| survey1 | 80 | 460.528 | Hết lượt khi kiểm tra 71/85 nhận định. | Giữ bản nháp, không tăng hạn mức. |
| survey2 | 3 | 7.163 | Dừng tại duyệt nguồn vì JSON sai và không có bài hợp lệ. | Đã sửa việc yêu cầu lại kế hoạch một lần. |
| survey3 | 60 | 446.628 một phần | Đã lưu. 77/77 đã đánh giá, còn 33 vấn đề. Còn 129.249 token dự phòng cho lượt thiếu dữ liệu. | Xem phạm vi tóm tắt và cảnh báo nguồn. |
| paper2 | 77 | 405.124 | Đã lưu sau hai vòng sửa. 25/25 đã đánh giá, còn 25 vấn đề. | Đã sửa nhận diện giá trị và đơn vị tách riêng trong JSON. |
| paper3 | 80 | 436.001 | Hết lượt ở 18/24 nhận định của bản sửa. | Tính cả chi phí gọi lại khi dự trù vòng sửa tiếp theo. |
| survey4 | 22 | 122.140 | Hết thời gian chờ duyệt kế hoạch. Chưa tạo bài. | Đã tiếp tục từ checkpoint bên dưới. |
| survey4 tiếp tục • `a1506a9` | 71 | 428.939 | Thêm 49/49 phản hồi HTTP 200. Đã lưu bản nháp, `execution_status=complete`, `needs_review`. Đánh giá 93/93 nhận định, còn 34 cần xem lại. | Xem 7 cảnh báo trích dẫn và giới hạn nguồn. Đã hoãn vòng sửa cần ít nhất 33 yêu cầu vì chỉ còn 9. |
| paper4 • `56ce885` | 77 | 380.271 | 77/77 HTTP 200, 2 vòng sửa lần lượt dùng 25 và 24 yêu cầu. Lưu và cập nhật chỉ mục thành công, chưa đạt validation. Đã đánh giá 28/32 nhận định, 27 vấn đề. | 4 nhận định chưa được đánh giá. Rà lại cách chọn ID trích dẫn. Không lưu tệp request chứa prompt trong chế độ tối thiểu. |

Ba run paper1, paper2 và survey3 đã được mở lại ở hồ sơ thử trống. Mỗi run đã sửa chỉ mục hai lần, chỉ còn một dòng, không kết nối mạng, giữ nguyên 1.140 tệp. Trạng thái chạy hoàn tất và trạng thái bản thảo cần duyệt được hiển thị riêng.

Lượt tiếp tục survey4 dùng đúng phiên bản tạo checkpoint để kiểm tra phục hồi qua CrewWorker. Paper4 dùng cùng worker với dữ liệu tổng hợp và hai phép đo đơn lẻ. Tệp `08_report.md` và `08d_article_audit.json` ở `tmp/live24-state/<mã>/runs/run-<mã>/` là dữ liệu QA cục bộ, ngoài Git.

## Biên nhận QA từ run đã lưu

Chạy `python -I -B -X utf8 python-app/tests/record_workflow_progress.py <thư-mục-run> <mã-QA> <commit> --append` từ thư mục gốc để thêm biên nhận. Bỏ `--append` để xem trước. Mỗi lần lưu có một biên nhận. Nếu tiếp tục cùng một run thì lấy hàng mới nhất. Công cụ chỉ đọc dữ liệu cục bộ, không gọi API. Lượt chưa có biên nhận vẫn được ghi thủ công ở bảng trên.

| Mã QA | Commit | Trạng thái chạy | Bản thảo | Yêu cầu HTTP | Token đầy đủ | Số vấn đề |
|---|---|---|---|---:|---:|---:|
| survey4 | `a1506a9` | complete | needs_review | 71 | 428.939 | 34 | <!-- receipt-e256d32e782212656f5816a962176732d58406bb757e8ea219a0ff4ff477af05 -->
| paper4 | `56ce885` | complete | needs_review | 77 | 380.271 | 27 | <!-- receipt-101e000a625eb4ba159970871adf4ec5600dff55d5232487ecfe77efafdad688 -->
<!-- end-qa-receipts -->

## Nhật ký xác minh

Mỗi dòng mới ghi phạm vi, kết quả, phần chưa đạt và bước xử lý. Chỉ ghi số liệu tổng hợp, không đưa khóa, nội dung yêu cầu riêng tư hay dữ liệu gốc vào Git.

| Lượt | Kết quả | Kết luận |
|---|---|---|
| full24a | 2.540 đạt, 82 kiểm tra con đạt, 19 bỏ qua | Đạt tại `06112b7`. |
| full24b | 2.554 đạt, 5 lỗi, 19 bỏ qua | Lỗi hợp đồng tóm tắt. Đã khắc phục ở `4e3a370`. |
| m2a / m2b | 2.559 / 2.567 đạt | Mỗi lượt bỏ qua 19 ca. |
| data01a / ui01a | 2.576 / 2.588 đạt | Mỗi lượt bỏ qua 19 ca. |
| priv01a / data02a | 2.597 / 2.602 đạt | Mỗi lượt bỏ qua 19 ca. |
| priv02a | 2.604 đạt, 7 lỗi, 19 bỏ qua | Kiểm tra phụ thuộc nội dung nhật ký chi tiết. |
| data03-regression | 247 đạt, 1 lỗi | Run thiếu định danh workspace và hết lượt chưa hiện đủ lý do. |
| data03a | Dừng giữa chừng | Không có kết luận toàn bộ. Gói Windows đã qua cả hai kiểu. |
| progress01 | 53 đạt | PRIV-02, ngữ cảnh nguồn và tiếp tục run. Chỉ ghi prompt khi cả chính sách và checkpoint cho phép. |
| progress02 | 123 đạt, 39 kiểm tra con đạt | DATA-03, UI, budget, project và authoring. Chặn tiếp tục trước khi mở báo cáo, hiển thị đồng thời giới hạn và lý do chỉ đọc. |
| perf03 | Đo đủ 3 cỡ, lỗi dọn thư mục tạm | Windows giữ thư mục đang làm việc. Đo lại sau khi rời thư mục trước khi dọn, không lấy số liệu lượt này làm kết quả nghiệm thu. |
| perf04 | Đạt ngưỡng lưu thiết lập | Windows 10 19045, i5-1135G7, RAM 8 GB, Python 3.11.9 từ source. Mỗi cỡ 5 lượt làm nóng + 50 mẫu. Cache 0 / 5 / 20 MiB có trung vị 3,443 / 3,422 / 3,399 ms và p95 4,054 / 4,305 / 4,136 ms. Mỗi lần ghi 49 byte vào store, không ghi cache. Mục tiêu p95 ≤ 25 ms tại 20 MiB. |
| progress03 | 189 đạt, 1 lỗi | Cache, bookmark, khôi phục, discovery, danh sách đóng gói và UI. Mock của test bảng điểm vẫn ném ngoại lệ thay vì trả kết quả rỗng. Sửa fixture và chạy lại nhóm liên quan. |
| progress05 | 95 đạt | Bài viết, ngân sách, tiếp tục và chế độ giải thích. Tái hiện bằng kiểm thử offline trường hợp paper3 đã dùng 22 yêu cầu cho vòng trước và còn 21. Đã hoãn vòng mới, không trừ thêm lượt. |
| progress04 | 68 đạt | Kiểm tra lại bảng điểm, cache, backup, bookmark và hiệu năng. Hiển thị rõ dữ liệu cũ khi làm mới thất bại. Đã xử lý lỗi duy nhất của progress03. |
| progress06-pkg | Chưa chạy được | Chính sách PowerShell chặn khởi động script cục bộ. Thử lại bằng quy trình dựng gói của dự án trong phiên riêng. |
| progress06 • collect / validate-labs / validate-research | Thu thập 2.657 ca, đã xác thực dữ liệu benchmark | Labs 10 ca, 8 nguồn. Research 12 ca thuộc 6 nhóm, 10 nguồn. Đây là kiểm tra dữ liệu đầu vào, không tính là điểm chất lượng của model. |
| progress07 | 27 đạt | DATA-03 chặn tệp dự án khác nội dung tại B. Giả lập lỗi khi tạo bản sao, ghi dự án và công bố thư mục run. Không để lại nhánh dở hoặc thay byte của tệp ban đầu. |
| progress08 | 122 đạt | Xem trước và Resume dùng chung cách đối chiếu ngân sách. Nhận đủ 3 yêu cầu gồm 2 đang chờ, dùng 275 giây thay vì mốc 420 cũ. Chặn biên nhận hỏng hoặc mất lượt. |
| progress09 | Chưa chạy ca nào | Chọn sai tên tệp test RunSummary. Chạy lại với test_run_summary_contract.py. |
| progress09b | 26 đạt | Không lộ trường tự do của dữ liệu thử. Chặn bản thảo bị thay đổi, ghi lặp không tạo dòng trùng. Đã đọc lại biên nhận survey4. |
| progress06b • onedir | Đạt tại `56ce885` | Đầu vào, 13 kiểm tra Windows, 29 kiểm tra review, inventory, boundaries, CLI, bản thư mục và kiểm tra khởi động/thoát đã qua. Gói một tệp đang dựng. |
| progress10 | 191 đạt, 2 bỏ qua | Kiểm tra chỉ dẫn chọn trích dẫn và trường hợp không có bằng chứng. Hai ca tùy chọn cần biên nhận lưu trữ ngoài bộ test. |
