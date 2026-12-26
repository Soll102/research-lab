# Labs · Nên giữ, phát triển và bỏ những gì?

**Đề xuất giữ hai workflow chính.** Đưa Saved runs ra cạnh Setup, Progress và Review. Khi đang duyệt, hiển thị bằng chứng và việc cần xử lý ngay trên bản thảo. Giữ Experiments, xuất hội nghị, cấu hình model và so sánh cặp ở menu phụ.

| Quyết định | Số mục | Ý nghĩa |
|---|---:|---|
| Giữ | 93 | Giữ chức năng và hướng tương tác chính. Có thể chỉnh nhãn hoặc bổ sung thông tin |
| Phát triển | 62 | Sửa hành vi, thêm điều kiện bảo vệ hoặc hoàn thiện cách người dùng thực hiện công việc |
| Bỏ / gộp | 7 | Loại cách trình bày hiện tại, tách hành động nhập nhằng hoặc dọn thành phần thừa. Giữ năng lực nghiên cứu cần thiết |

**Cách đếm.** 162 dòng quyết định trong 14 nhóm, gồm nút, trang, trạng thái, lựa chọn, trường nhập và cụm thao tác cùng mục đích. Ví dụ, Previous và Next nằm chung một dòng, 24 bộ chọn model nằm chung một dòng. Một dòng là điểm vào từ Chat, một dòng là bộ chọn đã ẩn, chín dòng cuối chỉ dành cho bản phát triển. Số dòng không phải số nút hiển thị đồng thời. Hộp thoại tệp và các nút hệ thống lặp lại được gộp vào hành động mở chúng.

**Phiên bản và phạm vi.** Đối chiếu mã ứng dụng ở `8d5f7cc` và kiểm tra bổ sung tại `e5f913d`, hai mốc có cùng mã Labs. Kiểm tra Qt trên dữ liệu giả xác nhận 9 trang đích trong More kể cả các mục con ở bản thường, 24 bộ chọn model và một số đường thao tác trọng yếu. Các hàng còn lại mô tả điều kiện trong mã. Chưa chạy thủ công từng tùy chọn trên mọi gói hoặc hệ điều hành. Xem [review kỹ thuật](2026-12-24-labs-senior-review.md) và [nhật ký kiểm thử](WORKFLOW_PROGRESS.md).

## Dùng Labs và Research Studio trên mã nguồn ngày 26/12

**Advanced tools** mở thẳng các công cụ nâng cao. **Home**, **Projects & Library**, **Saved runs** và **Workspace files** nằm ở thanh bên. Nhấn **F1** để mở hướng dẫn. Trong dự án, chọn **Experiment → Experiment tools** cho các tác vụ thí nghiệm. Mở **Configure AI run** để chọn workflow viết bài.

| Việc cần làm | Thao tác | Kết quả và giới hạn |
|---|---|---|
| Mở lại dự án | Projects & Library → Refresh → chọn dự án → Open in Materials hoặc Open Setup | Đọc tệp dự án ở thư mục gốc, `research/` hoặc `projects/`. Open Setup nạp câu hỏi đã lưu. Chỉ bấm Start khi đã kiểm tra đầu vào. |
| Tìm bài từ ý tưởng | Idea hoặc Research plan → Find papers → sửa truy vấn, chọn chỉ mục → Approve & search | Agent tìm theo lô, lọc trùng và xếp hạng theo từ khóa. Tối đa 3 truy vấn, 2 chỉ mục, 6 lượt GET, 10 bài, 90 giây xử lý. Không dùng model. |
| Tiếp tục tìm | Stop → mở lại Find papers → Resume remaining | Đọc lại lịch sử tại máy và chỉ chạy các bước còn lại. Search log hiển thị trạng thái từng truy vấn. New search yêu cầu xác nhận thay lịch sử. |
| Chọn bài | Đánh dấu bài → Add to Materials → Save materials → Validate / freeze inputs | Các bài chọn chung một tệp JSON tại `notes/imports/`. Metadata only chỉ dùng cho thông tin thư mục. Quyền gửi và duyệt bài được quyết định riêng. |
| Đối chiếu nguồn | Chọn nguồn → Inspect source hoặc Add to Reviewer | Xem các phiên bản, tiền tố mã băm, quyền theo bên nhận và tối đa 4.000 ký tự đầu tệp chữ hiện tại. Ghi chú cần workspace có định danh. Thêm nguồn vào Reviewer không cấp quyền gửi. |
| Kiểm tra bài có sẵn | Reviewer → Browse → chọn bản Markdown hoặc văn bản UTF-8 → xếp nguồn theo thứ tự trích dẫn → Check locally | Tệp bên ngoài được sao chép vào `notes/review/` sau khi đồng ý. Kiểm tra tối đa 120 đoạn, đối chiếu chỉ số trích dẫn và một số đơn vị. Giá trị khớp vẫn cần người đọc đánh giá lập luận. |
| Kiểm tra báo cáo đã lưu | Saved runs → Open → chọn Original draft hoặc Revised draft → Open in Reviewer | Mở đúng tệp của bản đang xem trong workspace hiện tại. Chọn lại nguồn theo số trích dẫn. Quyết định trong Reviewer tách khỏi cổng duyệt cuối của workflow. |
| Sửa và kiểm tra lại | Chọn nhận xét → Edit passage → sửa → Compare → Accept edit → Recheck latest edit | Chọn đúng đoạn nếu có câu trùng. Reject giữ bản hiện hành. Undo thêm một mốc khôi phục. Chọn phiên bản trong Writing để xem thay đổi và xuất Markdown vào `exports/`. Tệp gốc được giữ nguyên. |
| Mở lại lịch sử | Writing → chọn lại tệp gốc → Open history | Đường dẫn tương đối và nội dung tệp gốc xác định lịch sử. Đổi tên hoặc đổi nội dung tạo lịch sử riêng. Tệp lịch sử chung cũ được giữ nguyên, chưa tự chuyển sang từng bài. |
| Xem chi phí chạy lại | Rerun preview → chọn thay đổi, run và bước bắt đầu → Preview rerun | Đọc checkpoint và biên nhận mới hơn nếu có. Tách HTTP đã xác nhận khỏi số chỗ đã dùng. Chưa áp dụng sửa đổi hoặc gửi yêu cầu. |
| Lập kế hoạch thử | Agent pilot → chọn nguồn, giới hạn → Build pilot plan → Approve plan | Chỉ lưu kế hoạch và quyết định cục bộ. Chưa chạy tác vụ tự động. Clear plan xóa nội dung đang hiển thị, vẫn giữ bản lưu. |

## Thay đổi sau review ngày 24/12

Bảng 162 mục bên dưới giữ quyết định ban đầu để đối chiếu. Khi dùng bản mới, áp dụng các thay đổi sau cho mục 79, 88–91 và 114–126. Hai điều khiển mới là **Regenerate locally** và **Container runtime**.

| Thao tác hiện tại | Khi nào dùng | Giới hạn |
|---|---|---|
| Saved runs → Restore as new run | Đối chiếu đường dẫn, dữ liệu và ngân sách trước khi tạo nhánh trong workspace đang mở. Giữ tệp `.labs-workspace` cùng thư mục gốc. Nếu chuyển dự án, cần có đủ tệp đầu vào tại đích. | Khi chỉ chép runs hoặc tạo lại đường dẫn cũ, không được ghi vào bản gốc. Sau khi tạo nhánh mới, cấp lại quyền gửi ở đích trước khi Resume. Bản cũ thiếu định danh vẫn chỉ đọc. |
| Review → Original draft hoặc Revised draft → BibTeX, RIS | Lưu các công bố được trích dẫn trong đúng bản đang xem. Tạo được từ nguồn khi chưa từng Polish, kể cả với run chỉ đọc. | Không có trích dẫn đánh số thì hai nút tắt. Nếu số trích dẫn không khớp nguồn có tiêu đề thì dừng và báo lỗi. |
| Review → LaTeX template → LaTeX | ZIP cục bộ mới có `main.tex`, `references.bib`, `manifest.json` và hình đã xác nhận nếu có. ICLR 2026 và CVPR 2027 có bộ định dạng đi kèm. Plain, NeurIPS và ICML dùng bố cục bài báo cơ bản. | Không tự biên dịch. Mỗi hình Markdown cần một dòng riêng. Bảng từ 7 cột có 1–3 dòng dữ liệu được chuyển tên trường sang bên trái khi dựng dự án mới. |
| Regenerate locally | Chỉ hiện khi có biên nhận định dạng khớp bản đang xem. Bật để tạo tệp mới từ nguồn, kể cả khi bản xuất cũ đã hỏng. | Mặc định dùng bản lưu đã xác minh nếu khớp định dạng và mẫu. Bản lưu LaTeX cũ có thể chỉ là tệp .tex. Nếu tệp đã thay đổi thì không thể chép trực tiếp. |
| Advanced tools → Export and formatting → Export source project | Chọn bản gốc, run có quyền ghi và hồ sơ CVPR hoặc ICLR. Xuất dự án hội nghị trong run. | Tách khỏi ZIP cục bộ trong Review. Cần khôi phục run chỉ đọc thành nhánh mới trước khi dùng. |
| Container runtime → Prepared local image digest → Compile isolated draft | Chọn Local Docker hoặc WSL Docker (Ubuntu) chứa ảnh đã chuẩn bị. Dán mã băm ảnh worker biên dịch. Có thể dừng bằng Cancel compile. | Phải có sẵn môi trường. WSL dùng Docker cục bộ trong Ubuntu và đường dẫn ổ Windows. Trình biên dịch chạy không đặc quyền, không mạng. PDF thành công vẫn cần duyệt nội dung. |
| Grant checked generated assets → Export public ZIP | Sau biên dịch, chỉ cấp quyền cho tệp đã kiểm tra. Khi xuất, cần đủ quyền public_export cho người nhận public, còn hiệu lực trên từng mã băm. | Chỉ tạo ZIP trên máy. Việc thu hồi ngăn lần xuất kế tiếp. Các tệp đã lưu trước đó vẫn tồn tại. |

Các thao tác xuất ở Review không gọi model hoặc dịch vụ trực tuyến. Chúng không tự đổi trạng thái duyệt. **Polish original with AI** là thao tác riêng có yêu cầu xác nhận. [Nhật ký chung](WORKFLOW_PROGRESS.md) ghi các lần chạy, phạm vi kiểm thử và phần chưa nghiệm thu.

## Ưu tiên tại thời điểm review

| Ưu tiên | Tình huống và bằng chứng | Tiêu chí đạt |
|---|---|---|
| **P0** | Polish tạo hai tệp cấu hình trong run chỉ đọc. Phần xác nhận gửi của Start có thể bị bỏ qua khi lỗi và báo sai về tìm web. Xem L1 và L2 trong review | Không ghi khi chỉ đọc. Không gửi khi thiếu quyền hoặc chưa xác nhận đủ phạm vi |
| **P0** | [Copy](../python-app/core/ui_main.py#L860) dùng [nội dung trước khi lược bớt](../python-app/core/ui_main.py#L4934). [Preview của Evidence Ledger](../python-app/core/ui_main.py#L4953) đã ẩn phần văn bản nguồn. Thử bằng clipboard giả vẫn đọc được dấu kiểm tra chỉ đặt trong phần ẩn | Copy chỉ lấy nội dung người dùng thấy. Nếu cần bản đầy đủ thì có hành động riêng, xem trước và xác nhận. Chưa có bằng chứng dữ liệu đã gửi ra ngoài |
| **P1** | Restore tạo nhánh nhưng danh sách không hiện. Resume khi chỉ còn duyệt bị chặn bởi quota. Xem L3 và L4 | Chọn được nhánh sau khi mở lại app. Ghi quyết định cuối hợp lệ với 0 yêu cầu mạng |
| **P1** | Với mẫu paper4, 24/32 câu kiểm tra không có đoạn nguồn hợp lệ. Ở survey4, cả 93 câu có nguồn ứng viên nhưng 3 câu bị đánh giá mâu thuẫn | Phân loại câu, kiểm tra trước khi gửi, bỏ lần gọi cho nhóm không có bằng chứng. Mỗi vấn đề phải mở được đúng vị trí hoặc nêu rõ đang thiếu nguồn |
| **P1** | [Xuất hội nghị](../python-app/core/research_authoring_ui.py#L258) đọc bản gốc ngay cả khi màn Review đang hiển thị bản sửa. [Open xóa trạng thái Polish](../python-app/core/ui_main.py#L3687) mà [các nút định dạng cần](../python-app/core/ui_main.py#L5033). Đã tái hiện riêng BibTeX bị khóa sau khi mở lại bằng kết quả mô phỏng | Chọn rõ phiên bản đầu vào trước khi xuất. Mở lại đúng phiên bản phải dùng được tệp còn hợp lệ, tệp đã đổi phải bị chặn |
| **P2** | Khi review, p95 mở Saved runs từ mã nguồn là 1.631 ms. Đã đo lại tại `00cb291`. | Đạt trên 250 run, p95 328,6 ms với gói thư mục và 348,9 ms với gói một tệp. Xem [phương pháp đo](WORKFLOW_PROGRESS.md#đo-lại-saved-runs). |

## Bảy mục nên bỏ hoặc gộp

| Hiện tại | Quyết định cụ thể |
|---|---|
| Stop here | Bỏ nhãn dễ nhầm thành tạm dừng. Cho chọn từ chối hoặc lưu để duyệt sau |
| Resume | Bỏ một nút chung cho cả duyệt cục bộ và gọi lại AI. Hiện hành động theo checkpoint |
| Results folder | Dùng chung tên Open run folder với nút trên thông báo lưu |
| Open results folder ở cảnh báo | Dùng chung hành động mở thư mục, giữ đích đúng theo cảnh báo |
| Export manuscript / public package | Tách xuất nguồn và đóng gói ZIP công khai |
| Labs (default) ở trang Experimental engine | Thay lựa chọn không thể chạy qua nút của engine bằng đường về Setup |
| English only trong Polish | Đã bỏ bộ chọn ẩn. Mô tả nút và hộp xác nhận cho biết AI chỉnh bài bằng tiếng Anh học thuật |

**Chức năng nên bổ sung.** Ưu tiên bảng điều kiện trước Start, hành động duyệt sau ở cả bốn cổng, danh sách câu cần xử lý có liên kết nguồn, sửa từng câu và đánh giá lại phần phụ thuộc, so sánh các phiên bản, cùng lựa chọn phiên bản khi xuất. Mỗi thao tác có gọi model cần hiện dự trù và giới hạn còn lại. Không tự tăng hạn mức hay quyền truy cập.

## Tra cứu theo màn hình

| Nhóm chức năng | Giữ | Phát triển | Bỏ / gộp | Tổng |
|---|---:|---:|---:|---:|
| [1. Thanh điều hướng và thao tác chính](#labs-1) | 4 | 5 | 0 | 9 |
| [2. Setup và xác nhận trước khi gửi](#labs-2) | 9 | 5 | 0 | 14 |
| [3. Data & retention](#labs-3) | 7 | 2 | 0 | 9 |
| [4. Workspace files](#labs-4) | 8 | 3 | 0 | 11 |
| [5. Research materials · Project, Materials, Review, Sharing](#labs-5) | 7 | 9 | 0 | 16 |
| [6. Progress, các cổng duyệt và thông báo lưu](#labs-6) | 4 | 6 | 2 | 12 |
| [7. Saved runs](#labs-7) | 2 | 6 | 1 | 9 |
| [8. Review, Report options và xuất nhanh](#labs-8) | 6 | 9 | 2 | 17 |
| [9. Experiments · ghi chú, một script và một lô CSV](#labs-9) | 13 | 3 | 0 | 16 |
| [10. Advanced tools · Export and formatting](#labs-10) | 6 | 6 | 1 | 13 |
| [11. Advanced tools · Models and roles, Request usage](#labs-11) | 5 | 3 | 0 | 8 |
| [12. Advanced tools · Writing evaluation](#labs-12) | 7 | 2 | 0 | 9 |
| [13. Advanced tools · Experimental engine](#labs-13) | 6 | 3 | 1 | 10 |
| [14. Advanced tools · Benchmark, chỉ khi có công cụ phát triển](#labs-14) | 9 | 0 | 0 | 9 |
| **Tổng** | **93** | **62** | **7** | **162** |

<a id="labs-1"></a>

## 1. Thanh điều hướng và thao tác chính

[ui_main.py dòng 2198](../python-app/core/ui_main.py#L2198) · [ui_main.py dòng 3129](../python-app/core/ui_main.py#L3129) · [ui_main.py dòng 4143](../python-app/core/ui_main.py#L4143) · [ui_main.py dòng 4188](../python-app/core/ui_main.py#L4188)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 1 | → Labs (từ Chat) | Xuất phát từ câu trả lời Chat. Đưa câu hỏi, hội thoại và các mục được chọn sang Setup. | Giữ | Giữ bước xem lại trước khi chạy. |
| 2 | Setup | Mở cấu hình nghiên cứu. Nút Start chung chỉ hiện tại đây khi nút dừng ẩn. | Giữ | Giữ là màn hình khởi đầu. |
| 3 | Progress | Xem trạng thái công việc và hoạt động từng bước. | Giữ | Để người dùng quay lại trong khi làm tác vụ khác. |
| 4 | Review / Review required | Bình thường mở báo cáo. Khi chờ duyệt, đưa về màn hình của cổng hiện tại. | Phát triển | Ghi tên cổng, số việc cần xử lý và phiên bản. |
| 5 | Start research | Tạo khảo sát theo chủ đề, có tìm kiếm web tự động. | Phát triển | Xác nhận đầu vào và truy vấn ngoài theo L2. |
| 6 | Start writing | Viết từ dự án kết quả đã có. Đòi dự án đủ điều kiện. | Phát triển | Đưa tới mục thiếu dữ liệu hoặc quyền theo L5. |
| 7 | Stop | Yêu cầu dừng công việc hiện tại. Với run chính, chờ bước đang xử lý và lưu tiến độ. Với Polish, gửi cờ dừng sửa. | Phát triển | Đặt tên theo tác vụ, báo khi đã lưu an toàn và bước có thể tiếp tục. |
| 8 | More | Đã bỏ lớp menu trung gian ngày 26/12. | Đã thay | Dùng thanh bên và các bước trong dự án. |
| 9 | Advanced tools | Nhóm xuất bản, model, đánh giá, engine, quota và Benchmark nếu được tích hợp. | Giữ | Giữ công việc ít dùng ngoài Setup. |

<a id="labs-2"></a>

## 2. Setup và xác nhận trước khi gửi

[labs_ui.py dòng 20](../python-app/core/labs_ui.py#L20) · [labs_ui.py dòng 147](../python-app/core/labs_ui.py#L147) · [labs_presenter.py dòng 49](../python-app/core/labs_presenter.py#L49) · [ui_main.py dòng 4171](../python-app/core/ui_main.py#L4171) · [send_preview_ui.py dòng 12](../python-app/core/send_preview_ui.py#L12)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 10 | Research a topic | Chọn chế độ tổng quan. Không chạy thí nghiệm tự động. | Giữ | Giữ phân biệt với viết từ số liệu sẵn có. |
| 11 | Write from results | Dùng số liệu đã có và nguồn nhập kèm. Không tự thực hiện lại thí nghiệm. | Giữ | Giữ riêng đường dẫn kiểm tra dữ liệu. |
| 12 | Research question or task / Writing question | Nhập yêu cầu. Dự án đã liên kết cung cấp câu hỏi và khóa ô sửa. | Giữ | Giữ nguyên tắc một nguồn câu hỏi cho mỗi run. |
| 13 | Attach files | Chỉ hiện khi nghiên cứu chủ đề chưa liên kết dự án. Tạo bản sao trong workspace, tối đa 8 tệp văn bản, 2 MiB mỗi tệp. | Phát triển | Hiện dung lượng, phần thực gửi và nơi lưu bản sao. |
| 14 | Remove from this run | Bỏ một tệp khỏi lượt chạy, giữ tệp gốc. | Giữ | Ghi rõ bản sao cục bộ còn được giữ. |
| 15 | Review materials / Edit in Materials | Mở Research materials cho chế độ viết hoặc dự án đang liên kết. | Giữ | Giữ đường tắt sửa câu hỏi và tài liệu dự án. |
| 16 | Preview và Close | Chỉ hiện hàng ngữ cảnh khi có nội dung từ Chat hoặc mục chọn trước. Xem rồi đóng cửa sổ. | Phát triển | Cho chọn từng đoạn hoặc từng nguồn cần gửi. |
| 17 | × ở hàng Chat | Xóa ngữ cảnh và các mục chọn trước khỏi Setup. | Giữ | Giữ tách biệt với danh sách tệp. |
| 18 | Limits / Hide limits | Mở hoặc thu gọn thiết lập độ dài và số yêu cầu. | Giữ | Giữ phần tóm tắt khi thu gọn. |
| 19 | Mục tiêu số từ | Chọn 3.000, 6.000 hoặc 12.000 từ, lưu lựa chọn. | Phát triển | Cảnh báo khi ít tài liệu hoặc quan sát, tránh kéo dài nội dung. |
| 20 | Số yêu cầu model | Khoảng 20–400, mặc định 80 khi chưa có lựa chọn hợp lệ. | Phát triển | Hiện cả ngân sách token, thời gian, dự phòng đánh giá và quota ngày. |
| 21 | Data & retention | Mở hộp thoại lưu dữ liệu và chẩn đoán cục bộ. | Giữ | Giữ đường vào trực tiếp. |
| 22 | Confirm data to send | Hiển thị bản tóm tắt dữ liệu khi có bản xem trước. Có thể dùng khi cấp quyền và khi bắt đầu. | Phát triển | Tách rõ cấp quyền với gửi ngay. Áp dụng nhất quán cho mọi đường gửi. |
| 23 | I confirm… · OK / Cancel | Xác nhận nơi nhận, dữ liệu và hạn mức. OK chỉ bật sau khi đánh dấu. | Giữ | Giữ mặc định chưa chọn, hủy phải không gửi. |

<a id="labs-3"></a>

## 3. Data & retention

[privacy_retention_ui.py dòng 41](../python-app/core/privacy_retention_ui.py#L41) · [privacy_retention_ui.py dòng 145](../python-app/core/privacy_retention_ui.py#L145) · [privacy_retention.py dòng 20](../python-app/core/privacy_retention.py#L20)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 24 | Minimal | Mặc định lưu tối thiểu, bỏ nhật ký prompt thô. Mốc lưu 7 ngày cho lượt mới. | Giữ | Giữ mặc định, ghi rõ mốc thời gian không đồng nghĩa tự xóa. |
| 25 | Full log | Ghi nhật ký chi tiết có thể chứa prompt, mốc 30 ngày. Thay đổi lựa chọn được lưu ngay cho run mới. | Phát triển | Nêu rõ dữ liệu nhạy cảm và thời hạn trước khi bật. |
| 26 | Run to inspect · Refresh | Chọn run, đọc lại danh mục dữ liệu để kiểm tra. | Phát triển | Đọc cả nhánh Restore và hiển thị workspace chứa run. |
| 27 | Preview cleanup | Xem các nhật ký prompt tạm không còn tham chiếu có thể dọn. Không áp dụng cho mọi tệp hết hạn. | Giữ | Giữ bước xem trước độc lập. |
| 28 | Cancel cleanup | Hủy danh sách đã chọn và xác nhận dọn. | Giữ | Giữ thao tác thoát an toàn. |
| 29 | I confirm deleting… · Confirm cleanup | Kiểm tra lại đối tượng đã xem trước rồi xử lý đối tượng còn khớp. | Giữ | Giữ xác nhận riêng. Hiện số đã xóa và bỏ qua. |
| 30 | Preview bundle | Xem gói chẩn đoán giới hạn trường, không tự gửi. | Giữ | Giữ xem trước nội dung thực. |
| 31 | Export locally… | Lưu gói hỗ trợ tại máy. | Giữ | Ghi rõ đây là gói hỗ trợ, tách khỏi bản sao nghiên cứu. |
| 32 | Close | Đóng hộp thoại. Chế độ lưu được cập nhật khi chọn. | Giữ | Giữ và báo trạng thái đã lưu. |

<a id="labs-4"></a>

## 4. Workspace files

[ui_main.py dòng 2236](../python-app/core/ui_main.py#L2236) · [ui_main.py dòng 3839](../python-app/core/ui_main.py#L3839) · [workspace_ui.py dòng 35](../python-app/core/workspace_ui.py#L35) · [workspace_ui.py dòng 201](../python-app/core/workspace_ui.py#L201)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 33 | Create… | Tạo thư mục làm việc mới. | Giữ | Giữ bước chọn nơi lưu. |
| 34 | Locate… | Chọn thư mục làm việc có sẵn và làm mới các trang liên quan. | Phát triển | Đổi tên thành Switch workspace. Xóa lựa chọn cũ ở mọi trang phụ thuộc. |
| 35 | Open Folder | Mở thư mục gốc của workspace bằng trình quản lý tệp. | Giữ | Giữ khác với mở thư mục một run. |
| 36 | Filter files… và cây thư mục | Lọc, chọn tệp, xem kích thước và tải nội dung phù hợp. | Giữ | Giữ tìm tại máy. |
| 37 | Thanh chia và Text preview / editor | Điều chỉnh độ rộng, xem hoặc sửa tệp văn bản đủ điều kiện. | Giữ | Giữ cảnh báo sửa chưa lưu. |
| 38 | New file | Tạo tệp trong workspace. | Giữ | Giữ kiểm tra tên và vị trí. |
| 39 | Save | Ghi thay đổi ở trình soạn thảo. | Giữ | Giữ tách khỏi Save project. |
| 40 | Reload | Đọc lại cây tệp và nội dung. | Giữ | Giữ xác nhận khi đang sửa. |
| 41 | Use in run | Thêm tệp hiện có vào danh sách đầu vào khi chế độ cho phép. | Phát triển | Hiện lý do bị khóa, đánh dấu tệp đã chọn. |
| 42 | Clear inputs | Bỏ toàn bộ lựa chọn tệp. | Giữ | Giữ tách khỏi xóa dữ liệu. |
| 43 | Open | Mở tệp đã chọn bằng ứng dụng của hệ điều hành. | Phát triển | Đổi thành Open externally để phân biệt với xem trong Labs. |

<a id="labs-5"></a>

## 5. Research materials · Project, Materials, Review, Sharing

[research_materials_ui.py dòng 63](../python-app/core/research_materials_ui.py#L63) · [research_materials_ui.py dòng 269](../python-app/core/research_materials_ui.py#L269) · [research_materials_ui.py dòng 377](../python-app/core/research_materials_ui.py#L377) · [research_project.py dòng 15](../python-app/core/research_project.py#L15) · [research_sharing.py dòng 12](../python-app/core/research_sharing.py#L12)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 44 | Project → Materials → Review → Sharing | Bốn tab nhập thông tin, chuẩn hóa tài liệu, duyệt số đo và cấp quyền. | Phát triển | Gắn tiến độ và lỗi ngay trên từng tab. Phân biệt Review observations với Review bản thảo. |
| 45 | Use this project for the next run | Liên kết hoặc bỏ liên kết dự án cho lần chạy tới. | Giữ | Giữ khôi phục câu hỏi và lựa chọn riêng khi bỏ liên kết. |
| 46 | Project path · Load project | Nhập đường dẫn tương đối và nạp dự án. | Phát triển | Thêm chọn từ danh sách và tìm dự án gần đây. |
| 47 | Project ID · Question · Save project | Sửa thông tin, lưu mô tả dự án và danh sách vật liệu. | Giữ | Giữ yêu cầu lưu trước khi xác thực. |
| 48 | Research mode | Chọn Research a topic, Write from results hoặc Experiment notes. | Phát triển | Nêu rõ Experiment notes là hồ sơ ghi chú riêng, không phải workflow Start thứ ba. |
| 49 | Bảng vật liệu | Sửa ID, vai trò, đường dẫn, định dạng, ánh xạ. Vai trò gồm idea, experiment_log, measurements, figure và reference. | Phát triển | Dùng danh sách chọn, xem trước dữ liệu và báo lỗi từng dòng. |
| 50 | Mapping | Nhập ánh xạ JSON cho dòng được chọn. | Phát triển | Thêm trình chọn cột và ví dụ kết quả. Giữ chế độ JSON nâng cao. |
| 51 | Add material | Thêm dòng khai báo tài liệu. | Phát triển | Cho chọn tệp và gợi ý vai trò, không tự cấp quyền. |
| 52 | Remove selected | Bỏ khai báo đã chọn khỏi danh sách. | Giữ | Ghi rõ ảnh hưởng tới bản đã xác thực. |
| 53 | Validate / freeze inputs | Tạo bản chụp đầu vào và registry phục vụ kiểm tra. | Phát triển | Hiện đơn vị, số lỗi và chênh lệch so với bản đã duyệt. |
| 54 | Danh sách Observation · Reviewer · Approve checked observations | Chọn từng quan sát, nhập tên người duyệt và ghi phê duyệt. | Giữ | Giữ tách biệt với quyền gửi và phê duyệt nộp bài. |
| 55 | Share selected artifacts | Chọn đúng đối tượng kèm mã băm, có giới hạn riêng cho gói CSV thô. | Giữ | Giữ nguyên tắc lựa chọn tường minh. |
| 56 | Scope · Recipient | Chọn provider, human_review hoặc public_export và nơi nhận cụ thể. | Phát triển | Giải thích từng phạm vi bằng ngôn ngữ người dùng. |
| 57 | Allow derived context from authorized ancestors | Cho phép dùng tiếp ngữ cảnh sinh ra từ dữ liệu đã được cấp quyền. Mặc định tắt. | Phát triển | Chỉ ra bước sẽ bị chặn nếu không cấp. Không bật hộ. |
| 58 | Grant selected | Xem trước và cấp quyền cho đúng các mục, phạm vi và người nhận. | Giữ | Giữ kiểm tra lại quyền khi gửi. |
| 59 | Danh sách quyền · Revoke selected grant | Xem trạng thái và thu hồi quyền đã chọn. | Giữ | Giữ báo rõ hiệu lực cho lần gửi sau. |

<a id="labs-6"></a>

## 6. Progress, các cổng duyệt và thông báo lưu

[ui_main.py dòng 2521](../python-app/core/ui_main.py#L2521) · [ui_main.py dòng 2595](../python-app/core/ui_main.py#L2595) · [ui_main.py dòng 4376](../python-app/core/ui_main.py#L4376) · [crew_graph.py dòng 2206](../python-app/core/crew_graph.py#L2206) · [crew_graph.py dòng 2346](../python-app/core/crew_graph.py#L2346) · [labs_ui.py dòng 78](../python-app/core/labs_ui.py#L78)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 60 | Agent progress và dòng thời gian | Theo dõi các bước và trạng thái. Đây là chỉ báo, không phải nút ra lệnh cho agent. | Phát triển | Hiện bước đang chờ gì, lượt dùng và khả năng thử lại. |
| 61 | Step details | Bật hoặc thu gọn chi tiết khi có thông tin từng bước. | Giữ | Giữ mặc định thu gọn. |
| 62 | Research direction | Duyệt câu hỏi, hướng nghiên cứu và giới hạn trước tìm nguồn. | Phát triển | Cho chỉnh phạm vi rồi xác nhận lại. |
| 63 | Literature screening | Xem các tài liệu được chọn trước khi phân tích. | Phát triển | Cho loại nguồn, xem phạm vi nội dung và lý do chọn. |
| 64 | Plan & synthesis | Xem kế hoạch, tổng hợp và phản biện phương pháp. | Phát triển | Mở trực tiếp tài liệu liên quan và hiển thị các việc phải sửa. |
| 65 | Final draft review | Duyệt bản gốc, kiểm tra yêu cầu và trạng thái bản thảo. Khóa đổi bản trong lúc duyệt. | Phát triển | Hiện số câu được hỗ trợ, mâu thuẫn, thiếu nguồn và lỗi kỹ thuật. |
| 66 | Approve & continue | Phê duyệt nội dung tại cổng hiện tại. Không tự gửi bài đi công bố. | Phát triển | Ở cổng cuối đổi thành Record draft decision và nêu rõ bản được duyệt. |
| 67 | Stop here | Ghi quyết định từ chối tại cổng rồi dừng, dễ bị hiểu thành tạm dừng. | Bỏ / gộp | Bỏ nhãn này. Tách Reject and stop với Save and review later, giữ lịch sử từ chối. |
| 68 | Pause and create experiment notes… | Chỉ ở cổng kế hoạch. Xác nhận dừng lượt hiện tại rồi tạo dự án ghi chú riêng. | Giữ | Giữ và dẫn về run gốc khi ghi chú xong. |
| 69 | Open folder ở thông báo lưu | Mở thư mục kết quả của run. | Giữ | Giữ lối vào tại thông báo. |
| 70 | Update history | Chỉ hiện khi có thể sửa chỉ mục của lượt đã lưu. Không chạy lại model. | Giữ | Giữ cách khôi phục riêng. |
| 71 | Results folder | Mở thư mục run qua cùng hàm với Open folder, ở trang Artifacts. | Bỏ / gộp | Bỏ tên gọi thứ hai. Dùng chung hành động Open run folder ở cả hai vị trí. |

<a id="labs-7"></a>

## 7. Saved runs

**Cập nhật sau review tại `00cb291`.** Cả hai gói Windows đã tìm được 250/250 câu hỏi theo phần sau nhãn rút gọn. Bảng vẫn giữ phân loại ban đầu để tiện theo dõi các đề xuất.

[ui_main.py dòng 2365](../python-app/core/ui_main.py#L2365) · [ui_main.py dòng 3419](../python-app/core/ui_main.py#L3419) · [ui_main.py dòng 3490](../python-app/core/ui_main.py#L3490) · [ui_main.py dòng 3599](../python-app/core/ui_main.py#L3599) · [ui_main.py dòng 3756](../python-app/core/ui_main.py#L3756) · [workspace_branch.py dòng 370](../python-app/core/workspace_branch.py#L370)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 72 | Search question or run name… | Tìm theo tên thư mục hoặc toàn bộ câu hỏi đã lưu. Hồ sơ cũ có thể cần tải nền khi tìm. | Phát triển | Đã kiểm tra từ khóa cuối câu, Unicode và giữ bộ lọc khi phân trang. Tiếp tục kiểm tra hồ sơ cũ trên dữ liệu lớn. |
| 73 | Bộ lọc dự án | Chọn dự án, tất cả hoặc nhóm không liên kết khi có. | Giữ | Giữ. |
| 74 | Bộ lọc trạng thái | Lọc theo nhãn trạng thái tổng hợp. | Phát triển | Bổ sung lọc riêng chờ duyệt, hết ngân sách và cần đánh giá. |
| 75 | Danh sách chọn run | Chọn một run để xem thông tin và thao tác. | Phát triển | Đổi thành bảng có tên, trạng thái chạy, trạng thái bài, thời điểm và quota còn lại. |
| 76 | Previous / Next | Chuyển trang kết quả đã lọc. | Giữ | Giữ phân trang khi chuyển thành bảng. |
| 77 | Open | Mở hồ sơ đã lưu, có thể chỉ đọc khi sai hoặc thiếu danh tính workspace. | Phát triển | Hiển thị chỉ đọc rõ ràng và khóa mọi đường ghi phụ thuộc. |
| 78 | Resume dùng chung | Hiện Review draft, Reassess draft hoặc Resume tùy checkpoint. Có thể duyệt cổng cuối tại máy khi hết hạn mức. | Bỏ / gộp | Đã tách nhãn theo tác vụ. Cần kiểm tra thao tác ở nhiều trạng thái ngắt và khôi phục. |
| 79 | Restore as new run | Tạo, hiển thị và chọn nhánh mới sau khi kiểm tra. Quyền chia sẻ không tự chuyển. | Phát triển | Cần hướng dẫn đối chiếu tệp và quyền ở workspace đích. |
| 80 | Refresh | Quét danh sách và header, tải nền phần thiếu của bản ghi lớn. Bỏ kết quả đến muộn sau khi đổi danh sách. | Phát triển | Còn quét thư mục trên giao diện. Đánh giá thêm với workspace lớn hơn và chỉ đọc lại phần thay đổi. |

<a id="labs-8"></a>

## 8. Review, Report options và xuất nhanh

[ui_main.py dòng 2626](../python-app/core/ui_main.py#L2626) · [ui_main.py dòng 2678](../python-app/core/ui_main.py#L2678) · [ui_main.py dòng 4263](../python-app/core/ui_main.py#L4263) · [ui_main.py dòng 4293](../python-app/core/ui_main.py#L4293) · [ui_main.py dòng 4660](../python-app/core/ui_main.py#L4660) · [ui_main.py dòng 5033](../python-app/core/ui_main.py#L5033)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 81 | Original draft / Revised draft | Bộ chọn chỉ hiện khi có hai bản khác nhau đọc được. Mỗi bản đọc tối đa 2 MiB. Bản sửa ở đây là sản phẩm Polish. | Phát triển | Hiển thị so sánh, ngày sửa, mức duyệt và lý do không đọc được bản quá lớn. |
| 82 | Report options | Mở Draft checks and formats hoặc Run artifacts. | Giữ | Giữ gom chức năng phụ. |
| 83 | Draft checks and formats | Mở trang kiểm tra, sửa và xuất định dạng bổ sung. | Phát triển | Đưa kiểm tra cục bộ ra ngay Review. Tách nhóm AI với nhóm xuất. |
| 84 | Check draft locally | Kiểm tra bản đang chọn, không gọi model hoặc mạng. | Giữ | Cho thấy lỗi theo dòng và điều chưa kiểm tra được. |
| 85 | Polish original with AI… | Chạy từ bản gốc. Có thể tra cứu tài liệu trực tuyến, sửa đoạn rồi đánh giá bản sửa. | Phát triển | Chặn trên run chỉ đọc, xem trước đủ hai lượt và lưu phiên bản riêng. Xem L1. |
| 86 | Rounds | Giới hạn 1–5 vòng, mặc định 1. Hộp thoại nêu tối đa hai yêu cầu model mỗi vòng. | Giữ | Giữ giới hạn, hiện số đã dùng thực tế. |
| 87 | English only trong bộ chọn ngôn ngữ Polish | Đã bỏ bộ chọn ẩn và tham số ngôn ngữ không có tác dụng. | Bỏ / gộp | Ngôn ngữ đầu ra hiển thị trong mô tả nút và hộp xác nhận. Không tính là nút đang hiển thị. |
| 88 | LaTeX template | Chọn plain, NeurIPS, ICLR, ICML hoặc CVPR 2027 cho luồng định dạng qua Polish. | Phát triển | Gộp cấu hình mẫu với màn xuất, chỉ rõ mẫu nào hỗ trợ dự án đầy đủ. |
| 89 | BibTeX | Xuất tệp .bib nếu kết quả Polish khớp bản đang xem và tệp tồn tại. Đã tái hiện nút bị tắt khi mở lại. | Phát triển | Khôi phục liên kết đã xác minh theo bản thảo. Cho tạo từ nguồn mà không cần Polish. |
| 90 | RIS | Xuất tệp RIS với điều kiện giống BibTeX. | Phát triển | Cho xuất trực tiếp từ nguồn và mở lại được sau khi đóng app. |
| 91 | LaTeX | Xuất tệp hoặc dự án LaTeX có sẵn từ kết quả Polish phù hợp. | Phát triển | Cho tạo lại từ bản được chọn và tách khỏi vòng gọi AI. |
| 92 | Export Report .md / Export draft .md | Lưu bản Markdown đang xem, nhãn thay đổi theo trạng thái. | Giữ | Giữ xuất nháp. Sửa chú giải nếu khiến người dùng nghĩ luôn xuất bản gốc. |
| 93 | Export PDF / Export draft PDF | Tạo bản PDF cục bộ theo nội dung đang chọn và mức duyệt. | Giữ | Giữ cảnh báo bản nháp và tách khỏi duyệt nộp bài. |
| 94 | Run artifacts | Liệt kê hiện vật của run theo loại công việc và tệp thực có. | Phát triển | Cho tìm theo bước, ưu tiên chứng cứ của cổng đang chờ. |
| 95 | Show / Hide theo tên tài liệu | Mở hoặc thu gọn từng mục. Nội dung được tải theo nhu cầu. | Giữ | Giữ đọc nền và kiểm tra đúng lựa chọn khi phản hồi về. |
| 96 | Copy ở khung nội dung | Chép văn bản qua bộ chuyển Markdown. Khi xem Evidence Ledger, Copy còn lấy cả phần nguồn đã bị ẩn trên màn hình. | Phát triển | Ưu tiên sửa. Chỉ sao chép nội dung được hiển thị, tách hành động lấy toàn bộ và yêu cầu xác nhận. |
| 97 | Open results folder trên cảnh báo | Mở thư mục gắn với cảnh báo khi không hiển thị được nội dung. | Bỏ / gộp | Bỏ nhãn thứ ba. Dùng cùng Open run folder, giữ đúng đường dẫn của cảnh báo. |

**Các mục Show / Hide trong Run artifacts.** [Danh mục](../python-app/core/crew_graph.py#L40) khai báo 43 loại. [Trình xem](../python-app/core/ui_main.py#L4841) chỉ liệt kê tệp đang có, khác rỗng và phù hợp loại bài. Bản xem trước giới hạn 2 MiB mỗi tệp. Survey bỏ các mục dữ liệu đầu vào dự báo, mã thí nghiệm, kết quả chạy và phân tích. Những tên dưới đây là nhãn tiếng Anh của ứng dụng.

- **Kế hoạch, quyết định và nguồn** gồm Initial Research Plan, Human Review Decisions, Research Protocol and Role Contracts, Search and Screening Record, Literature Search Plan, Selected Sources, Autonomous Web Discovery, Citation Map and Source Scope, Execution Provenance, Draft Readiness, Research Roadmap.
- **Ngữ cảnh, tổng quan và thiết kế** gồm Chat Context, Workspace Inputs, Literature Review, Topic Clusters, Claim Cross-Check, Taxonomy and Deep Reads, Gap Analysis, Input Data and Forecast Context, Experiment Resources, Reviewed Research Design.
- **Thực thi, phân tích và bằng chứng** gồm Experiment Code, Run Results, Analysis, Evidence Verification, Source-Linked Evidence Ledger, Evidence Ledger Records, Citation Verification, Structured Reasoning, Knowledge Synthesis.
- **Phản biện, bản thảo và kiểm tra** gồm Critic, Ideas and Hypotheses, REPORT, Raw Writer Reply, Argument Outline, Manuscript Story, Article Claim Audit, Article Revision Findings, Measured Run Diagnostics, Task Output Validation, Targeted Revision Summary, Source Selection Log, Peer review.

Giữ khả năng đọc hồ sơ chi tiết. Đưa Article Claim Audit, Draft Readiness và Task Output Validation ra vị trí dễ tìm ở Review. Bổ sung liên kết trực tiếp tới phản biện kế hoạch và hồ sơ kiểm tra cuối theo L6.

<a id="labs-9"></a>

## 9. Experiments · ghi chú, một script và một lô CSV

[ui_main.py dòng 2444](../python-app/core/ui_main.py#L2444) · [ui_main.py dòng 3157](../python-app/core/ui_main.py#L3157) · [ui_main.py dòng 3279](../python-app/core/ui_main.py#L3279) · [experiment_ui.py dòng 91](../python-app/core/experiment_ui.py#L91) · [experiment_batch_ui.py dòng 64](../python-app/core/experiment_batch_ui.py#L64)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 98 | Create experiment notes (no code runs) | Tạo dự án new_experiment để ghi chú. Không chạy mã. | Giữ | Giữ tách biệt với hai lệnh thực thi. |
| 99 | Review and run a script… | Mở quy trình Select → Review → Result khi môi trường thí nghiệm đã bật và workspace rảnh. | Phát triển | Hiện trước điều kiện môi trường còn thiếu. |
| 100 | Choose Python source | Chọn mã nguồn cần duyệt. | Giữ | Giữ chọn rõ từng script. |
| 101 | Choose data files / Clear data | Chọn tối đa 8 tệp hoặc bỏ lựa chọn. | Giữ | Giữ tách dữ liệu khỏi mã. |
| 102 | Wall time | Giới hạn 1–300 giây, mặc định 120. | Giữ | Giữ giới hạn cho một công việc. |
| 103 | Prepare snapshot for review (does not run) | Đóng băng mã, dữ liệu và cấu hình để xem. | Giữ | Giữ bước chuẩn bị độc lập. |
| 104 | Xác nhận đã xem · nhập SHA256 · Approve and run once | Đối chiếu mã xác nhận đầy đủ và chỉ duyệt chạy một lần. | Giữ | Giữ ràng buộc với đúng nội dung được duyệt. |
| 105 | Cancel job / Close | Yêu cầu hủy công việc hoặc đóng hộp thoại. | Giữ | Hiện rõ khi còn đang dừng. |
| 106 | Run fixed CSV regression batch… | Mở quy trình Plan → Review → Result cho bài toán hồi quy cố định. | Phát triển | Nêu rõ giả định và giới hạn của phép thử trước khi chọn dữ liệu. |
| 107 | Choose CSV file | Chọn một tệp dữ liệu cho lô. | Giữ | Giữ xem trước cục bộ. |
| 108 | Feature column / Target column | Nhập tên chính xác hai cột số. | Phát triển | Đổi thành chọn từ danh sách cột đã đọc và cảnh báo cột không hợp lệ. |
| 109 | Split seeds | Chọn 1–3 seed khác nhau, giá trị 0–65535. | Giữ | Giữ phục vụ tái lập. |
| 110 | Held-out test set / Time limit per trial | Tỷ lệ kiểm tra 10–40%, mặc định 25%. Mỗi lần thử 1–30 giây, mặc định 30. | Giữ | Giữ và cho xem tổng thời gian tối đa của lô. |
| 111 | Prepare batch (does not run) | Chuẩn bị lô và bản xem trước. | Giữ | Giữ chưa thực thi khi chuẩn bị. |
| 112 | Xác nhận đã xem · nhập SHA256 · Approve and run this batch once | Duyệt chính xác lô vừa kiểm tra và chạy một lần. | Giữ | Giữ riêng khỏi quyền gửi số liệu. |
| 113 | Cancel work / Close | Hủy phần việc đang chạy hoặc đóng hộp thoại. | Giữ | Giữ trạng thái từng lần thử đã kết thúc. |

<a id="labs-10"></a>

## 10. Advanced tools · Export and formatting

[research_authoring_ui.py dòng 57](../python-app/core/research_authoring_ui.py#L57) · [research_authoring_ui.py dòng 171](../python-app/core/research_authoring_ui.py#L171) · [research_authoring_ui.py dòng 214](../python-app/core/research_authoring_ui.py#L214) · [research_authoring_ui.py dòng 258](../python-app/core/research_authoring_ui.py#L258) · [research_authoring_ui.py dòng 348](../python-app/core/research_authoring_ui.py#L348)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 114 | Conference profile | Chọn generic, cvpr-2027-review hoặc iclr-2026-review. Xuất nguồn hội nghị yêu cầu CVPR hoặc ICLR. | Phát triển | Phân biệt hồ sơ hội nghị với mẫu LaTeX của Polish. Chặn sớm lựa chọn không tương thích. |
| 115 | Plot type | Chọn biểu đồ cột hoặc đường. | Giữ | Giữ tạo hình tại máy. |
| 116 | Matched-condition comparison | Yêu cầu so sánh theo điều kiện khớp khi tạo hình. | Phát triển | Hiện những điều kiện đã khớp hoặc còn thiếu. |
| 117 | Render local plot | Kiểm tra dữ liệu và phê duyệt, hỏi ID quan sát để dựng hình. | Phát triển | Thay nhập chuỗi ID bằng danh sách chọn có nhãn và đơn vị. |
| 118 | Runtime setup instructions | Xem hướng dẫn chuẩn bị môi trường biên dịch. | Giữ | Giữ tách khỏi thao tác thực thi. |
| 119 | Prepared local image digest | Cung cấp mã nhận dạng ảnh môi trường đã chuẩn bị ở máy. | Phát triển | Kiểm tra định dạng và tình trạng sẵn sàng ngay khi nhập. |
| 120 | Compile isolated draft | Biên dịch dự án nguồn trong môi trường tách biệt. Hàm tạo dự án đọc bản gốc 08_report.md. | Phát triển | Chọn và khóa đúng phiên bản. Báo rõ nếu đang xem bản sửa nhưng nguồn là bản gốc. |
| 121 | Cancel compile | Yêu cầu hủy công việc biên dịch. | Giữ | Giữ và hiển thị kết quả hủy. |
| 122 | Danh sách generated assets | Chọn các tệp sinh ra cần cấp quyền. | Giữ | Giữ xem mã băm và kiểm tra phiên bản. |
| 123 | Consent scope · Recipient · Reviewer | Chọn public_export hoặc human_review, nhập nơi nhận và người cấp quyền. | Giữ | Giữ tách khỏi quyền provider của Research materials. |
| 124 | Grant checked generated assets | Cấp quyền cho tài sản đã đánh dấu. | Giữ | Giữ xác nhận theo đúng tệp và đối tượng. |
| 125 | Export manuscript / public package | Một nút có hai kết quả. Trước khi biên dịch hợp lệ sẽ xuất nguồn. Sau biên dịch có thể tạo gói công khai theo quyền. | Bỏ / gộp | Bỏ nút hai nghĩa. Tách Export source project và Export public ZIP. Hiện điều kiện riêng của mỗi nút. |
| 126 | Record human submission approval | Ghi quyết định của người duyệt gắn với gói chính xác. Không nộp bài tự động. | Phát triển | Hiện người duyệt, phiên bản và điều kiện khiến quyết định hết hiệu lực. |

<a id="labs-11"></a>

## 11. Advanced tools · Models and roles, Request usage

[ui_main.py dòng 2482](../python-app/core/ui_main.py#L2482) · [ui_main.py dòng 2818](../python-app/core/ui_main.py#L2818) · [ui_main.py dòng 2871](../python-app/core/ui_main.py#L2871) · [ui_main.py dòng 2938](../python-app/core/ui_main.py#L2938) · [budget.py dòng 200](../python-app/core/budget.py#L200)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 127 | Automatically refresh the public catalog | Bật hoặc tắt cập nhật danh mục công khai tự động. | Giữ | Giữ tùy chọn này tách khỏi kiểm tra model bằng yêu cầu thật. |
| 128 | Scan interval | Chọn 1, 6, 12 hoặc 24 giờ. | Giữ | Giữ, làm mờ khi tắt tự động. |
| 129 | Refresh free catalog | Cập nhật danh mục model miễn phí. | Giữ | Ghi rõ thời điểm thành công và tình trạng dữ liệu cũ. |
| 130 | Manage my pool in Settings | Mở Settings để quản lý tập model có thể dùng. | Giữ | Giữ một nơi cấu hình chung. |
| 131 | View model test log · Close | Mở và đóng nhật ký kiểm tra model ở chế độ đọc. | Phát triển | Hiện lần thử gần nhất, độ trễ và lý do bị loại từng model. |
| 132 | Automatic hoặc model được chọn cho từng vai trò | 24 bộ chọn được tạo từ cấu hình vai trò. Danh sách lọc model văn bản hợp lệ, thay đổi cho lượt sau. | Phát triển | Ưu tiên vai trò dùng trong workflow đang chọn, hiển thị model thực dùng và lý do chuyển dự phòng. |
| 133 | Request usage và biểu đồ token | Xem trạng thái quota, mức tiêu thụ và hoạt động. | Phát triển | Tách quota ngày, giới hạn từng run, lượt đã xác nhận, đã giữ và token chưa có số đo. |
| 134 | Refresh OpenRouter quota | Yêu cầu cập nhật thông tin hạn mức, không chạy suy luận. | Giữ | Giữ riêng khỏi Refresh free catalog. |

**Các vai trò hiện có.** Bộ chọn được tạo từ khóa cấu hình. Một số nhãn hiển thị trùng nhau nên dùng mã vai trò để phân biệt. Danh sách này mô tả cấu hình khả dụng, không có nghĩa mọi vai trò đều được gọi trong từng lượt.

- Lập kế hoạch và tìm nguồn gồm `manager`, `planner`, `search`, `extract`, `data`, `taxonomy`, `deep_reader`, `analyzer`.
- Phân tích và đối chiếu gồm `synthesize`, `synthesizer`, `analyst`, `evidence`, `verifier`, `idea`.
- Viết, phản biện và sửa gồm `reporter`, `writer`, `critic`, `reviewer`, `reflection`, `judge`, `polish`, `polish_reviewer`.
- Liên quan mã và thực thi gồm `coder`, `runner`. Chọn model cho vai trò không cấp quyền chạy mã.

<a id="labs-12"></a>

## 12. Advanced tools · Writing evaluation

[research_quality_ui.py dòng 19](../python-app/core/research_quality_ui.py#L19) · [research_quality_ui.py dòng 104](../python-app/core/research_quality_ui.py#L104) · [research_quality_ui.py dòng 176](../python-app/core/research_quality_ui.py#L176) · [research_quality_ui.py dòng 193](../python-app/core/research_quality_ui.py#L193) · [research_quality_ui.py dòng 240](../python-app/core/research_quality_ui.py#L240) · [research_quality_ui.py dòng 264](../python-app/core/research_quality_ui.py#L264)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 135 | Saved research run directory · Load / refresh | Đọc hồ sơ và tình trạng bài từ đường dẫn được chọn. | Phát triển | Chọn trực tiếp từ Saved runs và hiển thị phiên bản cùng nguồn. |
| 136 | Bảng findings · mở dòng hoặc Enter | Xem vị trí và trích đoạn nguồn gắn với phát hiện khi có liên kết hợp lệ. | Phát triển | Đưa cả nhận định ở 08d vào danh sách với bộ lọc theo mức độ. |
| 137 | Compare saved runs… | Chọn hai run, hồ sơ so sánh và nơi lưu kết quả. | Giữ | Giữ so sánh nguồn mô tả và PDF của engine. So sánh benchmark có kiểm soát chỉ có khi tích hợp công cụ phát triển. |
| 138 | Open paired review folder… | Đọc gói và mở thư mục review của cặp. | Giữ | Giữ riêng với thư mục của run. |
| 139 | Record human A/tie/B… | Chọn cặp, A, hòa hoặc B, nhập người đánh giá và giới hạn nhận xét. | Giữ | Giữ quyết định con người tách khỏi đánh giá model. |
| 140 | Unscored draft note… | Nhập mã bản nháp, người viết và ghi chú gắn đúng bản, không suy ra điểm. | Giữ | Giữ hỗ trợ rà soát một bài. |
| 141 | Grant checked review assets… | Chọn tệp trong gói, xác nhận người nhận và tên người cấp. | Giữ | Giữ tách quyền theo người nhận, kiểm tra lại đúng run. |
| 142 | Export blinded review… | Xuất cục bộ tài liệu được phép cho đúng người nhận, loại phần ánh xạ riêng. | Giữ | Giữ xem trước và kiểm tra quyền tại lúc xuất. |
| 143 | Stop trong Writing evaluation | Yêu cầu dừng công việc đánh giá đang chạy. | Giữ | Đặt tên có ngữ cảnh để phân biệt với Stop của run. |

<a id="labs-13"></a>

## 13. Advanced tools · Experimental engine

[orchestra_ui.py dòng 15](../python-app/core/orchestra_ui.py#L15) · [orchestra_ui.py dòng 66](../python-app/core/orchestra_ui.py#L66) · [orchestra_ui.py dòng 87](../python-app/core/orchestra_ui.py#L87) · [ui_main.py dòng 3322](../python-app/core/ui_main.py#L3322)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 144 | Labs (default) trong bộ chọn engine thử nghiệm | Nếu chọn mục này rồi bấm Run experimental engine thì chỉ hiện hướng dẫn về nút Start. | Bỏ / gộp | Bỏ trạng thái có thể bấm chạy mà không khởi động. Giữ Labs mặc định qua Setup, thêm Back to Setup. |
| 145 | PaperOrchestra — adapted, isolated | Chọn engine tùy chọn dành cho dự án kết quả đã duyệt. | Phát triển | Gắn nhãn thử nghiệm, hiện điều kiện dữ liệu và khác biệt với luồng mặc định. |
| 146 | Prepared runtime manifest JSON path | Chọn cấu hình môi trường đã chuẩn bị qua đường dẫn. | Giữ | Giữ kiểm tra cấu hình. |
| 147 | Writer / Reflection model | Chọn hai model từ danh sách miễn phí có hỗ trợ hình ảnh. | Phát triển | Hiện riêng điều kiện dùng được của từng model. |
| 148 | Allow TeX and refinement to run | Đồng ý cho phép thực thi bước TeX và sửa bài của engine. | Giữ | Giữ mặc định chưa đồng ý. |
| 149 | Prepare optional runtime… | Chọn tệp khóa phụ thuộc đã xem, nơi lưu manifest mới và xác nhận dựng môi trường cục bộ. | Giữ | Giữ tách biệt với quyền gửi dữ liệu hoặc chạy job. |
| 150 | Check selected runtime | Chạy chẩn đoán môi trường đã chọn. | Giữ | Giữ kết quả xác minh riêng. |
| 151 | Run experimental engine | Yêu cầu dự án kết quả, quyền thực thi và khóa API. Đặt giới hạn riêng 80 yêu cầu, 100.000 token, 90 giây mỗi bước, tổng 900 giây. | Phát triển | Hiện giới hạn riêng và nguồn kèm theo trước khi gửi, nhất là nguồn từ run đang xem. |
| 152 | Stop engine | Yêu cầu dừng worker của engine. | Giữ | Giữ dừng riêng. |
| 153 | Open engine artifact | Khi có tài liệu, kiểm tra mã băm rồi mở ngoài ứng dụng. | Giữ | Giữ điều kiện đúng phiên bản. |

<a id="labs-14"></a>

## 14. Advanced tools · Benchmark, chỉ khi có công cụ phát triển

[ui_main.py dòng 2465](../python-app/core/ui_main.py#L2465) · [pipeline_bench_ui.py dòng 100](../python-app/benchmarks/labs/pipeline_bench_ui.py#L100)

| Mục | Nút hoặc chức năng | Hành vi hiện tại | Quyết định | Việc cụ thể |
|---:|---|---|---|---|
| 154 | Frozen test case | Chọn cả bộ hoặc một ca cố định. | Giữ | Giữ ngoài bản thường. |
| 155 | Track | Chọn Full production pipeline, Writing only hoặc Source discovery. | Giữ | Giữ đo tách từng phần. |
| 156 | Variant | Chọn Labs section writer hoặc Single-pass baseline. | Giữ | Giữ đường cơ sở để so sánh. |
| 157 | Request budget · Time limit · Token budget | Giới hạn 4–200 yêu cầu, 1–120 phút và 10.000–2.000.000 token. | Giữ | Giữ giới hạn riêng của phép đo. |
| 158 | Selected model · Allow live model requests | Hiện nhà cung cấp và model đã chọn, yêu cầu đồng ý dùng model thật. | Giữ | Giữ hiển thị, đây không phải bộ chọn model tại trang này. |
| 159 | Run benchmark | Chạy các ca đã chọn theo thiết lập. | Giữ | Giữ tránh lẫn với Start nghiên cứu. |
| 160 | Stop | Yêu cầu dừng và chờ lần gọi hiện tại kết thúc. | Giữ | Giữ trạng thái dừng một phần. |
| 161 | Open last run folder | Mở thư mục kết quả gần nhất khi có đường dẫn. | Giữ | Giữ. |
| 162 | Saved benchmark folder · Inspect saved benchmark… | Nạp kết quả đã lưu và xem bảng đo. | Giữ | Giữ kiểm tra offline, không tự chạy lại. |
