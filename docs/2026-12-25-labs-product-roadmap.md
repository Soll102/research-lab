# Research Lab — Lộ trình từ dự án nghiên cứu đến agent tự chủ có giới hạn

**Đề xuất ngày 25/12/2026** · Nền ứng dụng `da28d37` · Phạm vi Labs trên desktop · Chưa phải lịch phát hành

## 1. Sản phẩm cần đạt

Một nhà nghiên cứu mở lại dự án sau một tuần, thấy câu hỏi đang giải quyết, các nguồn đã chọn, bản thảo hiện hành và những nhận định còn thiếu căn cứ. Họ có thể yêu cầu AI kiểm tra một câu, sửa một đoạn hoặc tiếp tục một chuỗi công việc đã duyệt. Sau mỗi lần chạy, họ biết nội dung nào thay đổi, dựa trên nguồn nào và đã dùng bao nhiêu ngân sách.

**Quyết định sản phẩm** là dùng chung một dự án, một kho bằng chứng và một lịch sử phiên bản cho bốn năng lực.

| Năng lực | Người dùng muốn làm gì? | Kết quả phải giữ được khi mở lại |
|---|---|---|
| AI Research Workspace | Tổ chức câu hỏi, nguồn, ghi chú, số liệu và các lần chạy | Biết nguồn nào thuộc dự án nào, bản nào đang dùng và bước nào còn dang dở |
| AI Research Reviewer | Kiểm tra bài có sẵn hoặc bài do Labs tạo | Danh sách vấn đề gắn đúng câu, nguồn, mức nghiêm trọng và quyết định của người duyệt |
| Scientific Writing Assistant | Viết và sửa có chọn lọc, giữ số liệu và trích dẫn | Bản đề xuất, so sánh thay đổi, lý do sửa và kết quả kiểm tra lại |
| Autonomous Research Agent | Giao mục tiêu, giới hạn và các bước được phép thực hiện | Kế hoạch, kết quả từng bước, chi phí, lý do dừng và điểm có thể tiếp tục |

**Bản thử nghiệm đầu tiên nên cho phép mang bài vào để review.** Người dùng nhận giá trị ngay cả khi chưa muốn giao cho AI viết bài. Các ca sửa sai do người dùng xác nhận sẽ giúp kiểm tra chất lượng của trợ lý viết và agent sau này. Chỉ dùng dữ liệu riêng để đánh giá khi có đồng ý riêng.

### Ba lối vào, một nơi xem kết quả

- **Tổng quan tài liệu** đi từ câu hỏi → sàng lọc nguồn → tổng hợp bằng chứng → bản thảo.
- **Viết từ kết quả có sẵn** đi từ dữ liệu → duyệt phép đo và phạm vi → viết → đối chiếu số liệu.
- **Review bài có sẵn** đi từ bản thảo và nguồn đi kèm → phát hiện vấn đề → đề xuất sửa → kiểm tra lại. Không bắt chạy tìm kiếm hay viết lại toàn văn.

### Luồng có thể thử từ mã nguồn ngày 26/12/2026

Từ thư mục dự án, chạy `python python-app/app.py` trong môi trường phát triển. F1 mở hướng dẫn của màn hình hiện tại. Các bước dưới đây dùng tệp cục bộ và không yêu cầu tài khoản AI.

1. **Tổng quan tài liệu**. Mở **Research plan → Draft related work**. Kiểm tra câu hỏi, thứ tự tài liệu và chọn **Local extracts**. Đọc kế hoạch ở **Preview plan**, sau đó chọn **Approve plan → Run**. Xem trích đoạn và vị trí trong **Evidence**, đọc bản nháp trong **Draft**. Nếu dừng giữa chừng, dùng **Saved** để mở lại. Chế độ **AI synthesis** cần quyền chia sẻ và một lần xác nhận riêng trước khi gửi.
2. **Đưa tổng quan vào bài**. Chọn **Propose in Writing** để so sánh phần Related Work của đúng dự án. Nếu chưa có bài, ứng dụng tạo dàn ý từ ghi chú. Chọn **Accept edit** để tạo phiên bản, hoặc **Reject** để giữ bản hiện tại. Bản gốc trên đĩa được giữ nguyên.
3. **Nghiên cứu có số liệu**. Tại **Experiment**, thêm tệp kết quả, lưu và xác minh dữ liệu. Duyệt các phép đo cần dùng. Trong **Analysis**, ghi lại nhận xét và giới hạn. Nếu chưa có dàn ý, chọn **Add approved table to notes** trước khi mở **Writing**. Nếu đã có bài, chọn **Compare approved table in Writing** và duyệt thay đổi. Khi số liệu thay đổi, xác minh và duyệt lại trong Materials trước khi cập nhật bảng.
4. **Đối chiếu và xuất**. Chọn **Recheck** trong Writing hoặc mở **Review & Export** của dự án. Đối chiếu phiên bản, vị trí nguồn và từng nhận định. **Export draft** lưu bản đang kiểm tra, **Export findings** lưu nhận xét riêng. Xuất tệp không cấp phép công bố.

Các luồng này có kiểm thử ngoại tuyến trong [nhật ký](WORKFLOW_PROGRESS.md). Nghiệm thu độc lập EVID-01, chất lượng phán định, chi phí dịch vụ thật và kiểm tra bản đóng gói vẫn được theo dõi riêng theo mục 6.

Cả ba dùng chung trang bản thảo và phần Review. Mức tự động được chọn khi giao việc. Người dùng có thể giữ toàn bộ quy trình ở chế độ thủ công.

## 2. Xuất phát điểm

| Đã có bằng chứng trên bản hiện tại | Phần còn thiếu |
|---|---|
| Hai workflow đã tạo bản thảo qua model miễn phí. Paper5 có 26/38 câu được model đánh giá có hỗ trợ, 6 chưa chắc, 6 thiếu nguồn. | Đó là kết quả một bài. Cần bộ nhãn do người đọc chấm để đo Reviewer và xử lý 12 câu còn vướng. |
| Có Saved runs, nhận diện workspace, sao lưu, khôi phục nhánh, cấp lại quyền và duyệt cuối cục bộ. | Cần liên kết nhiều lần chạy với một dự án, thư viện và lịch sử quyết định. Cần kiểm chứng toàn luồng từ EXE. |
| Có Claim evidence, kiểm tra số liệu, Original/Revised, Polish và xuất theo bản đang xem. | Cần đi từ câu sang nguồn trong trình soạn thảo, sửa từng đoạn, lưu nhiều phiên bản và vô hiệu hóa đánh giá cũ khi nội dung đổi. |
| Hai gói Windows đã mở đúng 250 hồ sơ và chuyển bản thảo. P95 danh sách đạt dưới 500 ms khi đo riêng, vượt 500 ms khi chạy cùng bộ kiểm thử. | Cần giữ giao diện phản hồi khi tải cao, kiểm tra nâng cấp, quay lui và các ca phát hành còn lại. |

Xem [nhật ký chung](WORKFLOW_PROGRESS.md) để đối chiếu từng lượt. [Kế hoạch kỹ thuật 23/12](2026-12-23-research-lab-plan.md) tiếp tục giữ các điều kiện M1–M6 và AT-01–10. [Bảng chức năng Labs](2026-12-24-labs-controls.md) giữ chi tiết từng nút. Các mốc R dưới đây dùng để tổ chức sản phẩm, không thay thế các điều kiện nghiệm thu kỹ thuật.

## 3. Thứ tự triển khai

**Quyết định ngày 26/12/2026.** Hoàn thành toàn bộ nội dung R0–R5 và kiểm thử từ mã nguồn trước khi dựng EXE. Trong thời gian phát triển, dùng `python-app/app.py` để chạy và trình diễn. Chuyển mọi kiểm tra bắt buộc trên EXE sang đợt nghiệm thu cuối. Ghi riêng những ca còn chờ bản đóng gói.

Ước lượng ban đầu cho một kỹ sư toàn thời gian, có người am hiểu nghiên cứu tham gia gán nhãn và dùng thử. Mỗi sprint kéo dài hai tuần. Tổng khoảng **10–13 sprint, tương đương 20–26 tuần** đến bản thử nghiệm có agent giới hạn. Ước lượng chưa gồm thời gian chờ người đánh giá, cấp hạ tầng hoặc ký bản phát hành. Hiệu chỉnh sau hai sprint đầu.

| Mốc | Thời lượng | Bản có thể trình diễn | Phụ thuộc chính |
|---|---:|---|---|
| R0 · Ổn định | 1–2 sprint | Dừng, đóng ứng dụng, mở lại đúng bước và giữ đúng chi phí | M1–M3, AT-01–10 |
| R1 · Workspace | 2 sprint | Chuyển giữa hai dự án, chọn nguồn, mở lại đúng bản và việc cần làm | R0, ARC-01, DATA-03 |
| R2 · Reviewer | 2 sprint | Nhập bài, bấm một câu để xem bằng chứng, lưu quyết định | R1, EVID-01 |
| R3 · Writing Assistant | 2 sprint | Sửa một đoạn, so sánh, chấp nhận hoặc hoàn tác, kiểm tra lại | R2, lịch sử phiên bản |
| R4 · Chạy lại có chọn lọc | 1–2 sprint | Thay một nguồn, thấy phần bị ảnh hưởng và chỉ chạy lại phần cần thiết | R3, RUN-04, ARC-02 |
| R5 · Autonomous Agent | 2–3 sprint | Giao một nhiệm vụ có giới hạn, dừng an toàn và xem toàn bộ quyết định | R4, kiểm tra quyền, ngân sách và phục hồi |

**Mốc trình diễn từ mã nguồn** sau R2 gồm Workspace và Reviewer. Sau R3, người dùng có thể hoàn thành vòng đọc → sửa → kiểm tra. Sau R5, kiểm tra chuỗi tác vụ của agent trước khi chuyển sang đóng gói.

## 4. Công việc và cách nghiệm thu

### R0 — Nền chạy ổn định

**Cập nhật 26/12/2026.** Chủ dự án đã hoàn tất đánh giá R0 và cho tiếp tục R1. Các điều kiện phát hành và kết quả kiểm tra từng bản được theo dõi riêng trong [nhật ký](WORKFLOW_PROGRESS.md).

- [ ] Chạy từ mã nguồn trên hồ sơ sạch với dữ liệu tổng hợp cho cả hai workflow. Thử API miễn phí riêng với trần request, token và thời gian. Ghi nhận khi nhà cung cấp không sẵn sàng.
- [ ] Đưa phần đọc danh sách tốn thời gian ra khỏi luồng giao diện. Hủy tác vụ cũ khi chuyển workspace. Xác minh lại hồ sơ khi Open và Resume.
- [ ] Mô phỏng lỗi ghi chỉ mục, hết dung lượng, đóng đột ngột và quay lui. Dọn tệp tạm chỉ khi xác định được nguồn tạo và không còn tham chiếu.
- [ ] Ghi lại hành vi Start, Stop, Approve, Resume và Finalize trước khi tách điều phối khỏi Qt.

**Qua mốc khi** mở được hồ sơ 1, 101 và 250, không đọc nội dung đính kèm trước khi cần, không lẫn dữ liệu khi chuyển nhanh A → B. Đo 50 lần trên cùng máy và cùng 250 hồ sơ, báo riêng p95 lúc rảnh và khi chạy cùng tải kiểm thử. Mục tiêu mỗi chế độ ≤ 500 ms. Đóng rồi mở lại không lặp bước hợp lệ, không mất số chi phí đã xác nhận. Kiểm tra và ghi trạng thái từng AT-01–10, giữ các điều kiện chặn phát hành đang áp dụng.

### R1 — AI Research Workspace

- [ ] Đặt **Projects**, **Library** và **Saved runs** ở vị trí dễ thấy. Mỗi dự án hiển thị câu hỏi, việc tiếp theo, bản hiện hành, ngân sách và số vấn đề đang mở.
- [ ] Gắn lần chạy với dự án. Giữ lịch sử cũ ở chế độ đọc khi chưa xác minh được danh tính. Cho người dùng chủ động nhập hoặc tạo nhánh.
- [ ] Bản đầu nhận Markdown, văn bản, BibTeX, DOI và bảng số liệu theo luồng hiện có. Với PDF có lớp chữ, thử trích trang và vị trí. Nếu không xác định được trang, hiển thị giới hạn. Hoãn OCR.
- [ ] Chống trùng theo mã định danh và dấu vân tay nội dung. Hai phiên bản một công bố phải còn truy được riêng. Phân biệt quyền lưu cục bộ với quyền gửi cho từng bên nhận.
- [ ] Tách điều phối thành phần không phụ thuộc Qt theo ARC-01. Chỉ mục tìm kiếm phải dựng lại được từ hồ sơ gốc.
- [x] Thêm **Find papers** trong dự án. Từ câu hỏi đã lưu, lập truy vấn, tìm trên các chỉ mục đã chọn, xếp hạng và đưa các bài được đánh dấu vào Materials. Xem [phạm vi tìm kiếm tự động](#idea-discovery).

**Qua mốc khi** chuyển A → B → A, đóng và mở lại vẫn đúng bản đã lưu, nguồn, ghi chú và quyền. Cùng một tên tệp ở hai dự án không gây lẫn dữ liệu. Xóa chỉ mục thử nghiệm rồi dựng lại vẫn tìm được mọi hồ sơ. Khôi phục sang nơi khác không tự cấp quyền gửi.

#### Phạm vi bản đầu của Projects

Đây là thiết kế cho R1. Tiếp tục đọc tệp dự án schema 1 và dùng trình chỉnh sửa Research materials hiện có. Trong bản đầu, mỗi dự án chọn tối đa 8 tài liệu cho một lần chạy theo giới hạn của `validate_project`. Thư viện có thể liệt kê nhiều nguồn hơn. Chọn nguồn chưa cấp quyền gửi.

```text
Labs → Projects → Tổng quan dự án
                   ├─ Library → Xem phiên bản → Chọn nguồn → Research materials
                   ├─ Saved runs → Open → Bản thảo → Review
                   └─ Việc tiếp theo → Setup / Duyệt / Resume / Xem vấn đề
```

| Màn hình | Nội dung và hành động chính | Khi chưa đủ dữ liệu |
|---|---|---|
| Projects | Mở hoặc tạo dự án trong workspace hiện tại. Hiển thị câu hỏi và bản được chọn gần nhất. | Cho chọn tệp dự án. Nếu hai tệp cùng mã, yêu cầu phân biệt trước khi nhập lịch sử. |
| Tổng quan | Hiển thị phiên bản đang xem, trạng thái chạy, trạng thái duyệt, số vấn đề còn mở và ngân sách. Ưu tiên cổng đang chờ, sau đó đến bước có thể tiếp tục hoặc vấn đề cần xem. | Ghi rõ phần chi phí chưa xác nhận. Nếu có nhiều run đang dở, cho chọn run. Không tự gửi yêu cầu. |
| Library | So sánh phiên bản nguồn, vai trò, nơi lưu và quyền theo bên nhận. Xem đoạn trích hoặc ô dữ liệu trước khi chọn. | Tệp thiếu hoặc đã đổi thì đánh dấu liên kết cần kiểm tra. Cho chọn lại và duyệt phần bị ảnh hưởng. |
| Saved runs | Lọc theo dự án đã xác minh. Mở đúng bản đã lưu. Kiểm tra lại liên kết và điều kiện tiếp tục khi bấm Resume. | Tách hồ sơ cũ chưa liên kết vào nhóm chỉ đọc. Cho nhập hoặc tạo nhánh có xác nhận. |

**Quy tắc liên kết và phục hồi**

1. Dùng cặp `workspace_id` và `project_id` để tìm dự án, đối chiếu bản dự án đã đóng băng trong run. Tên tệp hay tên thư mục trùng nhau không đủ căn cứ để nối. Chỉ mục chỉ phục vụ tra cứu. Xóa chỉ mục phải dựng lại được từ tệp dự án, hồ sơ chạy và biên nhận.
2. Mỗi nguồn có mã nội bộ trong dự án và dấu vân tay nội dung cho từng phiên bản. DOI chỉ giúp nhóm các bản của cùng công bố. Nếu nội dung thay đổi, giữ liên kết cũ với bản gốc. Nếu thiếu bản gốc, báo chưa xác minh. Không tự chuyển trích dẫn sang bản mới.
3. Lưu vị trí câu theo phiên bản bản thảo và khoảng ký tự. Liên kết từng trích dẫn với phiên bản nguồn và khoảng ký tự, hoặc bảng, hàng, cột và đơn vị. Chỉ đổi sang chỉ số UTF-16 khi tô sáng trên Qt. Thiếu vị trí và có nhiều câu trùng thì yêu cầu chọn lại.
4. Ghi chú và quyết định duyệt bám theo phiên bản. Kiểm tra lại quyền theo nguồn, phiên bản và bên nhận ngay trước mỗi lần gửi. Đổi workspace phải hủy tải cũ, xóa bộ lọc cũ và chỉ nhận kết quả của workspace đang mở. Khi khôi phục sang nơi khác, yêu cầu cấp lại quyền.

### R2 — AI Research Reviewer

- [ ] Thêm **Review existing manuscript**. Bắt đầu với Markdown hoặc văn bản và danh mục nguồn. PDF ở chế độ đọc khi trích xuất tin cậy. Thiếu nguồn vẫn cho xem lỗi cục bộ và ghi rõ phần chưa thể đánh giá.
- [ ] **Check locally** kiểm tra trích dẫn, bảng, đơn vị, số liệu và phép tính có thể xác minh. **Review with AI** đánh giá lập luận, phương pháp, bằng chứng và khả năng tái lập theo phạm vi đã duyệt.
- [ ] **Evidence Inspector** mở từ câu tới đoạn nguồn hoặc hàng số liệu, hiển thị phạm vi tóm tắt/toàn văn, vị trí, đơn vị và lý do. Tách việc tìm được đoạn nguồn khỏi kết luận đoạn đó có ủng hộ nhận định hay không.
- [ ] Phân loại nhận định thành được hỗ trợ, mâu thuẫn, chưa chắc, chưa có nguồn hoặc chưa kiểm tra. Đánh dấu riêng khi đánh giá hết hiệu lực do đổi bản. Cho phép xác nhận vấn đề, bác bỏ có lý do hoặc yêu cầu sửa.
- [ ] Xuất báo cáo review chứa mức độ nghiêm trọng, vị trí, nguồn, đề xuất và quyết định. Đánh giá của model và người dùng được lưu riêng.

**Qua mốc khi** đạt EVID-01 trên ít nhất 30 ca gán nhãn tay, trong đó có câu trùng, Unicode, nhiều nguồn, sai đơn vị và đổi phiên bản. Mọi ca xác định được phải mở đúng vị trí. Mọi ca hết hiệu lực phải được báo rõ. Trên 10 tác vụ có đảo thứ tự, mục tiêu giảm ít nhất 30% thời gian trung vị tìm bằng chứng. Báo số người thử và tách riêng độ chính xác phán định. Kiểm tra cục bộ không phát sinh yêu cầu model.

### R3 — Scientific Writing Assistant

- [ ] Cho chọn câu hoặc đoạn rồi dùng **Edit manually**, **Suggest revision**, **Compare**, **Accept**, **Reject**, **Undo**. Giữ chế độ đọc nhanh cho bài dài, chỉ mở trình sửa ở phần được chọn.
- [ ] Hỗ trợ viết theo dàn ý, rút gọn, làm rõ giới hạn và đáp lại nhận xét. Mỗi đề xuất trỏ về vấn đề, phiên bản đầu vào và tập nguồn được phép.
- [ ] Hiển thị riêng thay đổi về số, đơn vị, bảng, công thức, trích dẫn và mức độ khẳng định. Khóa dữ liệu đã duyệt. Nếu cần đổi phép đo, quay lại bước duyệt dữ liệu.
- [ ] Chấp nhận tạo phiên bản mới. Bác bỏ giữ nguyên bản gốc. Hoàn tác tạo mốc có thể truy lại. Giữ nhận xét bất lợi trong lịch sử và đánh dấu phần cần đánh giá lại.
- [ ] Xuất Markdown, PDF, LaTeX và danh mục trích dẫn từ đúng phiên bản. Chỉ bật định dạng được hỗ trợ và cho biết lý do khi bị khóa.

**Qua mốc khi** sửa một đoạn Results, các đoạn ngoài phạm vi giữ nguyên, bảng và phép tính vẫn khớp. Đề xuất dựa trên bản cũ bị chặn nếu người dùng vừa sửa cùng đoạn. Mở lại sau khi đóng ứng dụng vẫn so sánh, hoàn tác và xuất đúng bản. Bản sửa không thừa hưởng trạng thái duyệt toàn bài.

### R4 — Chạy lại có chọn lọc và kiểm soát chi phí

- [ ] Trước khi chạy, hiển thị bước giữ lại, bước làm lại, dữ liệu sẽ gửi, người nhận, quyền còn thiếu, giới hạn còn lại và chi phí ước tính nếu có căn cứ.
- [ ] Dùng lại cơ chế `retry_from` trong [crew_state.py](../python-app/core/crew_state.py). Mở từ reviewer và writer trước. Chỉ tái sử dụng kết quả khi đúng phiên bản đầu vào, cấu hình, đồ thị và biên nhận.
- [ ] Tách phần gửi model theo ARC-02. Mọi lần thử lại đều kiểm tra quyền và giữ hạn mức trước khi gửi. Nếu model miễn phí không khả dụng, cho chờ hoặc đổi sang model miễn phí đã được duyệt.
- [ ] Lưu số lần gửi thực tế, phần ngân sách giữ trước, token đã biết và phần chưa biết. Tổng chi phí được tính lũy kế qua các lần tiếp tục.

| Thay đổi | Có thể giữ | Phải kiểm tra lại |
|---|---|---|
| Sửa diễn đạt một đoạn | Nguồn, phép đo, các đoạn không đổi | Nhận định và trích dẫn của đoạn sửa, mức duyệt toàn bài |
| Đổi giá trị hoặc đơn vị | Tài liệu không phụ thuộc phép đo | Duyệt dữ liệu, phép tính, bảng, biểu đồ và mọi kết luận phụ thuộc |
| Thay hoặc rút một nguồn | Các nguồn khác còn hợp lệ | Câu dùng nguồn cũ, tổng hợp liên quan và danh mục trích dẫn |
| Chỉ yêu cầu review lại | Toàn văn đã chọn | Nhận xét và quyết định của lần đánh giá mới |
| Đổi bên nhận hoặc thu hồi quyền | Bản cục bộ đã lưu | Dừng gửi, xác nhận lại phạm vi trước lần gửi tiếp theo |

**Qua mốc khi** cùng một đầu vào, review lại không viết lại bài, sửa đoạn không gọi lại tìm kiếm nếu nguồn hợp lệ. Đo chênh lệch request thực tế với chạy lại toàn bộ. Không đặt lại quota, không gửi khi quyền đã mất, không dùng đánh giá cũ cho bản mới. Khi không xác định được phụ thuộc, báo rõ và đề nghị mở rộng phạm vi để người dùng chọn.

### R5 — Autonomous Research Agent

Bắt đầu bằng một nhiệm vụ hẹp có thể kiểm chứng. Ví dụ, người dùng giao tổng hợp tối đa 10 nguồn đã chọn về một câu hỏi, lập bảng kết quả đồng thuận và mâu thuẫn, viết phần Related Work, rồi dừng ở Review. Không mở tìm kiếm bên ngoài trong lần thử này.

<a id="idea-discovery"></a>

#### Nhánh R1 và R5 · Tự tìm tài liệu từ Idea

**Bổ sung ngày 26/12/2026.** Bản đầu chạy độc lập với kế hoạch tổng hợp nguồn của Agent pilot và quy trình viết bài có tìm web. [Bộ tìm bài](../python-app/core/idea_search.py) dùng quy tắc từ khóa tại máy. [Hộp tìm bài](../python-app/core/idea_search_ui.py) cho phép sửa và duyệt truy vấn trước khi gửi.

1. Mở dự án → **Idea → Find papers**. Người dùng có thể sửa tối đa ba truy vấn và chọn OpenAlex, Crossref hoặc cả hai. Mở màn hình chỉ lập kế hoạch cục bộ.
2. **Approve & search** cho phép gửi các truy vấn hiển thị. Mỗi cặp truy vấn và chỉ mục chiếm tối đa một lượt GET, tối đa sáu lượt, ngân sách xử lý 90 giây. Khi đã đủ mười bài sau một vòng tìm, bỏ các vòng còn lại. Không gọi model, gửi kèm tệp hay tự mở liên kết.
3. Lưu truy vấn, trạng thái từng bước và danh sách rút gọn tại `.labs-search/` trong workspace. **Stop** yêu cầu dừng. Mở lại cùng câu hỏi và **Resume remaining** để tiếp tục phần chưa thử. Không gửi lại bước đã đặt chỗ mà chưa biết kết quả. **New search** cần xác nhận và thay lịch sử tìm hiện tại.
4. Đối chiếu tiêu đề, năm, nguồn, liên kết và phần tóm tắt nếu có. **Metadata only** chỉ có thông tin thư mục. **Add to Materials** tạo một tệp tham khảo cho các bài được chọn. Người dùng lưu, xác thực đầu vào và quyết định quyền gửi riêng.

**Tình trạng** Đã kiểm tra ngoại tuyến với phản hồi HTTP tổng hợp. Cần đo độ liên quan với câu hỏi tiếng Việt và tiếng Anh trên nguồn thực, thử dịch vụ giới hạn truy cập và đánh giá độc lập trước khi mở rộng. Kết quả tìm thấy chưa phải bằng chứng đã được người đọc xác minh.

#### Các chế độ và điều kiện nghiệm thu agent

| Chế độ | Agent được làm | Điểm dừng |
|---|---|---|
| Thủ công | Kiểm tra cục bộ, hiển thị kế hoạch | Người dùng gọi từng thao tác |
| Có trợ giúp | Đề xuất sửa hoặc đánh giá phần đã chọn | Trước khi áp dụng đề xuất |
| Bán tự động | Thực hiện chuỗi bước trong phạm vi được cấp | Bốn bước duyệt hiện có, hoặc sớm hơn khi có lỗi, thay đổi quyền hay thiếu ngân sách |
| Tự chủ có giới hạn | Tự chọn thứ tự các tác vụ được phép, thử lại có giới hạn và tạo bản nháp riêng | Khi đạt mục tiêu, cần quyết định của người dùng, hết hạn mức hoặc hết khả năng tiến triển |

- [ ] **Plan** chuyển mục tiêu thành các bước có đầu vào, đầu ra, công cụ được phép, điều kiện hoàn tất và lý do phải dừng. Người dùng xem và chỉnh trước khi cho chạy.
- [ ] **Run** dùng bộ điều phối chung. Giới hạn số nguồn, lượt gửi, token, thời gian làm việc, số lần thử lại và số vòng sửa. Không nhận lệnh thay đổi quyền từ tài liệu tải về.
- [ ] **Observe** hiển thị bước đang chạy, nguồn đã dùng, phần chưa chắc, chi phí và nút Pause/Stop. Hết thời gian chờ duyệt thì lưu trạng thái chờ.
- [ ] **Recover** tiếp tục từ bước hợp lệ cuối sau khi kiểm tra lại phiên bản, quyền và ngân sách. Khi chưa biết yêu cầu trước đã được xử lý hay chưa, không tự gửi trùng.
- [ ] **Review** giao bản nháp riêng, bảng bằng chứng, thay đổi, chi phí và câu hỏi còn mở. Người dùng quyết định nhập thay đổi vào bản chính.

**Mặc định đề xuất cho pilot** là tối đa 10 nguồn, 20 lượt gửi tính cả retry, 30 phút xử lý, 2 vòng sửa và 1 lần thử lại mỗi bước. Bắt buộc đặt trần token trước khi chạy. Những số này dùng để thử một nhiệm vụ hẹp và cần hiệu chỉnh theo dữ liệu thực tế. Không áp ngược cho workflow viết cả bài.

**Luôn cần người dùng quyết định** khi mở rộng phạm vi, gửi thêm dữ liệu riêng, đổi bên nhận, tăng ngân sách, chạy thí nghiệm cách ly hoặc duyệt bản cuối. Không tự chuyển sang dịch vụ tính phí, chạy mã trực tiếp trên máy hay tự công bố. Quyền chạy tự động không bỏ qua các cổng duyệt đang có.

**Qua mốc khi** thử cả thành công, mất mạng, hết quota, thu hồi quyền, nguồn thay đổi, hết thời gian, dừng giữa bước và khởi động lại. Mỗi ca phải có đúng lý do dừng, không gửi ngoài phạm vi, không nhân đôi bước đã hoàn tất và giữ bản gốc.

### Đợt cuối · Đóng gói và nghiệm thu Windows

- [ ] Sau khi hoàn tất R0–R5, chạy thủ công [quy trình Windows](../python-app/BUILD_WINDOWS.md) với `roadmap_complete` được xác nhận. Kiểm tra manifest, khởi động và đóng ứng dụng trên từng dạng gói.
- [ ] Chạy lại cả hai workflow và ma trận AT-01–10 trên EXE với hồ sơ sạch. Đo Saved runs, kiểm tra phục hồi và quay lui.
- [ ] Chạy riêng ít nhất một nhiệm vụ với model miễn phí thật từ EXE trên dữ liệu tổng hợp trong ngân sách được duyệt. Nếu chưa có lượt thật hợp lệ, giữ trạng thái thử nghiệm.

## 5. Kiến trúc triển khai

Giữ Python, PySide6 và đồ thị hiện có. Tách dần logic khỏi giao diện theo từng lệnh đã có kiểm thử. Không đổi đồng thời thuật toán, định dạng lưu và UI trong một lần tái cấu trúc.

| Phần | Nơi bắt đầu trong mã hiện tại | Hướng phát triển |
|---|---|---|
| Dự án và phiên bản | [research_project.py](../python-app/core/research_project.py), [workspace_branch.py](../python-app/core/workspace_branch.py), [run_history.py](../python-app/core/run_history.py) | Tách danh tính dự án khỏi đường dẫn. Tệp gốc và biên nhận là căn cứ phục hồi. Chỉ cân nhắc SQLite sau khi đo nút thắt. |
| Bằng chứng và review | [crew_evidence.py](../python-app/core/crew_evidence.py), [manuscript_contract.py](../python-app/core/manuscript_contract.py), [research_reviews.py](../python-app/core/research_reviews.py) | Gắn nhận định với phiên bản bài, vị trí, nguồn và phiên bản nguồn. Tách phán định AI khỏi quyết định của người duyệt. |
| Sửa và xuất | [crew_revision.py](../python-app/core/crew_revision.py), [crew_polish.py](../python-app/core/crew_polish.py), [research_export.py](../python-app/core/research_export.py) | Lưu đề xuất sửa riêng, kiểm tra phạm vi trước khi áp dụng, xuất từ bản đã chọn. |
| Điều phối | [labs_presenter.py](../python-app/core/labs_presenter.py), [workers.py](../python-app/core/workers.py), [crew_graph.py](../python-app/core/crew_graph.py) | Đưa lệnh chạy vào `RunCoordinator` độc lập Qt. Worker chuyển sự kiện về giao diện. |
| Quyền và ngân sách | [run_spec.py](../python-app/core/run_spec.py), [run_budget.py](../python-app/core/run_budget.py), [research_sharing.py](../python-app/core/research_sharing.py) | Kiểm tra ngay trước mỗi lần gửi. Dùng chung một đường gọi model và một sổ chi phí cho cả bốn năng lực. |

### Dữ liệu dùng chung

Một dự án có nhiều nguồn, bản thảo và lần chạy. Mỗi đề xuất sửa gắn với một phiên bản đầu vào. Mỗi đánh giá gắn với đúng phiên bản bản thảo và nguồn. Tối thiểu cần truy được chuỗi sau.

```text
Dự án → Phiên bản bản thảo → Nhận định → Đoạn nguồn hoặc phép đo
                          ↘ Nhận xét → Đề xuất sửa → Quyết định → Phiên bản mới
Lần chạy → Lần thử → Bước → Biên nhận quyền và chi phí
```

Dự án cũ chưa thể xác minh được mở chỉ đọc. Tạo bản sao trước khi đổi định dạng lưu. Kiểm tra đọc lại bằng bản trước hoặc chuyển sang chỉ đọc có giải thích. Phải chứng minh khôi phục được trước khi cho nâng cấp dữ liệu thật.

## 6. Đo chất lượng và quyết định phát hành

| Câu hỏi | Cách đo | Điều kiện đề xuất |
|---|---|---|
| Reviewer có dẫn đúng bằng chứng? | Bộ EVID-01 tối thiểu 30 ca, có ca không xác định được | 100% vị trí xác minh được mở đúng, 0 trường hợp hết hiệu lực bị coi là còn đúng |
| Reviewer có đánh giá đúng? | Bộ riêng ít nhất 100 nhận định được người am hiểu gán nhãn, có ví dụ trái chiều, tách bài dùng để chỉnh prompt khỏi bài nghiệm thu | Mục tiêu pilot ≥ 95% độ chính xác trong các câu được gắn nhãn có hỗ trợ, ≥ 90% khả năng phát hiện mâu thuẫn. Báo tử số, mẫu số, số ca bỏ qua và phân bố nhãn. Thiếu mẫu thì chưa kết luận. |
| Trợ lý viết có giữ nguyên dữ liệu? | So sánh bản trước và sau bằng kiểm tra cục bộ và đọc tay | 0 thay đổi ngoài phạm vi ở ca chuẩn, 0 số liệu mới thiếu căn cứ được tự chấp nhận |
| Agent có tiết kiệm và dừng đúng? | So cùng đầu vào, model và giới hạn giữa chạy lại chọn lọc và chạy từ đầu. Ghi cả retry, timeout và usage thiếu. | Không vượt trần, không gửi sau thu hồi, không tái chạy bước hợp lệ. Báo số lượt và token tiết kiệm thực đo. |
| Người dùng có hoàn thành công việc? | Đo thời gian tìm bằng chứng, sửa một câu và mở lại bản đúng sau khi đóng ứng dụng | Giảm trung vị thời gian tìm bằng chứng ≥ 30% trên 10 tác vụ đối chiếu. Báo số người tham gia và lỗi còn lại. |

**Quy tắc báo cáo** tách trạng thái thực thi, trạng thái kiểm chứng và quyết định công bố. Một lượt chạy xong có thể tạo bản thảo chưa đạt. Không lấy model tự chấm làm bằng chứng duy nhất cho chất lượng.

**Mỗi mốc** chạy hồi quy ngoại tuyến và kiểm tra giao diện bị ảnh hưởng. Khi thay đổi đường gọi model, chạy thêm lượt thật có kiểm soát với API miễn phí. Ghi phiên bản, kết quả, số lũy kế, phần chưa đạt và bước tiếp theo vào [nhật ký chung](WORKFLOW_PROGRESS.md). Không đưa khóa, prompt riêng hoặc dữ liệu gốc vào Git. Commit bằng tiếng Anh sau mỗi bản sửa và mỗi mốc.

### Mười ca tham chiếu đầu tiên của EVID-01

[Bộ kiểm thử](../python-app/tests/test_labs_evidence_reference.py) dùng [hai dự án tổng hợp](../python-app/tests/labs_sprint_fixtures.py) và những biến thể kiểm soát được. Đây là đáp án dự kiến cho hành vi phần mềm. Các phán định đầu vào được dựng sẵn. Chỉ tính vào bộ 30 ca gán nhãn tay sau khi có người đối chiếu câu, nguồn, vị trí và phán định độc lập.

| Ca | Tình huống | Đáp án dự kiến |
|---|---|---|
| 01 | Câu lặp sau ký tự Unicode ngoài BMP | Tô sáng lần thứ hai, đúng dòng và độ dài trên Qt. |
| 02 | Hồ sơ cũ chỉ có nội dung câu trùng | Chưa xác định vị trí, không nhảy về câu đầu. |
| 03 | Giá trị và đơn vị khớp | Trỏ đúng cụm số và đơn vị trong đúng phiên bản nguồn. |
| 04 | Số giống nhau, đơn vị khác | Chưa đủ căn cứ dù model đánh dấu ủng hộ. |
| 05 | Hai tài liệu cùng dẫn cho một câu | Mở đúng hai đoạn, không lấy phần văn bản bên ngoài. |
| 06 | Mã nguồn trùng trong cùng hồ sơ | Chưa xác minh, không hiển thị trích dẫn tùy ý. |
| 07 | Nguồn bị thay nhưng đoạn trích còn nguyên | Thu hồi xác nhận, ẩn trích dẫn và tổng điểm cũ. |
| 08 | Bản thảo đã sửa | Yêu cầu đánh giá đúng bản, không kế thừa kết quả trước. |
| 09 | Không có nguồn đủ điều kiện | Ghi thiếu bằng chứng và còn chờ đánh giá. |
| 10 | Trích dẫn nguyên văn phản bác nhận định | Giữ trạng thái mâu thuẫn và hiển thị đoạn phản bác. |

## 7. Sprint đầu tiên

Xem [bảng đối chiếu AT-01–10 trong nhật ký chung](WORKFLOW_PROGRESS.md#r0-acceptance) để biết bằng chứng hiện có và những ca cần chạy. Cập nhật trạng thái ở đó để tránh hai bản báo cáo khác nhau.

| Thứ tự | Việc làm | Đầu ra có thể kiểm tra |
|---|---|---|
| 1 | Đối chiếu M1–M3 và AT-01–10 với bằng chứng hiện có | Bảng từng ca đạt, chưa đạt hoặc chưa thử, gắn phiên bản và lý do |
| 2 | Tạo hai dự án mẫu có tên tệp trùng, một bài có câu lặp, một bài có số đúng nhưng sai đơn vị | Dữ liệu tổng hợp dùng lại cho Workspace, Reviewer và Writing |
| 3 | Xử lý Saved runs khi máy bận, kiểm tra đổi workspace và phản hồi muộn | So sánh trước/sau trên 250 hồ sơ. Không hiển thị dữ liệu của dự án trước. |
| 4 | Chạy từ mã nguồn, dừng ở mốc duyệt, đóng, mở lại và tiếp tục cả hai workflow | Biên nhận lũy kế đúng, không gửi lại bước hợp lệ. Ghi riêng ca lỗi chỉ mục. |
| 5 | Đóng khung chức năng và dữ liệu của R1, bắt đầu gán nhãn EVID-01 | Sơ đồ màn hình dự án, quy tắc liên kết nguồn và 10 ca mẫu đầu tiên có đáp án |

Nếu hết sprint mà R0 chưa đạt, mang các lỗi chặn sang sprint tiếp theo. Không nâng mức tự động chỉ vì đã qua ngày dự kiến.

## 8. Những phần chủ động hoãn

- Đồng bộ đám mây, cộng tác thời gian thực, tài khoản tổ chức và viết lại bằng web.
- OCR hàng loạt, cơ sở dữ liệu vector và định tuyến nhiều model trước khi có phép đo cho thấy cần thiết.
- Nhiều agent tranh luận, tự chạy thí nghiệm và tự nộp bài. Nếu thử nghiệm về sau, đánh giá riêng từng năng lực và giữ quyền phê duyệt cuối ở người dùng.

**Kịch bản demo cuối lộ trình** là nhập bài có một nhận định sai đơn vị, truy đến bảng nguồn, nhận đề xuất sửa, bác bỏ một đề xuất không phù hợp, chấp nhận bản đúng và kiểm tra lại. Sau đó giao agent tổng hợp các nguồn đã duyệt, dừng giữa chừng, mở lại và xem bản nháp cùng chi phí lũy kế. Bản gốc, lịch sử phản biện và quyết định của người dùng vẫn truy được.
