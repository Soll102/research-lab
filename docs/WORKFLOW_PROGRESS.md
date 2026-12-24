# Research Lab — kế hoạch và nhật ký chạy

**Cập nhật ngày 24/12/2026 • Nhánh `codex/research-workflows` • Đang kiểm thử, chưa phát hành**

Đây là nơi theo dõi chung sau mỗi lượt chạy. Dùng [bảng quyết định Labs](2026-12-24-labs-controls.md) để tra từng nút và [review kỹ thuật](2026-12-24-labs-senior-review.md) để tra lỗi. [Kế hoạch 23/12](2026-12-23-research-lab-plan.md) giữ các tiêu chí nghiệm thu.

**Tổng kết 24/12.** Hai workflow đều tạo được bản thảo bằng API miễn phí, vẫn cần duyệt. Paper5 đã chạy xong và lưu sau nhiều lần tiếp tục, lũy kế 67/80 yêu cầu. Đối chiếu biên nhận có 374.181 token ghi nhận từ 64 yêu cầu. Ba yêu cầu thiếu số token thực tế, trong đó hai yêu cầu hết thời gian. Tổng thực tế chưa biết. Bản cuối có 26/38 câu được model đánh giá có nguồn ủng hộ, 6 chưa chắc chắn và 6 thiếu nguồn. Cửa sổ Claim evidence lọc và tô sáng đúng 38/38 câu.

**Kiểm tra số liệu.** Hồ sơ gốc của Paper5 còn 20/30 mục chưa xác minh. Khi đọc lại cùng bản thảo bằng `554deb4`, còn 16/30 mục gồm 15 mục thiếu liên kết và 1 mục có số dư ngoài giá trị đã dẫn. Đã loại 4 cảnh báo giả do mã phép đo. Giữ nguyên hồ sơ đã lưu. Kiểm tra số liệu và đánh giá từng câu có thể trùng nội dung, không cộng hai nhóm lỗi.

**Kiểm thử gần nhất.** Mã ứng dụng `00cb291` có 2.743 ca đạt, 85 kiểm tra con đạt, 0 lỗi và 19 ca bỏ qua. Trong đó 17 ca thiếu dữ liệu cục bộ và 2 ca cần quyền tạo liên kết tượng trưng. Cả hai gói Windows cùng phiên bản qua kiểm tra tài nguyên, khởi động, thoát và mã băm. Ca bàn phím tại `d77a727` chạy riêng, đạt cả ba kích thước cửa sổ. Lượt này dùng hồ sơ giả lập và bản sao hai run đã gọi model ở các lượt trước, không gửi thêm yêu cầu API.

**Thử sửa bài bằng API.** Hai lượt thử độc lập trên phần Results với dữ liệu giả lập dùng 2 yêu cầu và 10.574 token. Lượt đầu khớp 4/5 mục định lượng. Khi yêu cầu giữ thông số cấu hình trong bảng, lượt sau khớp 4/4 mục. Cả hai giữ nguyên bảng và phép trừ. Mở lại phần sửa không phát sinh yêu cầu mới. Chưa kiểm chứng kết quả này trên toàn bài.

**Sau [review Labs ngày 24/12](2026-12-24-labs-senior-review.md)** đã sửa Copy (`117d70d`), Polish (`7d0cc6e`), xác nhận Start (`794bc55`) và hiển thị nhánh Restore (`f5501bb`). Chỉ còn cổng cuối thì có thể duyệt cục bộ khi hết quota (`1839593`, `5a4bb8c`). Đã lọc câu chưa có nguồn hợp lệ trước khi gọi model (`f07de77`) và thêm Claim evidence để xem trạng thái, dòng và đoạn trích theo bản thảo (`2ff375b`). Xem bảng cuối trang để đối chiếu từng lượt.

## Đang làm và bước tiếp theo

**[Bảng quyết định cho từng chức năng Labs](2026-12-24-labs-controls.md)** ghi hiện trạng trước khi sửa, gồm 93 mục giữ, 62 mục phát triển và 7 mục bỏ hoặc gộp cách hiển thị. Các thay đổi sau review cần lưu ý khi thao tác trên bản mới được ghi ở bảng dưới.

| Thao tác trong Labs | Hành vi đã kiểm tra | Giới hạn còn lại |
|---|---|---|
| More → Saved runs | Từ `6ead0bb`, tìm được cả cuối câu dài mà không lưu toàn văn vào header. Từ `d2bb0a9`, phần thiếu của hồ sơ cũ được tải nền, bỏ kết quả của lần đọc cũ khi đổi danh sách hoặc chuyển tab. | Hồ sơ cũ có thể cần chờ khi tìm lần đầu. Dữ liệu lỗi, thiếu hoặc quá giới hạn có thể không tìm được bằng nội dung. Thử tìm theo tên thư mục. |
| Open và Writing evaluation | Qua hai tiến trình Qt, mở lại bản sao Survey4 và Paper5, đối chiếu đúng câu hỏi, trạng thái, mã băm bài, số yêu cầu và tình trạng ghi nhận token. | Không thể suy ra tổng token thực tế khi có yêu cầu thiếu số liệu. Thời gian mở danh sách chưa gồm thời gian hiển thị toàn văn. |
| Review draft, Review later | Chỉ duyệt cổng cuối thì không cần khóa hay quota. Duyệt sau giữ quyết định ở trạng thái chờ. | Phê duyệt bản thảo không đồng nghĩa với chấp thuận công bố. |
| Claim evidence | Trong Review, lọc theo nội dung hoặc trạng thái. Xem số dòng, lý do và đoạn trích khớp vị trí trong nguồn. | Cần hồ sơ đánh giá khớp bản đang xem. Chưa sửa từng câu trong cửa sổ này. |
| Resume | Từ `622def4`, khôi phục hợp đồng do dàn ý đã lưu tạo ra và dùng lại phần viết khớp đầu vào. Đổi hợp đồng sẽ phải kiểm tra lại. | Đã kiểm tra phục hồi ngoại tuyến. Kiểm tra API mới chỉ xác nhận dùng lại phần sửa Results. |
| Write from results | Với hồ sơ chỉ có số đo, ghi rõ phạm vi thay cho tổng quan tài liệu khi không có công bố. Dùng cùng quy tắc chèn giá trị, đơn vị và dẫn chứng khi viết và sửa. | Chỉ tự chèn phép trừ cho đúng hai số đo thời gian đủ điều kiện so sánh. Cấu hình ghi ngoài bảng vẫn có thể gây cảnh báo. |
| Export source project | Từ `90d8475`, chọn Original draft và hồ sơ CVPR hoặc ICLR để tạo dự án nguồn tại máy. | Chưa hỗ trợ dùng bản sửa làm nguồn hội nghị. |
| Export public ZIP | Tách khỏi xuất nguồn. Cần biên dịch hợp lệ và quyền xuất từng tài sản. Kiểm tra lại khi chọn xong đích. | Chỉ lưu tệp tại máy. Chưa gửi đi và chưa thử biên dịch thật trong lượt này. |
| BibTeX, RIS, LaTeX | Từ `70ed561`, mở lại run có biên nhận mới và chọn đúng phiên bản sẽ khôi phục định dạng đã lưu. Kiểm tra lại khi xuất. | Run cũ thiếu biên nhận không tự bật các nút. Không tự động gọi Polish. |

Các kết quả theo nhóm có thể dùng chung ca kiểm thử. Không cộng số ca giữa các hàng. Mỗi kết luận chỉ áp dụng cho phiên bản ghi ở hàng tương ứng.

| Mốc | Trạng thái | Bằng chứng và việc còn lại |
|---|---|---|
| M1 • Đóng gói và kiểm tra Windows | Đã kiểm tra cục bộ | Hai kiểu gói ở `00cb291` đã qua kiểm tra tài nguyên, khởi động, thoát và đối chiếu toàn bộ tệp với manifest. Chạy thử gói thư mục qua hai phiên bản rồi quay lại `554deb4` giữ nguyên 6 tệp run. Chưa chạy hết workflow từ EXE, chưa ký hoặc phát hành. |
| M2 • Lưu kết quả, lịch sử, câu hỏi | Đạt các phép đo Saved runs | Trên 250 run, cả hai gói tìm đúng 250/250 câu theo phần cuối và có p95 dưới 500 ms. Trên mã nguồn, đã kiểm tra mở bằng bàn phím, hủy tác vụ cũ và đối chiếu hai phiên bản ứng dụng. Còn kiểm tra workflow đầy đủ trong gói. |
| DATA-01, PRIV-01, DATA-02a | Đã kiểm thử theo nhóm | Đã kiểm tra chặn Polish, hủy xác nhận Start, thay đổi tệp và mở lại nhánh Restore. Chưa hoàn tất chuyển dự án kết quả sang workspace mới với đầy đủ tệp và quyền. |
| M3 • PRIV-02, DATA-03 | Đạt kiểm thử theo nhóm | Quyền ghi prompt `1edfba9`, chặn Resume `5bcfd6f`, bảo vệ tệp đích `0500f31`, nhất quán biên nhận `7310060`. Định danh workspace vẫn phụ thuộc đường dẫn. |
| DATA-02b • Cache riêng | Đạt kiểm thử theo nhóm | Tách cache, giới hạn 64 MiB hoặc 1.000 mục, bảo vệ bookmark, TTL và dữ liệu offline tối đa 30 ngày. p95 lưu thiết lập 4,136 ms với cache 20 MiB. Đã đóng gói tại `56ce885`. |
| Hai workflow dùng model miễn phí | Chạy xong, chưa đạt chất lượng | Survey4, paper4 và paper5 đã lưu, đều cần rà soát. Đã thử riêng sửa phần Results của bài giả lập tại `554deb4`. Chưa chạy lại toàn bài trên phiên bản này. |
| M4–M6 và phát hành | Chưa nghiệm thu | Kiến trúc, truy nguồn từng câu, lịch sử phiên bản, ma trận AT-01–10, CI trên máy chủ, ký gói và thử quay lui. |

## Kế hoạch tiếp theo

1. **Xuất bản thảo.** Cho tạo định dạng cục bộ từ phiên bản được chọn mà không cần gọi Polish. Thử biên dịch trong môi trường cách ly đã chuẩn bị và kiểm tra lại quyền từng tệp.
2. **Chốt M3 và lịch sử.** Tách định danh workspace khỏi đường dẫn, đối chiếu dữ liệu và quyền khi di chuyển hoặc tạo lại thư mục. Đo riêng thời gian Open bản thảo lớn. Xem xét chuyển phần quét thư mục còn lại sang nền khi mở workspace lớn.
3. **Kiểm chứng chất lượng.** Phân biệt số mô tả cấu hình với số đo và phép tính. Hướng dẫn người viết để thông số trong bảng khi cần, đánh giá lại 16 mục còn vướng của paper5 và kiểm tra tác động đến 12 câu cần xem lại. Cho sửa từng câu và đánh giá lại phần bị ảnh hưởng.
4. **Chuẩn bị M4.** Ghi nhận hành vi Start, Stop, Resume và duyệt trước khi tách phần điều phối khỏi Qt. Kiểm tra nâng cấp, quay lui và các ca nghiệm thu còn thiếu.

## Đo lại Saved runs

Trên máy Windows Core i5-1135G7, RAM 8 GiB, mỗi hàng là 50 lần mở từ Setup qua More → Saved runs trên Qt ngoài màn hình. Mốc kết thúc là lúc chọn được trang đầu. Thời gian khởi động và mở toàn văn không nằm trong kết quả này. Đo riêng từng kiểu gói.

| Kiểu chạy | Trung vị | p95 | Tìm theo phần cuối câu |
|---|---:|---:|---:|
| Mã nguồn trước sửa theo review 24/12 | 1.302,5 ms | 1.631 ms | 0/250 |
| Mã nguồn sau sửa, cùng mã ứng dụng với `00cb291` | 184,3 ms | 208,7 ms | 250/250 |
| Gói thư mục `00cb291` | 282,9 ms | 328,6 ms | 250/250 |
| Gói một tệp `00cb291` | 275,8 ms | 348,9 ms | 250/250 |

Phép đo riêng làm mới danh sách từ mã nguồn trên cùng bộ dữ liệu có p95 từ 667,3 ms xuống 153,2 ms sau tối ưu đường dẫn. Phần kiểm tra tệp đầu vào vẫn từ chối đường dẫn chuyển hướng. Khi chạy lại vui lòng giữ riêng số đo mở tab và làm mới.

Chạy từ thư mục gốc với môi trường kiểm thử Windows. Dùng `python -I -B -X utf8 python-app/tests/run_offline.py measure-runs` để đo riêng việc làm mới. Dùng `python -I -B -X utf8 python-app/tests/smoke_packaged.py source --saved-runs` để mở More → Saved runs từ Setup 50 lần. Thay `source` bằng `onedir` hoặc `onefile` khi đã dựng gói tương ứng tại cùng checkout. Lệnh tạo 250 run giả có 95 bước mỗi run trong hồ sơ tạm, đo đến khi trang đầu có thể chọn, rồi thử tìm cuối câu. Không sử dụng API. Theo dõi trường `p95_within_500_ms` riêng với mã thoát của lệnh.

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
| paper5 sau khi tiếp tục • kết thúc tại `f266034` | 67 | 374.181 một phần | Đã lưu bản thử nghiệm, `needs_review`. Đánh giá 32/38 câu, 12 câu cần xem lại. Hoãn vòng sửa dự trù 17 yêu cầu khi còn 13. | Rà dẫn chứng, số liệu và chạy lại từ đầu sau khi sửa Resume. |
| rev24e3 • `554deb4` | 1 | 5.306 | Sửa riêng Results trên dữ liệu giả lập. 4/5 mục định lượng khớp. Còn cấu hình trong văn xuôi. | Đã thử lại bằng yêu cầu cụ thể hơn ở lượt sau. |
| rev24e4 • `554deb4` | 1 | 5.268 | Cùng dữ liệu giả lập, 4/4 mục khớp. Giữ bảng, phép trừ và dùng lại checkpoint mà không gọi API thêm. | Hai lượt độc lập với Paper5. Cần đánh giá trên toàn bài. |

Ba run paper1, paper2 và survey3 đã được mở lại ở hồ sơ thử trống. Mỗi run đã sửa chỉ mục hai lần, chỉ còn một dòng, không kết nối mạng, giữ nguyên 1.140 tệp. Trạng thái chạy hoàn tất và trạng thái bản thảo cần duyệt được hiển thị riêng.

Lượt tiếp tục survey4 dùng đúng phiên bản tạo checkpoint để kiểm tra phục hồi qua CrewWorker. Paper4 dùng cùng worker với dữ liệu tổng hợp và hai phép đo đơn lẻ. Tệp `08_report.md` và `08d_article_audit.json` ở `tmp/live24-state/<mã>/runs/run-<mã>/` là dữ liệu QA cục bộ, ngoài Git.

### Đánh giá lại riêng bước kiểm chứng của paper4

Dùng `57fb098` và một ngân sách kiểm thử riêng tối đa 16 yêu cầu cho chuỗi audit4d → audit4e. Chuỗi này dùng đúng bản thảo, nguồn và quyền của paper4. Mã băm bản thảo và địa chỉ bằng chứng của tám nhóm khớp với bản gốc. Kết quả nằm ở `tmp/live24-state/audit4e/audit/08d_article_audit.json`. Không sửa kết quả hoặc hạn mức 80 yêu cầu của paper4.

| Lượt | Đã đánh giá | Được hỗ trợ | Vấn đề | Kết luận |
|---|---:|---:|---:|---|
| paper4, kiểm tra cuối | 28/32 | 8 | 27 | Thiếu bốn quyết định hợp lệ. |
| audit4d, gọi lại model thật | 31/32 | 8 | 25 | Một câu vẫn thiếu ID trích dẫn. |
| audit4e, tiếp tục từ kết quả đã lưu | 32/32 | 8 | 24 | Chỉ yêu cầu lại câu thiếu, 24 câu vẫn chưa chắc chắn. |

Độ bao phủ tăng trong lượt thử này. Tám câu có bằng chứng không thay đổi. Chưa thể kết luận chất lượng nghiên cứu tăng hoặc kết quả sẽ lặp lại với model khác. Hai lần hết thời gian chờ khiến số token thực tế chưa xác định đầy đủ.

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
| progress06b • onedir | Đạt tại `56ce885` | Đầu vào, 13 kiểm tra Windows, 29 kiểm tra review, inventory, boundaries, CLI, bản thư mục và kiểm tra khởi động/thoát đã qua. |
| progress10 | 191 đạt, 2 bỏ qua | Kiểm tra chỉ dẫn chọn trích dẫn và trường hợp không có bằng chứng. Hai ca tùy chọn cần biên nhận lưu trữ ngoài bộ test. |
| progress06b • onefile | Đạt tại `56ce885` | Dựng gói một tệp, xác minh module, selftest và smoke-test đều qua. Gói chưa chứa những thay đổi từ `0500f31` trở đi. |
| progress11 • `57fb098` | 529 đạt, 2 bỏ qua | Kiểm tra đầu vào đóng gói đạt. Chạy lại nhóm bị ảnh hưởng sau `56ce885`, gồm khôi phục, ngân sách, bài viết, bằng chứng, báo cáo, bookmark và cache. Hai ca cần dữ liệu lưu trữ tùy chọn. |
| progress06 • toàn bộ `56ce885` | 2.638 đạt, 85 kiểm tra con đạt, 19 bỏ qua, 0 lỗi | 962,07 giây. Đã chạy đủ bộ 2.657 ca. Các lượt sau ở `57fb098` là kiểm tra theo nhóm, không cộng gộp. |
| audit4a • `57fb098` | 15 yêu cầu thật, 24.522 token đã biết, 1 timeout | Trùng mã băm bản thảo và địa chỉ 8/8 nhóm paper4. Model trả quyết định cho 32/32. Bộ kiểm tra cục bộ thiếu registry quan sát nên 32/32 bị chuyển thành chưa chắc chắn. Chưa dùng để kết luận chất lượng. Cần đối chiếu lại với registry gốc. |
| replay4a • `57fb098` | Offline, 32/32 được đánh giá | Nạp lại đúng registry, trùng bản thảo, nguồn và địa chỉ 8/8 nhóm. Phát lại phản hồi thật đầu tiên đã lưu ở từng nhóm, không gọi thêm API. 8 nhận định có bằng chứng như ban đầu, 24 chưa chắc chắn, 24 vấn đề. Giữ nguyên paper4. |
| audit4b • `57fb098` | Dừng trước khi gọi model, 0 yêu cầu suy luận | Hồ sơ thử mới có hai phép đo nhưng thiếu quyền của bản thảo đã tạo. Cơ chế bảo vệ chặn gửi. Kiểm tra quyền đã cấp gắn với checkpoint gốc. |
| audit4c • `57fb098` | Dừng trước khi gửi nội dung | Script QA so sánh JSON thô với dự án đã chuẩn hóa trường định dạng. Chuyển sang đối chiếu hai dự án sau cùng một bước chuẩn hóa. |
| audit4d • `57fb098` | 9 yêu cầu, 14.315 token đã biết, 1 timeout | Xác minh lại đúng quyền, nguồn, bản thảo và địa chỉ 8/8 nhóm. API trực tiếp đánh giá 31/32, 8 có bằng chứng, 25 vấn đề. Còn C3 nhóm 1 thiếu mã trích dẫn. Dùng lại ngân sách cũ và chỉ hỏi lại phần thiếu. |
| audit4e • tiếp tục audit4d | 11/16 yêu cầu lũy kế, 15.288 token đã biết, 2 timeout | Chỉ gửi C3. Thêm hai lần gọi gồm một timeout và một lần thành công. Bảy nhóm có kết quả vẫn giữ nguyên từng byte. Đã đánh giá 32/32, có 8 nhận định được hỗ trợ như cũ, 24 chưa chắc chắn. Chưa đủ để công bố. |

## Rà soát riêng Labs ngày 24/12/2026

| Lượt và phiên bản | Kết quả | Đã làm, còn thiếu và bước tiếp theo |
|---|---|---|
| review-01 • `8d5f7cc` | 257 đạt, 2 bỏ qua, 42 kiểm thử con đạt trong 88,78 giây | Chạy 13 tệp kiểm thử offline cho UI, lịch sử, khôi phục, xác nhận gửi, phân tích và duyệt bản thảo. Hai ca cần biên nhận cục bộ ngoài bộ phân phối. Chưa kiểm tra các nút xuyên suốt khi đổi workspace và hết quota. Tiếp theo mô phỏng trên Qt với dữ liệu tổng hợp. |
| review-02 • `8d5f7cc` | Qt offline, có kết quả nhưng thoát lỗi khi dọn thư mục tạm do Qt giữ phông chữ trên Windows | Mô phỏng thấy Polish ghi 2 tệp cấu hình ở run chỉ đọc, Resume ở cổng cuối bị chặn khi quota bằng 0 và 3 tình huống xác nhận gửi có vấn đề. Với 250 header, Refresh đầu 5.414 ms, trung vị 10 lượt sau 925 ms, lớn nhất 1.220 ms. Chưa kết luận Restore do kịch bản chọn sai nút xác nhận. Sửa kịch bản và chạy riêng bước này. |
| review-03 • `8d5f7cc` | Qt offline, hoàn tất. Restore tạo 1 nhánh, 0 nhánh trong Saved runs sau Refresh | Nhánh thiếu tệp đầu vào tại workspace đích, gọi Resume trực tiếp dừng vì thiếu tệp. Với quyền mặc định chưa cho dùng tiếp phân tích sinh ra, Start writing vẫn khởi tạo worker giả. Chưa sửa ứng dụng. Tiếp theo đối chiếu mã và lập thứ tự sửa, thêm ca kiểm tra từ nút tới kết quả. |
| review-04 • `8406d55` (mã Labs như `8d5f7cc`) | Qt offscreen từ mã nguồn, 250 header, 50 lần More → Saved runs. Trung vị 1.302,5 ms, p95 1.631 ms, lớn nhất 5.062 ms | Vượt ngưỡng đề xuất 500 ms trên máy đo. Cần đo lại trên gói Windows. Chạy lại bước chọn bằng chứng cục bộ cho survey4 khớp 93 nhận định. Hai phép đối chiếu với paper4 và audit4e dừng do kịch bản chọn sai loại bài. Đọc loại từ manifest rồi đối chiếu lại. |
| review-05 • `8406d55` | Khớp mã băm bản thảo và danh sách giao đánh giá ở 3 bộ hồ sơ, không gọi API | Survey4 có đoạn nguồn ứng viên cho 93/93, gồm 62 được hỗ trợ, 28 chưa chắc chắn, 3 bị đánh giá mâu thuẫn. Cùng bản thảo paper4 ở lần gốc và audit4e đều chỉ có 8/32 nhận định được cấp đoạn đối chiếu. 24 còn lại thiếu liên kết cục bộ, 2/8 nhóm trống hoàn toàn. Cần kiểm tra liên kết trước khi gọi model và tách phép tính khỏi quan sát. |
| review-06 • `88cbc0a` và tài liệu review | Hoàn thành báo cáo, phân loại 7 nhóm phát hiện và kế hoạch 4 mốc | Đối chiếu review cũ, đường dẫn mã và kết quả kiểm thử. Chưa sửa ứng dụng, chưa dựng gói hoặc gọi model mới. Bắt đầu bằng ca hồi quy L1 và L2 rồi sửa quyền ghi và xác nhận gửi. |
| review-07 • `e5f913d` | Qt offline, 9 mục đích trong More kể cả menu con ở bản thường, 24 bộ chọn vai trò, 2 phiên bản bài, 0 worker nghiên cứu | Tái hiện Copy lấy cả nội dung nguồn bị ẩn ở Evidence Ledger bằng clipboard giả. Với kết quả Polish mô phỏng có tệp hợp lệ, BibTeX bật trước khi mở lại và tắt sau khi chọn lại bản sửa dù tệp vẫn còn. Chưa kiểm tra trình xuất thực của mọi định dạng. Cần giới hạn Copy theo phần xem trước và khôi phục liên kết tệp xuất theo đúng phiên bản. |
| review-08 • `ac16721` và bảng quyết định | Kiểm tra đủ 162 dòng đánh số, 14 nhóm và 76 liên kết tệp, 93 giữ, 62 phát triển, 7 bỏ hoặc gộp | Đã ghi chức năng, điều kiện và đề xuất cho từng mục, gồm 43 loại tài liệu kết quả và 24 vai trò có thể cấu hình. Chưa thay đổi mã, chưa chạy thủ công toàn bộ tổ hợp trên Windows. Mốc sửa đầu tiên gồm Polish, xác nhận gửi và Copy. |

## Triển khai sau review ngày 24/12/2026

| Mốc và phiên bản | Kết quả | Đã làm, còn thiếu và bước tiếp theo |
|---|---|---|
| docs-01 • `f534a10` | Dọn 20 tài liệu cũ | 18 tệp có thể khôi phục từ Git. Hai tệp cục bộ có bản sao ngoài Git. Giữ kế hoạch nghiệm thu và tài liệu đang được tham chiếu. Bắt đầu với Copy, Polish và xác nhận gửi. |
| copy-01 • `9a9b850` + sửa Copy | 10 kiểm thử đạt, 3 kiểm thử con đạt | Đã kiểm tra Copy và bộ nhớ đệm trùng phần xem trước, kể cả khi mở lại. JSON lỗi không hiện nguồn thô. Chưa sửa Polish và xác nhận gửi. Tiếp theo chặn ghi vào run chỉ đọc. |
| polish-01 • `117d70d` + sửa quyền ghi | 126 đạt, 39 kiểm thử con đạt | Qt chặn run chỉ đọc, đặt lại trạng thái khi đổi run và workspace. Worker kiểm tra lại phiên bản, nơi nhận, quyền dự án và giữ nguyên cấu hình run. Đã thử thu hồi quyền, đổi bản và đổi workspace, chưa gọi API. Tiếp theo kiểm tra xác nhận gửi ở Start. |
| preview-01 • `7d0cc6e` + sửa Start | 135 đạt, 39 kiểm thử con đạt | Cả hai workflow xác nhận trước Start. Đã chặn khi dựng bản xem trước lỗi, người dùng hủy, thiếu quyền dùng phân tích hoặc đổi tệp trước khi tạo bản chụp. Xác nhận tìm web khớp worker. Chưa kiểm thử bằng model mới. Tiếp theo sửa Saved runs và phần duyệt cục bộ. |
| restore-01 • `794bc55` + sửa lịch sử | 31 đạt, 3 kiểm thử con đạt | Nhánh mới được chọn ngay cả khi lọc theo run nguồn. Mở lại cả Saved runs và Data & retention đều thấy nhánh. Khi tiếp tục chủ đề, lần lưu đầu dùng ID nhánh riêng. Với dự án kết quả còn phải đối chiếu tệp và quyền ở workspace đích. Tiếp theo tách trường hợp chỉ duyệt tại máy. |
| gate-01 • `f5501bb` + duyệt tại máy | 39 kiểm thử đạt | Đã thử nút Review draft khi hết quota và worker thật không nạp cấu hình có khóa, không chạy thêm node hay gọi model. Từ chối checkpoint đã đổi, bản thảo sửa ngoài app và duyệt lần hai. Review later giữ quyền quyết định cho lần sau. Tiếp theo kiểm tra thêm lúc đang hiển thị cổng và rà luồng đánh giá bằng chứng. |
| evidence-01 • `1839593` + quy tắc 19 | 302 đạt, 5 bỏ qua do thiếu bộ hồ sơ cục bộ | Lượt kiểm thử tiếp tục trong nền sau gián đoạn, đã lấy kết quả cuối một lần. Nhóm trống không gọi model, nhóm hỗn hợp chỉ gửi câu có nguồn, vẫn giữ mọi câu trong mẫu số. Tiếp theo kiểm tra bằng hồ sơ đã lưu, hiển thị số liệu ở cổng cuối. |
| evidence-02 • `1839593` + quy tắc 19 | Phát lại ngoại tuyến hai bản đã lưu, 0 yêu cầu API | Khớp mã băm và danh sách câu. Với paper4, chuyển 8/32 câu vào 6 nhóm mô phỏng, giữ 24 câu cần nguồn, bỏ 2/8 nhóm trống. Survey4 chuyển đủ 93 câu trong 24 nhóm. Chỉ kiểm tra định tuyến, không dùng kết quả giả để chấm bài. Tiếp theo hiển thị ở cổng duyệt. |
| evidence-03a • `f07de77` + Claim evidence | Phát lại ngoại tuyến 2 hồ sơ, 0 yêu cầu API | Đọc đủ 32 và 93 câu. Xác minh được vị trí trích dẫn ở 8 và 88 câu tương ứng. Kết quả mô phỏng chọn nhóm vẫn khớp lượt trước. Chưa kết luận trích dẫn chứng minh được câu. Tiếp theo kiểm thử nút trong Qt. |
| evidence-03b • `f07de77` + Claim evidence | 224 đạt, 42 kiểm thử con đạt, 2 bỏ qua do thiếu hồ sơ tùy chọn | Nút mở từ Saved runs, lọc từng câu và hiển thị đoạn trích đã kiểm chứng theo dòng. Cổng cuối phân biệt thiếu nguồn, chưa đánh giá và chưa chắc chắn. Từ chối dùng đánh giá sai phiên bản. Tiếp theo kiểm tra thay đổi tệp trong lúc duyệt. |
| gate-02a • `2ff375b` + tính lại mức sẵn sàng | 114 đạt, 1 lỗi | Kịch bản xóa tệp lúc đang duyệt bị chặn. Kiểm thử mong trạng thái lỗi thực thi nhưng nhận `save_failed`. Tiếp theo đối chiếu hợp đồng lưu, kiểm tra quyết định duyệt và checkpoint. |
| gate-02b • `2ff375b` + kiểm tra lại trước và sau duyệt | 136 đạt | Tính lại mức sẵn sàng từ bản thảo. Khi mất tệp, thực thi trả `error`, lưu trả `save_failed`, không ghi quyết định và giữ checkpoint đang chờ. Đã kiểm thử cả hợp đồng lưu. Tiếp theo chạy bộ đầy đủ. |
| evidence-04 • `5a4bb8c` + API miễn phí, run riêng | 6/6 phản hồi HTTP 200, 9.606 token | Chạy lại riêng bước đánh giá paper4 bằng `nvidia/nemotron-3.5-super-vl:free`, giới hạn giá 0. Bỏ 2/8 nhóm trống. Đánh giá 8/32 câu, 7 có bằng chứng ủng hộ, 1 chưa chắc chắn, 0 mâu thuẫn. Màn hình đọc đủ 32 câu, 24 thiếu nguồn. Còn 25 vấn đề, trạng thái `incomplete`. Không thay bản gốc, chưa chạy lại toàn workflow. Tiếp theo phân loại câu cần nguồn và kiểm tra toàn bộ. |
| export-01 • `5a0ff51` + tách xuất hội nghị | 44 đạt | Đã tách xuất nguồn và ZIP công khai. Chỉ cho xuất nguồn hội nghị từ Original draft. Chặn bản sửa, đổi bản gốc lúc chọn đích, run chỉ đọc và thiếu biên dịch. Không biên dịch hay công bố thật. Tiếp theo rà giao diện Labs và các định dạng sau Polish. |
| export-02a • `90d8475` + biên nhận định dạng | 10 đạt | Đã mở lại 3 định dạng theo đúng bản, tạo ZIP nguồn ICLR, đổi phiên bản và chặn BibTeX bị đổi khi chọn đích. Chưa kiểm toàn bộ tương tác. Tiếp theo rà tệp thiếu, tệp cũ và chạy kiểm thử tích hợp. |
| export-02b • `90d8475` + biên nhận định dạng | 207 đạt, 39 kiểm thử con đạt | Đã kiểm tra Labs, xuất hội nghị, tác vụ cũ và quyền workspace. Biên nhận mới lưu mã băm, bỏ riêng LaTeX nếu mất manifest. Thiếu biên nhận thì không tự kích hoạt nút. Chưa tạo định dạng độc lập với Polish. Tiếp theo đối chiếu hồi quy toàn repo. |
| docs-02 • `70ed561` + kế hoạch chung | 246 đường dẫn tệp nội bộ hợp lệ, 0 thiếu | Đối chiếu 5 tài liệu chính và các tệp được quản lý trong Git, tính cả kế hoạch sắp ghi nhận. Chưa kiểm tra nội dung từng liên kết neo. Tiếp theo ghi trạng thái cuối của hai đợt kiểm thử. |
| full-24E • `5a4bb8c` | Toàn bộ ngoại tuyến, 2.665 đạt, 85 kiểm thử con đạt, 19 bỏ qua, 0 lỗi trong 658,89 giây | 17 ca thiếu hồ sơ cục bộ, 2 ca máy không cho tạo liên kết tượng trưng. Lượt này bắt đầu trước hai thay đổi xuất tệp. Bản `70ed561` đã kiểm tra riêng 207 ca liên quan, không cộng vào kết quả toàn bộ. Tiếp theo kiểm thử đầy đủ và dựng lại hai gói Windows trên cùng bản ứng viên, kiểm tra hai workflow từ đầu đến cuối. |
| binding-20a • `d34008b` + quy tắc 20 | 100 đạt, 2 bỏ qua do thiếu hồ sơ tùy chọn | Máy dựng lại bảng bằng registry và phê duyệt. Chỉ tách khỏi câu văn nếu khớp đúng một khối, giữ vị trí câu lặp. Đã kiểm tra đổi số, tự tạo bảng khác, lặp bảng và thiếu phê duyệt. Tiếp theo phát lại hai hồ sơ, rà phép tính và đơn vị. |
| binding-20b • `d34008b` + quy tắc 20 | Phát lại ngoại tuyến dừng do dự đoán sai số nhóm trống | Paper4 có 30 câu văn và đúng 2 mục trong bảng đã duyệt. Thực tế bỏ 2 nhóm trống, kịch bản dự đoán 1. Chưa tới survey4. Tiếp theo đối chiếu theo vị trí từng câu trong nhóm thay vì dự đoán. |
| binding-20c • `d34008b` + quy tắc 20 | Phát lại ngoại tuyến 2 hồ sơ đạt, 0 yêu cầu API | Paper4 giữ đủ 30 câu văn, đối chiếu độc lập 8 câu có nguồn, 22 câu chưa có nguồn, chỉ tách 2 mục thuộc bảng. Bỏ đúng 2/8 nhóm. Survey4 giữ đủ 93 câu và 24 nhóm. Bản cũ vẫn xem đủ 32 và 93 mục. Chưa đánh giá lại nội dung. Tiếp theo xử lý đơn vị và phép trừ có dẫn nguồn. |
| binding-20d • `5296dff` + kiểm tra từng đơn vị | 107 đạt, 3 bỏ qua do thiếu hồ sơ cục bộ | Không dùng chung một số cho hai quan sát, bắt sai thứ tự và sai đơn vị. Cấp mã tham chiếu phạm vi thử nghiệm cho bước viết và phân biệt với số đo. Chưa xác minh phép tính hiệu. Tiếp theo đối chiếu hai toán hạng và hai nguồn bằng số thập phân chính xác. |
| binding-21a • `9dabb7f` + quy tắc 21 | 187 đạt, 5 bỏ qua do thiếu hồ sơ cục bộ | Tạo phép trừ cho hai thời lượng thô cùng phạm vi, giữ đơn vị và chữ số gốc. Bắt sai toán hạng, sai kết quả, khác điều kiện và thiếu trích dẫn. Kết quả tính chỉ là phép tính. Tiếp theo thử lại model miễn phí với dữ liệu tổng hợp. |
| evid-ui-01 • `2f67c3b` + vị trí câu và phạm vi nguồn | Phát lại 2 hồ sơ ngoại tuyến, 0 yêu cầu API | Cả 125 mục đã lưu vẫn đọc được, 96 có trích dẫn được xác minh. Không mục nào bị nhận nhầm là hết hiệu lực. Số câu có thể chuyển cho model giữ nguyên. Tiếp theo kiểm tra vị trí Unicode và nguồn thay đổi trong Qt. |
| evid-ui-02 • `2f67c3b` + xem vị trí trong Qt | 60 đạt, 1 bỏ qua do máy không cho tạo liên kết tượng trưng | Đạt 30 trường hợp gán nhãn tổng hợp từ 10 tình huống và 3 ngữ cảnh Unicode. Chọn đúng lần lặp, tách trạng thái không xác minh được, ẩn tổng số khi nguồn đổi, từ chối bản thảo khác. Chưa đo thời gian tra cứu với người thật. Tiếp theo kiểm tra trên lượt API mới. |
| paper5a • `2f67c3b` + API miễn phí | Dừng ở dàn ý, 8 yêu cầu, 30.385 token, chưa có bản thảo | Cả 8 phản hồi HTTP 200. Đã xác nhận phạm vi thử nghiệm tại 3 cổng. Model trả JSON thiếu cấu trúc hoặc dùng tổng hợp bài báo khi không có nguồn công bố. Không bỏ qua kiểm tra. Đã lưu checkpoint, tiếp theo sửa hướng dẫn dàn ý cho trường hợp chỉ có quan sát và tiếp tục từ trạng thái đã lưu. |
| outline-01 • `cb475fd` + dàn ý chỉ dùng quan sát | 101 đạt | Tách hướng dẫn khi không có bài báo. Mỗi đóng góp cần giới hạn cụ thể, có đóng góp thực nghiệm gắn quan sát đã duyệt, từ chối trích dẫn không có trong hồ sơ. Chưa kiểm tra lại bằng model. Tiếp theo Resume paper5. |
| collect-24F • `275634a` | Thu thập đủ 2.745 kiểm thử | Lượt toàn bộ đang chạy có dấu hiệu lỗi ở khoảng 15%. Chưa kết luận nguyên nhân theo thứ tự chạy. Tiếp theo lấy báo cáo cuối và cô lập lỗi. |
| paper5b • `275634a` + Resume API miễn phí | Hết 180 giây ở bước viết, lũy kế 11 yêu cầu, 38.212 token đã ghi nhận | Khôi phục đúng 8 yêu cầu trước. Một phản hồi hết ngân sách tạo câu trả lời, hai yêu cầu hết thời gian và chưa có số token thực tế. Chưa có bản thảo. Tiếp theo điều chỉnh cách yêu cầu JSON ngắn, giữ nguyên giới hạn thời gian và hạn mức. |
| outline-02 • `275634a` + ưu tiên đầu ra JSON | 112 đạt, 18 kiểm thử con đạt | Dàn ý chỉ dùng quan sát yêu cầu tắt suy luận tùy chọn khi nhà cung cấp cho phép. Không đổi hạn mức, thời gian chờ hay dữ liệu được gửi. Tiếp theo kiểm tra lại lũy kế khi tiếp tục paper5. |
| paper5c • `767ee5a` + Resume API miễn phí | Dàn ý xong, dừng ở phần viết, lũy kế 16 yêu cầu và 72.678 token đã ghi nhận | Dàn ý hợp lệ sau một lần gọi, khoảng 15 giây. Bộ kiểm tra chặn các câu gắn sai quan sát. Chưa có bản thảo. Tiếp theo kiểm tra phân đoạn và hướng dẫn sửa lỗi rồi tiếp tục từ dữ liệu đã lưu. |
| pkg24c-dir • `275634a` | Dựng onedir trên worktree sạch, selftest và smoke-test đạt | Đã kiểm tra khởi động và thoát. Chưa gồm sửa yêu cầu JSON ở `767ee5a`. Tiếp theo dựng onefile cùng mã để đối chiếu và xử lý lỗi bộ kiểm thử. |
| slots-01 • `767ee5a` + điền số đo bằng mã | 150 đạt | Chỉ cho phép chèn hai thời lượng có trong dữ liệu đã cấp quyền, chèn phép tính ở phần kết quả, xác minh lại sau khi điền. Từ chối mã không có trong danh sách. Tiếp theo chạy lại writer từ checkpoint. |
| bench-24F • `687d4cf` | 29 kiểm thử giao diện bảng so sánh đạt khi chạy riêng | Đã kiểm tra cả 4 chiều rộng. Chưa kết luận nguyên nhân lỗi trong lượt toàn bộ `275634a`, chờ đối chiếu traceback. |
| paper5d • `687d4cf` + Resume API miễn phí | Lưu được mở đầu, dừng tại tổng quan, lũy kế 21 yêu cầu, 112.572 token đã ghi nhận | Dùng lại dàn ý. Đề bài không có nguồn công bố nhưng bước tổng quan vẫn yêu cầu viết dài. Model tạo sai ký hiệu và lặp số đo. Không dùng phần bị từ chối. Tiếp theo đối chiếu hợp đồng mục tổng quan và nguồn được phép. |
| pkg24c-file • `275634a` | Dựng onefile, selftest và smoke-test đạt | Đối chiếu log sau khi tiếp tục. Cả hai kiểu gói đã qua khởi động và thoát trên cùng mã. Chưa chứa hai thay đổi writer tiếp theo, chưa phát hành. |
| full-24F • `275634a` | 2.725 đạt, 85 kiểm thử con đạt, 19 bỏ qua, 1 lỗi | Xác định kiểm thử chiều cao dòng bảng so sánh tại 768 px lỗi khi chạy toàn bộ, đã đạt riêng. Tiếp theo đồng bộ kiểm thử với thời điểm Qt hoàn tất bố cục và chạy lại. |
| scope-01 • `15a810e` + phạm vi tổng quan | 103 đạt | Khi bài chỉ dựa vào kết quả đã duyệt và danh mục công bố rỗng, ghi rõ giới hạn thay vì yêu cầu model viết tổng quan dài. Giữ cách xử lý bài có tài liệu, survey và phần đã lưu. Tiếp theo tiếp tục paper5. |
| bench-24G • `f266034` + chờ tín hiệu Qt | 29 đạt | Thay thời gian đợi cố định bằng tín hiệu hết bộ hẹn giờ dàn trang, giữ nguyên các điều kiện chiều cao và thanh cuộn. Tiếp theo kiểm tra lại toàn bộ sau sửa writer. |
| resume-21a • `b8df94a` + đối chiếu dàn ý | 57 đạt, 1 lỗi | Phát hiện Resume có thể tạo lại dàn ý vì hợp đồng do chính dàn ý sinh ra làm thay đổi mã nhận dạng. Kịch bản thử ban đầu chia mở đầu thành 2 phần thay vì 1. Tiếp theo khớp cấu hình paper5 và xác nhận phần đã lưu không chạy lại. |
| resume-21b • `b8df94a` + kiểm tra theo cấu hình paper5 | 1 ca tích hợp đạt | Dừng ở phương pháp, tiếp tục dùng lại dàn ý, mở đầu và mục giới hạn nguồn. Khi đổi hợp đồng hình minh họa, không dùng nhầm phần cũ. Tiếp theo thử toàn nhóm và kiểm tra lượt API đang chạy. |
| resume-21c • `b8df94a` + khôi phục qua worker | 123 đạt, 1 lỗi | Khôi phục đối tượng mới từ checkpoint vẫn gọi dàn ý trong ca thử, khác với thử trên cùng đối tượng. Tiếp theo so sánh các trường đầu vào trước và sau khôi phục, không bỏ kiểm tra mã băm. |
| resume-21d • `b8df94a` + khôi phục thực từ checkpoint | 1 ca tích hợp đạt | Ca trước chỉ đặt độ dài bài hiệu lực, khác độ dài yêu cầu được khôi phục. Khởi tạo đúng 3.000 từ qua constructor đã xác nhận đối tượng mới dùng lại phần đã viết và từ chối hợp đồng khác. Tiếp theo chạy bộ tích hợp. |
| resume-21e • `b8df94a` + tái sử dụng dàn ý | 124 đạt | Bao gồm dừng giữa lúc viết, khôi phục từ checkpoint mới, từ chối hợp đồng khác và duyệt cuối. Chưa thử bằng model từ checkpoint mới. Tiếp theo kiểm tra kết quả paper5 và hồi quy toàn bộ. |
| paper5e • `f266034` + Resume API miễn phí | Chạy xong, đã lưu, `needs_review`. Lũy kế 67/80 yêu cầu, 374.181 token đã ghi nhận | Lượt cuối dùng 46 yêu cầu. Cổng QA xác nhận lưu bản thử nghiệm, không duyệt khoa học. Đánh giá trước và sau sửa lần lượt 17/24 và 32/38 câu. Bản cuối có 26 câu được ủng hộ, 6 chưa chắc chắn, 6 thiếu nguồn và 0 mâu thuẫn. Còn 12 vấn đề. Dừng sửa tự động vì chỉ còn 13 yêu cầu so với dự trù 17. Từng tạo lại dàn ý và mở đầu ngoài ý muốn, đã có bản sửa sau khi bắt đầu lượt này. Tiếp theo đối chiếu bằng chứng, phép tính và trạng thái đã lưu. |
| revslots-01 • `31a4d89` + bảo vệ số đo lúc sửa | 32 đạt | Áp dụng cùng cơ chế điền số đo khi viết và sửa. Kiểm tra trước khi chấp nhận, giữ bảng gốc, gộp mã trùng hoàn toàn và từ chối mã ngoài danh sách. Tiếp theo hồi quy toàn repo và rà tệp đã lưu. |
| replay-5a • `c1db912` trên paper5 | Dừng khi đối chiếu phân công câu | Mã băm bản thảo khớp run và đánh giá cuối. Danh sách phân công đã lưu khác danh sách tái tạo. Chưa kiểm tra được giao diện. Tiếp theo xác định phiên bản của danh sách và đối chiếu từng câu. |
| replay-5b • `c1db912` trên paper5 | Khớp 38/38 câu, 1 bảng và 30 mục định lượng | Lượt trước dùng danh sách thô gồm cả 2 mục trong bảng chuẩn. Khi tái tạo bảng từ dữ liệu đã duyệt, phân công đúng 38 câu. Bộ lọc Qt và vùng tô sáng khớp toàn bộ, 32 câu có đoạn trích. Còn 15 mục thiếu liên kết và 5 phép suy diễn chưa xác minh. Tiếp theo phân loại nguyên nhân. |
| pkg24d-onedir • `c1db912` | Dựng gói thư mục đạt, 2/2 kiểm tra đạt | Đã kiểm tra mô-đun, tài nguyên và vòng lặp Qt trên hồ sơ trống. Chưa chạy workflow từ gói. Tiếp theo dựng gói một tệp. |
| validate-labs-24g • mã `c1db912` | Dữ liệu chuẩn hợp lệ, 10 ca và 8 nguồn | Đã kiểm tra cấu trúc và mã băm ngoại tuyến. Chưa chấm đầu ra model. Tiếp theo kiểm tra bộ Research. |
| validate-research-24g • mã `c1db912` | Dữ liệu chuẩn hợp lệ, 12 ca thuộc 6 nhóm và 10 nguồn | Không gọi API. Chưa chấm nội dung. Tiếp theo đối chiếu kết quả bộ kiểm thử đầy đủ. |
| numeric-5a • `c1db912` trên paper5 | Phân loại sơ bộ 20 cảnh báo | Cả 5 mục suy diễn đều có số đo khớp kèm số khác. Còn 15 đoạn thiếu liên kết. Chưa kết luận về các số đi kèm, cần tách nhãn và đơn vị đầy đủ trước khi phân loại. |
| numeric-5b • `c1db912` trên paper5 | Rà ngữ cảnh 5/5 cảnh báo suy diễn | Số dư ở 4 mục nằm trong tên phép đo, 1 mục chứa tên thí nghiệm và hai lần chạy. 15 mục thiếu liên kết còn lẫn cấu hình, tên và chênh lệch. Không hạ cảnh báo khi chưa đối chiếu chính xác định danh với nguồn đã duyệt. Tiếp theo kiểm tra quan hệ định danh. |
| id5a • `4e1b371` + ca hồi quy mới | 31 đạt, 2 lỗi tái hiện | Mã đúng bị đếm thành số thừa. Ngược lại khi giá trị bằng hậu tố mã, câu thiếu số đo được chấp nhận. Tiếp theo tách mã đúng khỏi giá trị và từ chối dùng hậu tố thay số đo. |
| id5b • `4e1b371` + phân biệt mã số | 71 đạt | Bao gồm số đo, nhập kết quả và hồi quy cố định. Hai ca tái hiện đã đạt. Tiếp theo đơn giản hóa cách nhận diện và thử số âm, mã hoàn toàn bằng số. |
| pkg24d-onefile • `c1db912` | Dựng gói một tệp đạt, 2/2 kiểm tra đạt | Đã kiểm tra mô-đun, tài nguyên, khởi động và thoát trên hồ sơ trống. Chưa gồm bản sửa nhận diện mã, chưa chạy workflow từ gói. Tiếp theo chốt mã nguồn sau hồi quy. |
| id5c • `4e1b371` + nhận diện mã theo nguồn | 72 đạt | Giữ vị trí cho kiểm tra đơn vị. Mã không liên quan không thể cung cấp giá trị. Số âm và số nguyên thuần vẫn được kiểm tra. Tiếp theo đối chiếu lại bản Paper5 ở chế độ chỉ đọc. |
| replay-5c • `4e1b371` + sửa mã trên paper5 | Tái kiểm tra 14/30 mục khớp, còn 16 | Giảm 4 cảnh báo giả do mã đúng trùng nguồn. Giữ nguyên 15 cảnh báo thiếu liên kết và 1 cảnh báo suy diễn có thêm mã lần chạy. Review vẫn chọn đúng 38 câu. Không thay đổi hồ sơ gốc 10/30, không gọi lại model. Cần kiểm thử bản ứng viên sau sửa. |
| rev24e1 • `554deb4` + thử sửa Results bằng API | Bị chặn trước khi gửi, 0 yêu cầu | Chưa đăng ký quyền chia sẻ ngữ cảnh sinh từ bộ dữ liệu giả lập. Đã xác nhận chặn gửi. Tiếp theo tạo biên nhận cho chính bản thử nghiệm bằng cơ chế của workflow. |
| rev24e2 • `554deb4` | Dừng trước khi gửi, 0 yêu cầu | Danh sách kiểm soát cục bộ của kịch bản thử chưa có trường phân tích tự sinh. Tiếp theo kiểm tra trường này theo đầu ra bước phân tích và cấp quyền đúng nguồn. |
| rev24e3 • `554deb4` + API miễn phí | 1 yêu cầu thành công, 5.306 token. Chưa đạt yêu cầu 0 cảnh báo | Đã sửa 1 phần, giữ đúng 1 bảng và 1 phép trừ. Xác minh 4/5 mục, còn 1 cảnh báo dù không có lỗi chặn. Chưa kiểm tra dùng lại checkpoint. Tiếp theo phân loại cảnh báo và mở lại kết quả. |
| replay-rev24e3a • `554deb4` | Dừng do thiếu import trong kịch bản cục bộ | Chưa đọc checkpoint, không gọi mạng. Tiếp theo bổ sung import và chạy lại trên thư mục riêng. |
| replay-rev24e3b • `554deb4` | Mở lại đúng bản đã sửa, 0 yêu cầu thêm | Bản sao checkpoint trả cùng nội dung cả hai lần đọc. Cảnh báo còn lại thuộc cấu hình phần mềm, kích thước lô và seed trong văn xuôi. Lũy kế lượt sửa vẫn 1 yêu cầu và 5.306 token. Tiếp theo thử phản hồi yêu cầu để cấu hình trong bảng. |
| rev24e4 • `554deb4` + API miễn phí | 1 yêu cầu, 5.268 token, 4/4 mục khớp | Thử độc lập trên cùng dữ liệu giả lập với góp ý cụ thể. Đã sửa đúng 1 phần, giữ 1 bảng và 1 phép trừ. Dùng lại checkpoint thêm 0 yêu cầu. Hai thử nghiệm sửa riêng dùng tổng 2 yêu cầu, 10.574 token, không tính vào paper5. Chưa xác nhận toàn bài và chưa tự động tạo góp ý này. Tiếp theo kiểm tra hồi quy và hai gói. |
| pkg24e-onedir • `554deb4` | Gói thư mục đạt, 2/2 kiểm tra đạt | Đã kiểm tra mô-đun, tài nguyên và vòng lặp Qt với hồ sơ trống. Chưa xác nhận toàn bộ workflow trong gói. Tiếp theo kiểm tra gói một tệp. |
| full24G • `c1db912` | 2.730 đạt, 19 bỏ qua, 85 kiểm tra con đạt, 0 lỗi | Đã hết lỗi bố cục bảng Qt trong lượt này. Bỏ qua 17 ca thiếu dữ liệu cục bộ và 2 ca thiếu quyền liên kết tượng trưng. Chưa bao gồm sửa mã định danh. Tiếp theo chờ bộ trên `554deb4`. |
| run250e • `554deb4`, mã nguồn, Core i5-1135G7, RAM 8 GiB | Đo xong 50 lần, lỗi dọn tệp phông còn mở | 250 header hợp lệ, không mở tệp báo cáo khi tải danh sách. Tìm đúng vị trí 1, 101, 250 bằng mã, 0/250 khi tìm cuối câu dài. Trung vị 902,7 ms, p95 1.220,5 ms khi còn tải kiểm thử và đóng gói. Kiểm tra đường dẫn chiếm 892/1.113 ms ở lượt lấy mẫu riêng. Cần tách tiến trình Qt khỏi bước dọn tệp và đo lại. |
| pkg24e-onefile • `554deb4` | Gói một tệp đạt, 2/2 kiểm tra đạt | Đã kiểm tra mô-đun, tài nguyên và vòng lặp Qt. Hai gói cùng mã ứng dụng. Chưa chạy workflow từ EXE hoặc thử nâng cấp. Tiếp theo đối chiếu manifest và kết quả hồi quy toàn bộ. |
| manifest24e • `554deb4` | Xác minh hai gói Windows đạt | Mã nguồn sạch và cùng phiên bản. Đọc lại nội dung, danh sách và mã băm khớp 1.164 tệp gói thư mục cùng 1 tệp EXE độc lập. Chưa ký hay phát hành. Tiếp theo thử nâng cấp và quay lui ở môi trường riêng. |
| run250f • `bbd85fd` + `measure-runs` | Đo và dọn hồ sơ thành công, chưa đạt chỉ tiêu | Qt từ mã nguồn, 250 run, 50 lần làm mới, trung vị 574,2 ms và p95 761,7 ms khi có kiểm thử khác chạy đồng thời. Tìm bằng mã đúng 3/3, từ khóa cuối câu dài khớp 0/250. Thời gian tính đến khi trang đầu có thể chọn. Tiếp theo đo riêng khi máy hết tải kiểm thử, giữ nguyên kiểm tra đường dẫn. |
| measureQA • `bbd85fd` + lệnh đo Saved runs | 27 đạt, 3 kiểm tra con đạt | Xác nhận trình chạy ngoại tuyến, danh sách, bộ lọc, phân trang và đọc theo yêu cầu. Chưa đạt mục tiêu tốc độ và tìm cuối câu. Tiếp theo đo lại độc lập với kiểm tra lựa chọn thực trong danh sách. |
| validate-labs-24h • `1724790` | 10 ca và 8 nguồn hợp lệ | Lệnh kiểm tra Labs vẫn hoạt động sau khi thêm chế độ đo. Chưa chấm đầu ra. Tiếp theo xác nhận bộ Research. |
| validate-research-24h • `1724790` | 12 ca thuộc 6 nhóm và 10 nguồn hợp lệ | 0 yêu cầu. Bộ Research vẫn hợp lệ sau thay đổi lệnh đo. Còn bước chấm đầu ra và kiểm tra thực tế từng nhóm. |
| full24H • `554deb4` | 2.733 đạt, 19 bỏ qua, 85 kiểm tra con đạt, 0 lỗi | Kiểm tra toàn bộ trong 685,18 giây trên cùng mã dùng dựng hai gói. 17 ca thiếu dữ liệu cục bộ và 2 ca thiếu quyền tạo liên kết tượng trưng. Tiếp theo đo độc lập Saved runs và cập nhật tổng kết. |
| run250g • `1724790`, Core i5-1135G7, RAM 8 GiB | Hoàn tất 50 lần làm mới, chưa đạt ngưỡng 500 ms | Chỉ đo Qt từ mã nguồn khi không có bộ kiểm thử hay dựng gói khác. Với 250 run, trung vị 509,4 ms và p95 678,7 ms. Chọn đúng bằng mã tại vị trí 1, 101, 250. Từ khóa cuối câu dài khớp 0/250. Tiếp theo sửa tìm kiếm và giảm thời gian đọc header, sau đó đo lại trên Windows. |
| search24a • `916f211` + ca hồi quy | Tái hiện 2 lỗi | Không tìm thấy 2 câu có từ khóa sau nhãn. Thứ tự trường phụ thuộc bên ghi nên có thể phải đọc qua nội dung bước trước khi gặp câu hỏi. Tiếp theo cố định vị trí câu hỏi và chỉ đọc số byte cần thiết. |
| search24b • `916f211` + tìm kiếm toàn câu | 2/2 đạt | Đọc đúng phần câu hỏi Unicode trước các bước, không chép đuôi câu vào header. Qt tìm được câu dài của run mới và bản ghi nhỏ cũ. Tiếp theo kiểm tra thay đổi nội dung, giới hạn đọc và các ca lưu kết quả. |
| search24c • `916f211` + đọc đúng phạm vi câu hỏi | 72 đạt, 3 kiểm tra con đạt | Đã kiểm tra từ khóa Unicode, thay đuôi câu mà giữ nguyên kích thước và thời gian tệp, giới hạn đọc, checkpoint, lưu, retry và nhánh khôi phục. Còn run cũ có header ngắn hoặc thiếu header và bản ghi lớn. Tiếp theo bổ sung đọc nền. |
| search24d • `6ead0bb` + xử lý run cũ | 26 đạt, 3 kiểm tra con đạt | Tìm được đuôi câu ở header cũ mà không sửa tệp, tải bản ghi lớn trên worker, bỏ kết quả sau đổi danh sách và từ chối lần chạy khác. Tiếp theo kiểm tra chuyển trang, lỗi và trạng thái khi mở lại. |
| search24e • `6ead0bb` + hủy tác vụ khi rời Runs | 120 đạt, 42 kiểm tra con đạt | Bao gồm chuyển tab khi đang đọc, hủy worker cũ, đổi lần ghi trước khi trả chi tiết và cập nhật theo bộ lọc hiện hành. Chưa đo tốc độ sau thay đổi. Tiếp theo đo lại với 250 run. |
| run250h • `d2bb0a9` | 250/250 khớp cuối câu, 3/3 chọn đúng theo mã | Qt từ mã nguồn, 250 run, 50 lần làm mới. Trung vị 519,2 ms và p95 667,3 ms, còn chậm. Tiếp theo giảm kiểm tra đường dẫn trùng lặp và đo lại cùng bộ. |
| catalog24a • `d2bb0a9` + kiểm tra một lần mỗi thư mục | 30 đạt, 3 kiểm tra con đạt | Đã chặn junction thật ở thư mục cha trên Windows, mô phỏng tệp chuyển hướng ở cả hai vị trí và xác nhận không mở chúng. Chưa đo lại tốc độ. Tiếp theo chạy lại 50 lần làm mới. |
| run250i • `d2bb0a9` + tối ưu đường dẫn | Đạt ngưỡng ở mã nguồn, 250/250 khớp cuối câu | Qt trên Core i5-1135G7, RAM 8 GiB, 250 run và 50 lần làm mới. Trung vị 138,9 ms, p95 153,2 ms so với 667,3 ms trước tối ưu. Đúng 3/3 mã. Tiếp theo kiểm tra hồi quy, đo thao tác mở và thử trên gói Windows. |
| act250a • `b9df629` + đo thao tác More → Saved runs | Qt ngoại tuyến từ mã nguồn, 250/250 khớp, trung vị 184,3 ms và p95 208,7 ms | 50 lần mở bằng hành động thật từ Setup, mỗi run chứa 95 bước dài 1.450 ký tự. Tính đến lúc chọn được trang đầu. Dùng hồ sơ thử trống, không tính thời gian khởi động. Tiếp theo kiểm tra đầu vào đóng gói, khóa hồ sơ và chạy tương tự trên EXE. |
| release-inputs-24i • `b9df629` + kiểm tra Saved runs | Đầu vào gói và phụ thuộc hợp lệ | Kiểm tra tĩnh đạt, chưa xác minh khởi động. Tiếp theo kiểm tra khóa hồ sơ và tài nguyên. |
| act250b • `b9df629` + kiểm tra Saved runs | 20 đạt | Bao gồm khóa hồ sơ, tài nguyên, lối chạy ứng dụng thông thường và bộ kiểm tra đóng gói. Chưa xác nhận hai gói Windows. Tiếp theo dựng từ cùng commit sạch. |
| keys24a • `00cb291` + ca bàn phím | 1 đạt, 3 kích thước đạt | Đã thử 1000×760, 1280×720 và 1440×900 bằng cửa sổ Labs ngoại tuyến. Tìm, xóa, Tab qua hai bộ lọc, chọn cuối danh sách và kiểm tra vùng hiển thị nút. Chưa xác nhận thao tác Open bằng phím hoặc phục hồi hồ sơ. Tiếp theo mở run bằng bàn phím và đối chiếu bản đã lưu. |
| keys24b • `00cb291` + mở bằng bàn phím | 1 đạt, 3 kích thước đạt | Tab từ danh sách tới Open, nhấn Space và đối chiếu đúng thư mục, câu hỏi và nội dung bản thảo ở cả ba kích thước. Chưa kiểm tra đổi máy và khôi phục qua các phiên bản. Tiếp theo kiểm tra nâng cấp trên hồ sơ tạm. |
| pkg24f-onedir • `00cb291` | Dựng gói thư mục đạt, 2/2 kiểm tra đạt | Khởi động tài nguyên, mở Labs và thoát được trên hồ sơ trống. Chưa đo tốc độ trong EXE. Tiếp theo thử tương thích với bản `554deb4` và dựng gói một tệp. |
| compat24fa • `554deb4` → `00cb291` → `554deb4` | 3 lần khởi động gói thư mục đạt, giữ nguyên 6/6 tệp run | Dùng hồ sơ giả lập riêng. Qua EXE kiểm tra mở và đóng cùng hồ sơ, giữ cấu hình workspace. Qua Qt từ mã nguồn tương ứng, mỗi bản mở đúng cả 2 run lớn, kiểm tra biên nhận và toàn văn. Bản mới tìm được đuôi câu cũ. Chưa thử bộ cài, dữ liệu thật hay phục hồi toàn bộ hồ sơ. Tiếp theo kiểm tra EXE một tệp và đo độc lập. |
| reopen24a • `00cb291` + bản sao hai run thực | Dừng ở đối chiếu số token của Paper5 | Tên run, trạng thái, mã băm tài liệu và số yêu cầu khớp qua ba màn hình. Giá trị token của Quality khác trường tổng ghi trong run. Không gọi API. Tiếp theo kiểm tra phân biệt số đã ghi nhận và tổng thực tế khi thiếu Usage. |
| reopen24b • `00cb291` + hai lần khởi động Qt độc lập | 4/4 lần mở khớp giữa Runs, Quality và Report | Lần trước kỳ vọng nhầm tổng token thực tế bằng số đã ghi nhận. Đối chiếu 67 biên nhận Paper5 có 64 đủ số liệu và 3 thiếu, ghi nhận 374.181 token. Survey4 có 71/71 đủ, 428.939 token. Cả hai hồ sơ khớp câu hỏi, mã băm, số yêu cầu, trạng thái hoàn thành và cần duyệt. Không gọi API. Tiếp theo đối chiếu gói Windows. |
| pkg24f-onefile • `00cb291` | Dựng gói một tệp đạt, 2/2 kiểm tra đạt | Đã kiểm tra mô-đun, tài nguyên, khởi động và thoát. Chưa ký. Tiếp theo đối chiếu mã băm toàn bộ tệp và đo Saved runs. |
| manifest24f • `00cb291` | Khớp 1.164 tệp gói thư mục và 1 EXE độc lập | Đối chiếu tệp, số byte và mã băm với hai manifest riêng. Cùng commit sạch. Chưa xác nhận tốc độ khi mở tab trong EXE. Tiếp theo đo 50 lần từng kiểu gói khi bộ kiểm thử hoàn tất. |
| full24i • `00cb291` | 2.743 đạt, 85 kiểm tra con đạt, 19 bỏ qua và 0 lỗi | Bộ đầy đủ của đúng commit dựng hai gói hoàn tất trong 849,55 giây. Bỏ qua 17 ca thiếu dữ liệu cục bộ và 2 ca cần quyền tạo liên kết tượng trưng. Ca bàn phím bổ sung sau đó được ghi riêng. Tiếp theo đo hai kiểu gói khi máy không còn tiến trình kiểm thử khác. |
| act250dir • `00cb291` Windows dạng thư mục | Đạt 250/250, trung vị 282,9 ms, p95 328,6 ms | 50 lần mở More → Saved runs từ Setup trên Qt ngoài màn hình, 250 run giả lập, máy Core i5-1135G7 và 8 GiB RAM. Không tính khởi động EXE hoặc mở nội dung báo cáo. Tiếp theo đo gói một tệp. |
| act250file • `00cb291` Windows một tệp | Đạt 250/250, trung vị 275,8 ms, p95 348,9 ms | 50 lần mở More → Saved runs từ Setup với cùng máy và cấu hình như gói thư mục. Cả hai gói đạt mục tiêu 500 ms. Chưa đo Open bản thảo lớn và chưa chạy hết workflow bằng EXE. Tiếp theo kiểm tra tính toàn vẹn gói sau khi thử. |
| manifest24f sau đo • `00cb291` | Hai gói còn nguyên vẹn | Sau khi mở tab 50 lần mỗi gói, đối chiếu lại đủ 1.164 tệp và EXE độc lập với manifest. Không có thay đổi trong checkout dựng gói. Bước sau kiểm tra xuất từ phiên bản đang chọn và hiệu năng Open bản thảo. |
| format24a • `0d871f6` + 2 ca hồi quy | 8 đạt, 2 lỗi tái hiện | LaTeX bỏ trích dẫn đầu bài và khoảng số, nhận nhầm danh mục đánh số. BibTeX và RIS bỏ trường năm độc lập, xuống dòng trong siêu dữ liệu có thể tách sai mục. Tiếp theo sửa tuần tự dữ liệu thư mục và bộ đọc trích dẫn. |
| format24b • `0d871f6` + sửa siêu dữ liệu | 23 đạt | Trích năm kể cả khi chỉ có trường year. Thu gọn xuống dòng, bảo vệ ký tự đặc biệt trong DOI và URL cho BibTeX. Chưa sửa phạm vi trích dẫn LaTeX. Tiếp theo đồng bộ với bộ kiểm tra nguồn. |
| format24c • `103e165` + LaTeX | 30 đạt | Phạm vi trích dẫn gồm đầu bài, khoảng số, vị trí trong nguồn và phụ lục. Loại danh mục đánh số và mã mẫu. Đã kiểm tra xuất dự án hội nghị, chưa thử với bản thảo từ API. Tiếp theo đối chiếu trên bản sao hai run. |
| format24d • `103e165` + LaTeX, Paper5 và Survey4 | Đã tạo được mã nguồn LaTeX của 2/2 bản thảo tại máy | Khớp bộ kiểm tra nguồn. Paper5 có 0 nguồn công bố, Survey4 có 2/2 nguồn được dẫn. Chưa biên dịch và chưa kiểm tra qua nút xuất. Tiếp theo nối với màn Review. |
| format24e • `80e12db` + tạo tệp cục bộ | 44 đạt | Đã thử 2 phiên bản và 3 định dạng, nguồn thay đổi, hình ảnh, dữ liệu thiếu và đích trong run. Có thể tạo ZIP LaTeX nháp kèm references.bib, không ghi vào run. Chưa nối UI. Tiếp theo kiểm tra trên hồ sơ API và đầu vào gói. |
| format24f • `80e12db` + xuất bản thảo, dữ liệu Paper5 và Survey4 | 6 ZIP và 2 tệp thư mục đạt | Cả ba mẫu Plain, CVPR và ICLR có tệp chính, đúng số nguồn và kiểm tra toàn vẹn ZIP. Hai định dạng trích dẫn tạo được cho Survey4. Chỉ xuất nháp ở thư mục tạm, chưa biên dịch, không gọi API. Tiếp theo kiểm tra danh mục đóng gói. |
| inputs24g • `80e12db` + module xuất cục bộ | Kiểm tra tĩnh đạt | Đã thêm module vào danh mục đầu vào gói Windows, chưa dựng EXE với mã mới. Tiếp theo nối các nút trong Review. |
| format24h • `7e9c9ea` + ca Qt | 1 đạt, 2 lỗi tái hiện | Bản có biên nhận Polish mở lại được. Bản chỉ đọc thiếu biên nhận chưa bật nút nên không tới bước chọn đích và kiểm tra thay đổi. Tiếp theo nối tạo tệp trực tiếp, giữ kiểm tra bản đã lưu. |
| format24i • `7e9c9ea` + ba nút Review | 3 ca Qt đạt | Xuất đúng 6 tệp trên hai phiên bản ở run chỉ đọc, không sửa run. Đổi lựa chọn hoặc nguồn khi hộp thoại đang mở bị chặn. Biên nhận hỏng không cho chép tệp đã đổi. Thiếu biên nhận thì tạo lại từ nguồn. Tiếp theo rà hình đính kèm, bản mẫu và chạy hồi quy. |
| format24k • `7e9c9ea` + xác nhận hình trong Review | 4 ca Qt đạt | Từ chối đính kèm không mở hộp lưu, đổi mẫu khi lưu bị chặn, đồng ý cho đúng một hình vào ZIP ICLR. Đã kiểm tra lại hai phiên bản và biên nhận. Tiếp theo thử hai run thật. |
| format24l • `7e9c9ea` + Review | 2 lần mở Qt độc lập đạt, chặn mạng | Mỗi lần xuất 6 ZIP (Plain, CVPR, ICLR trên hai bản gốc), BibTeX và RIS đúng 2 nguồn của Survey4. Paper5 không có nguồn công bố nên khóa hai nút thư mục. Mã băm 271 và 354 tệp run không đổi, cả hai vẫn cần duyệt. Lũy kế API giữ nguyên. Tiếp theo kiểm tra hình ngoài nội dung hiển thị. |
| format24j • `7e9c9ea` + ba nút trước thay đổi hộp xác nhận | 173 ca và 45 kiểm tra con đạt | Đã rà xuất hội nghị, lưu và mở run, giao diện Labs, tài nguyên đóng gói. Hộp xác nhận được kiểm tra riêng ở format24k. Tiếp theo rà phạm vi ảnh được đóng gói. |
| format24m • `a59071e` + hai ca phạm vi hình | 15 đạt, 2 lỗi tái hiện | Có thể đưa tệp của ví dụ mã hoặc phần bị bỏ qua vào ZIP và không báo hình giữa dòng bị mất. Dữ liệu giả lập. Tiếp theo dùng chung quy tắc đọc nội dung cho danh sách hình và LaTeX. |
| format24n • `a59071e` + bộ đọc nội dung chung | 50 ca đạt | Chỉ ảnh đứng riêng trong nội dung hiển thị được đưa vào ZIP. Ví dụ mã, ghi chú và phần tài liệu tham khảo bị bỏ qua, ảnh giữa dòng được báo lỗi. Tiếp theo rà ghi chú chung dòng với văn bản. |
| format24o • `a59071e` + phạm vi hình và ghi chú | 51 ca đạt | Giữ văn bản ở hai bên ghi chú, chặn ghi chú chưa đóng, bỏ nguồn ẩn và giữ phần phụ lục. Tiếp theo kiểm tra tệp đã xác minh khi tạo ZIP. |
| format24p • `4829f96` + đóng ZIP từ byte đã xác minh | 52 ca đạt | Mô phỏng thay thế tệp sau khi đọc vẫn nén đúng nội dung đã kiểm, biên nhận không khớp bị chặn. Cả hai đường lưu ZIP trong Review ghi nguyên tử. Tiếp theo cho chọn tạo lại khi còn biên nhận cũ. |
| format24q • `8a21ba9` + Regenerate locally | 4 ca Qt đạt | Có thể tạo bản sao mới từ nguồn ngay cả khi bản đã lưu hỏng, vẫn giữ tệp cũ. Tùy chọn chỉ hiện khi đúng bản có biên nhận. Ghi rõ NeurIPS và ICML dùng bố cục plain. Tiếp theo kiểm thử toàn bộ và dựng lại hai gói. |
