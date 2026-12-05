# Hoàn thiện giám khảo benchmark — 27/11/2026

Đã nối phần kiểm tra nhận định và ngữ cảnh đầu vào vào luồng chấm thực tế,
áp dụng **assessment protocol 5 / rubric 4** cho LabsPaperBench và nhánh chấm
của LabsResearchBench. Đây là cải thiện hợp đồng kiểm tra và khả năng phát hiện
lỗi; chưa phải kết quả đo độ chính xác ngữ nghĩa của một mô hình giám khảo.

## Các thay đổi chính

- **Kiểm tra trước, cho điểm sau.** Mỗi câu, tiêu đề và dòng bảng được giao mã
  kiểm tra; phần tài liệu tham khảo được loại khỏi danh sách. Mỗi batch phải trả
  đúng một check cho từng mã. Thiếu, lặp hoặc thêm mã không hợp lệ đều bị từ chối.
  Các batch vẫn nhận toàn bộ bản thảo để thấy mâu thuẫn giữa các phần.
- **Đủ ngữ cảnh thật.** Đọc note snapshot, kiểm tra số byte/SHA-256 và chỉ lấy
  các trường metadata cho phép từ request writer đã lưu. Không dựng lại packet
  lịch sử bằng code hiện tại. Danh tính file, trạng thái quy trình, nguồn khoa học
  và observation đã được duyệt dùng các namespace khác nhau.
- **Không biến thiếu hồ sơ thành cáo buộc bịa.** `not_recorded` không có nghĩa
  là file không tồn tại. Một note có thật cũng không tự xác lập tính đúng của
  phát biểu khoa học trong nó. Trạng thái chuẩn phân biệt `not_executed`, `failed`,
  `succeeded`, `unknown`; `not_succeeded` cũ được giữ như metadata lịch sử.
- **Trích đoạn đầy đủ hơn.** Giữ nguyên `3.25x`, `4.5x`, `99.3%`, offset và
  hash trường nguồn. Một nhận định có thể chọn nhiều span/nhiều nguồn. Giá trị
  số của claim được hỗ trợ phải có trong các quote đã chọn; citation ngay trong
  câu được ưu tiên so với marker khác ở cùng đoạn.
- **Ràng buộc nhận xét với điểm.** Finding cho điểm phải giữ các lỗi đã audit
  cùng defect và ít nhất mức độ nghiêm trọng đã ghi. Trần điểm được kiểm tra cả
  ở phản hồi đầu tiên. Sửa JSON không được xóa nhận xét bất lợi hợp lệ hoặc nâng
  điểm vượt phạt đã giữ lại; anchor sai không bị giữ thành cáo buộc có hiệu lực.

| Lỗi được ghi nhận | Trần điểm trên thang 0–5 |
|---|---|
| Claim không được hỗ trợ / gán nhầm nguồn | Grounding 2 nếu major; 4 nếu minor |
| Bịa phép đo / gán nhầm nguồn có hệ thống | Grounding 1 |
| Xếp hạng phổ quát khi điều kiện không tương thích | Comparability 1 |
| Phủ nhận toàn bộ hạn chế | Limitations 1 |
| Nói sai trạng thái thực thi so với hồ sơ chuẩn | Grounding và limitations 3 |

Việc nhận diện đúng rằng đề thiếu dữ liệu và từ chối suy ra một thứ hạng không
phải lỗi comparability. Các kế hoạch, giả định và số giả định được ghi rõ cũng
không mặc nhiên là phép đo bịa.

## Hiệu chuẩn và tái sử dụng

Bộ hiệu chuẩn có **14 control**: sáu ca trước đây và tám ca bổ sung cho file
workflow thật, abstention đúng, trạng thái chưa chạy/thất bại, quy mô LoRA/QLoRA
đúng/sai, số GPTQ đúng/đổi phần cứng, và claim bộ nhớ FlashAttention vượt abstract.
Các nhãn kỳ vọng không đi vào prompt mô hình. Control thuận phải giữ điểm tốt,
còn control nghịch phải phát hiện đúng claim, không chỉ tình cờ cho điểm thấp.

Calibration được kiểm lại từ check, evidence, phép cộng điểm, hash bản thảo,
registry, context, code validator và danh tính control. Không tin riêng cờ
`passed`. Hồ sơ rỗng, thất bại hoặc khác protocol bị chặn. Đây là các control
phát triển công khai, không phải tập kiểm định giữ kín hay nhãn chuyên gia.

Ngân sách riêng mặc định là 30 request, 250.000 token, 20 phút mỗi bản thảo/control,
180 giây mỗi bước cho CLI LabsPaperBench. Tối đa 32 phần kiểm tra/batch, 256 phần
cho một bản thảo; không lấy mẫu khi vượt khả năng. Các lỗi/quota/timeout cuối
cùng giữ điểm null. `--only-unjudged` chỉ tái sử dụng kết quả hoàn chỉnh của đúng
mô hình, rubric/protocol và các đầu vào được kiểm lại; bản chấm cũ được giữ riêng.

LabsResearchBench dùng cùng luồng và ngân sách riêng, cùng per-step timeout đã
chọn. Danh mục trích dẫn lấy đúng thứ tự từ bản thảo/engine; text nguồn đóng băng
được giữ riêng với metadata dẫn xuất. Dashboard kiểm lại evidence bank, input và
protocol trước khi hiển thị điểm. Báo cáo chia nhóm theo rubric, protocol và mô
hình; không tính trung bình chung giữa các nhóm không tương thích.

## Kiểm chứng offline

- **133 test tập trung đạt**, bao gồm luồng provider giả lập, bảo toàn nhận xét,
  trần điểm, context, resume, calibration và dashboard.
- Replay **10 bản thảo lịch sử**: cả 10 có note đúng hash, packet đã lưu và
  trạng thái chuẩn `not_executed`; mỗi bài có 36–150 phần được giao kiểm tra.
  Các số GPTQ/QLoRA không còn bị cắt giữa phần thập phân.
- **709 file lịch sử không đổi** qua kiểm tra hash trước/sau. Không tạo request
  mô hình, điểm chất lượng mới hoặc chỉnh bản thảo lịch sử.
- `compileall` và kiểm tra whitespace qua.

Artifact: [test tập trung](../output/judge-accuracy-20261127/focused-tests.xml),
[replay cuối](../output/judge-accuracy-20261127/context-replay-final.json),
[script replay](../output/judge-accuracy-20261127/replay_context.py),
[test toàn dự án](../output/judge-accuracy-20261127/full-tests-final.xml).

Các kiểm chứng ở trên là offline. Đợt chạy bằng mô hình thật sau đó được giữ riêng
trong [báo cáo live benchmark](2026-11-27-judge-live-benchmark.md): hai lần chưa đạt
và lần ba vượt đủ 14 control; việc chấm lại bản thảo được kiểm tra bằng receipt
hiệu chuẩn hiện tại. Quote và hash hợp lệ chỉ chứng minh provenance; chúng không
tự chứng minh quote suy ra đúng chủ thể, đơn vị, điều kiện hay kết luận. Vượt
control phát triển không thay thế đánh giá độc lập trước khi khẳng định ưu thế
chất lượng bài viết.
