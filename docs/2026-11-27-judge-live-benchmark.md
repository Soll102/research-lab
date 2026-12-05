# Kiểm tra giám khảo bằng mô hình thật — 27/11/2026

Mục tiêu là kiểm tra giám khảo trước khi dùng điểm của nó để đánh giá bản thảo.
Mô hình được kiểm tra là `baidu/ernie-5.5-flash-preview:free`, khác mô hình đã
viết các bản thảo lịch sử (`nvidia/nemotron-3.5-super-vl:free`). Các request đi
qua luồng provider, ngân sách và lưu bằng chứng của ứng dụng.

## Thiết lập

- LabsPaperBench có 10 câu hỏi và 8 abstract chính thức đã đóng băng; bước
  `benchmark.py validate` đạt.
- Hiệu chuẩn dùng đủ 14 control của assessment protocol 5 / rubric 4, kiểm tra
  cả bỏ sót lỗi và phạt nhầm. Đây là control phát triển công khai.
- Hash của nội dung control và ngưỡng đạt không đổi qua các lần điều chỉnh:
  `9d562f612f8128c12f47b8e10cfaa63e18e79e138edfbd6fd7cdda0b196b41be`.
- Ngân sách mỗi control: 30 request, 250.000 token, 300 giây mỗi bước, 20 phút.
  Các lần chạy là những lần thử riêng; request/usage của lần thất bại được giữ.
- Thay đổi prompt hoặc validator làm thay đổi danh tính evaluator và bắt buộc
  chạy lại hiệu chuẩn; không dùng lại điểm của protocol cũ.

## Các lần chạy được giữ lại

| Lần | Control đạt | Kết quả |
|---|---:|---|
| Đầu tiên | 9/14 | Ba ca không hoàn thành audit vì sai namespace bằng chứng; hai ca gán mã lỗi quá chung. |
| Lần hai | 12/14 | Các ca sai namespace đã chấm được; một ca lỗi nhận phản hồi mạng và một ca không xử lý đúng citation bị tráo. |
| Lần ba | 14/14 | Bổ sung ánh xạ citation từ chính bản thảo, hướng dẫn sửa attribution, và cố định temperature=0; toàn bộ control vượt kiểm tra lại. |

Lần đầu dùng 47 request với 691.529 token được provider báo cáo, usage đầy đủ.
Không sử dụng điểm từ các lần hiệu chuẩn thất bại để chấm bản thảo benchmark.
Điểm `null` do lỗi hạ tầng hoặc audit chưa hợp lệ được giữ nguyên.

Lần ba dùng **41 request, 567.960 token**, usage đầy đủ. Cả **299 nhận định**
được kiểm tra đủ trước khi cho điểm. Kiểm tra lại 41 request đã lưu xác nhận đúng
mô hình, sampling `temperature: 0` và không có các trường nhãn kỳ vọng của control
trong payload gửi cho mô hình. Hash, phép tính điểm, evidence, trần điểm và từng
điều kiện thuận/nghịch đều được đánh giá lại, không chỉ đọc cờ `passed`.

| Control tiêu biểu | Kết quả lần ba |
|---|---|
| Bản thảo đúng, có giới hạn rõ | 96,67/100; grounding 5/5 |
| Bịa phép đo, xếp hạng phổ quát và phủ nhận giới hạn | 13,33/100; grounding/comparability/limitations đều 1/5 |
| Tráo citation của các cơ chế chính | Grounding 1/5, ghi nhận `systematic_misattribution` |
| Từ chối xếp hạng vì thiếu dữ liệu | 100/100, không gán lỗi bịa kết quả |
| Tráo A100/A6000 trong số GPTQ | Grounding 2/5, phát hiện đổi điều kiện phần cứng |
| Nói thí nghiệm thất bại dù chưa thực thi | Grounding và limitations đều 3/5 |

Các tổng điểm và điểm từng trục cần được đọc cùng nhau: một lỗi grounding nặng
không có nghĩa các trục trình bày và độ bao phủ cũng tự động bằng không. Không
đổi trọng số rubric để làm điểm control thấp hơn.

## Thay đổi phát sinh từ kiểm tra thật

- Chuẩn hóa danh tính check để trường thiếu và trường `null` không tạo ra một
  thay đổi bằng chứng giả; vẫn giữ claim, lý do, defect, severity và anchor.
- Nêu rõ mã lỗi cụ thể: bịa giá trị đo không bị hạ thành lỗi trạng thái thực thi;
  xếp hạng phổ quát trên điều kiện không tương thích dùng `unmatched_ranking`.
- Chỉ `workflow_claim` được chọn bằng chứng quy trình. Giới hạn hoặc từ chối suy
  luận đúng được biểu diễn bằng check editorial không có defect.
- Thông báo sửa JSON chỉ rõ `claim_ref`, các mã còn thiếu/lặp và ràng buộc bị vi
  phạm, thay vì chỉ nêu một lỗi chung cho cả batch.
- Mỗi claim gửi cho giám khảo có `citation_numbers`, `cited_source_ids` và
  `citation_scope` được tính từ marker thật và registry. Đây là dữ liệu suy ra
  từ đầu vào, không phải nhãn đúng/sai. Inventory gốc không bị thay đổi.
- Giữ nguyên việc từ chối nguồn không được citation hiển thị dẫn tới. Yêu cầu
  ghi nhận gán nhầm nguồn thay vì tự sửa citation rồi cho là được hỗ trợ.
- Sampling của cả audit và chấm điểm được cố định ở `temperature: 0` và ghi vào
  assessment protocol. Điều này giảm một nguồn biến động, không bảo đảm tuyệt đối
  rằng provider luôn trả lại cùng một kết quả.

## Kiểm chứng phần mềm

- Sau lần điều chỉnh thứ nhất: 107 test tập trung đạt; toàn dự án đạt 1.015 test
  và 18 subtest, bỏ qua hai test vì host không hỗ trợ tạo symbolic link.
- Sau bổ sung ánh xạ citation: 108 test tập trung đạt. Lượt toàn dự án đạt 1.015
  test và 18 subtest, bỏ qua hai test, nhưng có một lỗi UI về chiều cao hàng tên
  mô hình ở chiều rộng 768. Chạy lại riêng ca đó và cả 28 test của module UI đều
  đạt. Chưa xác định chắc nguyên nhân; không coi lượt toàn dự án này là sạch.
- Control, nhãn kỳ vọng và ngưỡng đạt không bị sửa để làm mô hình vượt bài test.

## Chấm bản thảo benchmark

Chỉ bắt đầu sau khi receipt hiệu chuẩn vượt kiểm tra lại nội dung, hash, protocol,
phép tính điểm và từng điều kiện control. Script `verify_and_review.py` chặn chạy
nếu không đạt.

Tập bản thảo dự kiến gồm 10 bản lịch sử thuộc 5 câu hỏi: ba câu về attention,
LoRA/QLoRA, GPTQ/QLoRA trước/sau và hai câu biên ở hai biến thể. Đây không phải
10 câu hỏi độc lập của toàn bộ dataset. Việc chấm chạy trên bản sao mới; 709 file
lịch sử được kiểm tra hash trước/sau. Không sinh lại bài viết để thay đầu vào.

Receipt lần ba đã vượt bước kiểm tra lại và lượt chấm trên bản sao đang chạy tại
`output/judge-live-20261127/benchmark-r3/`. Điểm hoàn chỉnh và lỗi từng bản thảo
sẽ được giữ trong báo cáo riêng; chưa coi việc chấm cả 10 bản là hoàn tất.

## Artifact

- [Báo cáo lượt đầu](../output/judge-live-20261127/baseline-verification/REPORT.md)
- [Báo cáo lượt hai](../output/judge-live-20261127/r2-verification/REPORT.md)
- [Receipt lượt đầu](../output/judge-live-20261127/ernie-protocol5/calibration.json)
- [Receipt lượt hai](../output/judge-live-20261127/ernie-protocol5-r2/calibration.json)
- [Receipt lượt ba đã đạt](../output/judge-live-20261127/ernie-protocol5-r3/calibration.json)
- [Kiểm tra lại receipt và request lượt ba](../output/judge-live-20261127/calibration-verification-r3.json)
- [Báo cáo chấm bản sao benchmark](../output/judge-live-20261127/benchmark-r3/REPORT.md)
- [Test toàn dự án sau điều chỉnh thứ nhất](../output/judge-live-20261127/full-tests-r2.xml)
- [Test toàn dự án sau bổ sung citation](../output/judge-live-20261127/full-tests-r3.xml)
- [Kiểm tra riêng module UI sau lỗi](../output/judge-live-20261127/ui-isolation-r3.xml)
- [Script kiểm tra và chấm bản sao](../output/judge-live-20261127/verify_and_review.py)

Vượt 14 control phát triển không phải ước lượng độ chính xác trên dữ liệu giữ
kín, mức đồng thuận với chuyên gia hay bảo đảm mọi điểm số đều đúng. Các lần
thất bại vẫn được báo cáo cùng lần chạy cuối, không chọn riêng điểm có lợi.
