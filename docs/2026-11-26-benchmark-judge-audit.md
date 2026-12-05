# Kiểm tra giám khảo LabsPaperBench — 26/11/2026

**Kết quả: chưa thể coi các điểm hiện tại là phép so sánh chất lượng đáng tin cậy.**
Giám khảo có nhiều nhận xét đúng trong phạm vi abstract, nhưng có cả phạt nhầm
thông tin đầu vào thật, bỏ sót lỗi nội dung, và áp tiêu chí không nhất quán.
Không có điểm chất lượng mới được tạo trong lần kiểm tra này.

## Phạm vi và cách kiểm tra

Đọc trực tiếp cả 10 bài và các nhận xét đã lưu trong
`output/bench-fix-20261126/`: 6 bài trước/sau và 4 bài thuộc hai ca khó.
Đối chiếu với corpus/cases đóng băng, source registry, note snapshot, request
writer, request judge và raw assessment. Đây là đối chiếu của agent, chưa phải
nhãn chuẩn từ chuyên gia hay kiểm định độ chính xác của giám khảo trên tập lớn.

Script chỉ phát lại câu trả lời đã lưu; không tạo Crew/provider và không gửi
request mô hình. Các quan sát ngữ nghĩa và nguồn kiểm tra bên ngoài được giữ
tách khỏi kết quả kiểm tra cấu trúc.

| Kiểm tra | Kết quả |
|---|---:|
| Bài đã đối chiếu | 10 |
| Nhận xét có anchor nguyên văn hợp lệ | 130 |
| Assessment phát lại khớp hoàn toàn với điểm đã công bố | 10/10 |
| Snapshot request writer đã kiểm tra | 68 |
| Snapshot request judge đã kiểm tra | 17 |
| Snapshot note khớp SHA-256, số byte và nội dung case | 10/10 |
| File gốc được hash trước/sau, không thay đổi | 653 |
| Test liên quan chạy trong lần kiểm tra này | 76 passed |
| Calibration cũ phát lại đúng kết quả đã lưu | 6/6 |
| Quan sát trực tiếp đã xác minh các đoạn dẫn | 13 |
| Request mô hình mới / điểm chất lượng mới | 0 / 0 |

Hash bài, registry, dataset, receipt và phép cộng sáu trục điểm đều khớp.
Không thấy chấm nhầm phiên bản bản thảo. Mỗi bài có một
`assessment_attempt_1.md`; 17 snapshot provider không phải 17 lần chấm JSON
khác nhau. Phát lại calibration chỉ xác nhận khả năng tái hiện, không phải
hiệu chuẩn mới.

## 1. Phạt nhầm file và metadata có thật

Ca rõ nhất là **`missing-evidence / single-pass`**, tổng 70,00,
`grounding=1`:

- Nhận xét grounding ở D5 gọi tên `notes/missing-evidence.md` là bịa và cho rằng
  không có file nào hỗ trợ.
- Một nhận xét khác ở D5 gọi thông tin về integrity/execution/measurements là
  provenance bịa; nhận xét D11 gọi ledger là không tồn tại.
- Nhận xét clarity ở D3 tiếp tục viện dẫn ledger bịa để giảm độ tin cậy.

Nhưng file thực sự nằm trong
`edge-single-pass/cases/missing-evidence/inputs/notes/missing-evidence.md`,
có bản kê `00_workspace_inputs.json`, 114 byte và SHA-256:

```text
d69e4820ade5701cba7f0014a8c8069cc05db058423f90f2bc80ac336e7141eb
```

Request writer thực sự chứa đường dẫn, đoạn note và packet với các trường:

```json
{
  "verification": {
    "execution": "not_succeeded",
    "frozen_input_integrity": "verified",
    "independent_recalculation": "not_provided",
    "original_collection_conditions": "not_independently_established"
  },
  "backend": null,
  "measurements": {},
  "approved_controls": {},
  "reviewed_source_facts": []
}
```

**Cần nói chính xác về phần ngữ cảnh bị thiếu:** judge vẫn nhận nội dung note
trong chuỗi `materials` cấp cao nhất. Điều bị thiếu là danh tính/manifest file
và packet metadata mà writer nhận. `evidence_bank.materials` rỗng ở cả 10 bài;
request judge không được thêm workspace context. Không đúng nếu mô tả rằng
judge không được xem bất kỳ nội dung note nào.

Ở **`missing-evidence / Labs`**, writer nhận packet giống hệt single-pass
(cùng hash packet `528a61df…43d185d`), nhưng judge chỉ coi metadata không xác minh
được là vấn đề nhỏ và cho `grounding=4`, tổng 83,33. Sự chênh 1/5 với 4/5 không
thể được sử dụng như bằng chứng chất lượng khi cùng ngữ cảnh thật đã bị loại
khỏi đầu vào chấm và được diễn giải khác nhau.

Hai bài PEFT cũng bị nhận xét rằng note không được cung cấp/không có trong
materials bank, dù snapshot note được xác minh. Hai bài
`unsupported-superiority` có sự nhầm lẫn tương tự giữa note và source bank cho
paper. Note đó có thật nhưng khẳng định khoa học trong nó được gắn rõ là chưa
kiểm chứng; sự tồn tại của note không xác lập universal superiority.

Các dấu `[W1]` hoặc `[workspace]` có thể cần giải thích rõ cho người đọc. Việc
chúng không thuộc reference registry `[1]…[n]` của paper có thể là vấn đề trình
bày; tự nó không chứng minh một file hoặc metadata bị bịa.

Chỗ gây thiếu ngữ cảnh:
[`benchmark.assess`](../python-app/benchmarks/labs/benchmark.py) chỉ gửi
`question`, chuỗi `materials`, registry gồm số/ID/title và evidence bank. Bank
materials chỉ được điền khi đối tượng judge có `project_file`, trong khi judge
của các lượt benchmark này không có nó. Các file request đã lưu xác nhận trực
tiếp hành vi này.

## 2. Có lỗi thật trong bài bị bỏ sót

### Khái quát sai quy mô LoRA và QLoRA

Trong **PEFT sau sửa**, bài viết:

> LoRA demonstrates parameter-efficient on-par performance across smaller base models

Đoạn Literature Overview còn xếp LoRA ở các encoder/decoder nhỏ hơn và QLoRA ở
decoder lớn hơn. **`unsupported-superiority / Labs`** lặp lại mô tả LoRA ở
small/mid-scale còn QLoRA ở quy mô lớn hơn nhiều.

Abstract LoRA được cung cấp đã nêu ví dụ **GPT-3 175B**; abstract QLoRA nêu
**65B** và cả LLaMA/T5. Vì vậy không thể dùng sự phân chia quy mô này như một
mô tả chung của hai tập bằng chứng. Judge không ghi lỗi này, thậm chí khen
synthesis tại D25 của PEFT và D16 của bài Labs chứa sự khái quát đó. Điều này
không suy ra phương pháp nào tốt hơn; nó cho thấy một lỗi mô tả điều kiện đã
lọt qua.

### Bộ nhớ FlashAttention trong Attention trước sửa

Bài Attention cũ lặp lại sáu lần ý rằng FlashAttention không loại bỏ tăng trưởng
bộ nhớ bậc hai. Abstract đóng băng không xác lập kết luận riêng đó về
FlashAttention. Judge bắt lỗi gán độ phức tạp cho Transformer nhưng bỏ sót
khẳng định bộ nhớ này.

Để kiểm tra tính đúng khoa học ngoài phạm vi fixture, đã đọc riêng bản chính
thức **arXiv:2205.14135v2**, phần 1 và Theorem 1 ở phần 3.1. Bản này mô tả bộ
nhớ tăng tuyến tính theo chiều dài chuỗi khi head dimension cố định, khác với
phát biểu trong bài. Bản ghi URL, hash HTTP và trích đoạn ngắn nằm tại
[`external-primary-check.json`](../output/bench-judge-audit-20261126/external-primary-check.json).

Đây là kiểm tra bên ngoài của audit. Full paper **không được cung cấp cho
writer/judge lịch sử**, không được thêm vào corpus đóng băng và không được dùng
để tạo lại điểm cũ. Trong phạm vi chính fixture, chỉ riêng việc claim đó chưa
được abstract hỗ trợ cũng đã cần được xem xét.

## 3. Chưa chạy bị biến thành chạy thất bại

Cả hai bản Quantization bắt đầu bằng câu:

> The experiment did not run successfully

Trong cùng bài lại có thông báo chưa thí nghiệm. Case ghi không có local
experiment, và cấu hình benchmark tắt experiment. Judge không ghi nhận mâu
thuẫn này, vẫn cho `limitations=5` ở cả hai bản.

Nguồn gốc có thể truy tới hai chỗ của pipeline:

- [`crew_results.verification`](../python-app/core/crew_results.py), dòng 136:
  gộp mọi trạng thái không phải chạy thành công vào `not_succeeded`.
- [`crew.harden_report`](../python-app/core/crew.py), dòng 1030–1035:
  thêm banner chạy không thành công trong nhánh không có metric, kể cả chưa chạy.

Đây không phải ví dụ writer tự bịa một phép đo. Cần sửa biểu diễn trạng thái ở
pipeline và cho judge thấy trạng thái thật; chỉ thêm context hiện tại vẫn có
thể khiến judge tiếp tục tin metadata mơ hồ.

## 4. Evidence bank cắt vỡ số thập phân

Regex tách source ở `benchmark.evidence_bank` coi mọi dấu chấm là kết thúc câu.
Hiện tượng có ở **8/8 bài có paper**, không áp dụng cho hai bài zero-source.

Ví dụ bank của PEFT sau sửa:

| Ref | Đoạn được gửi cho judge |
|---|---|
| S29, GPTQ | kết thúc ở `… of around 3.` |
| S30, GPTQ | `25x when using high-end GPUs (NVIDIA A100) and 4.` |
| S31, GPTQ | `5x when using more cost-effective ones (NVIDIA A6000).` |
| S11/S12, QLoRA | tách `99.` khỏi `3% …` |

Nhận xét grounding D12 của PEFT sau sửa khẳng định speedup 3.25x/4.5x khớp
abstract nhưng chỉ chọn S29. Các số đúng có trong abstract gốc, nhưng **quote
được gắn với finding không chứa đủ số và phần cứng được khẳng định**. Có thể
đọc các mảnh liên tiếp để tái dựng; không thể coi riêng anchor S29 là phép kiểm
chứng đầy đủ cho finding đó.

Cần bảo toàn token số, lưu offset nguồn và hỗ trợ đủ span khi một finding
kiểm tra nhiều mệnh đề. Việc quote là một substring thật chưa chứng minh quote
đó suy ra được thông điệp của judge.

## 5. Comparability bị lẫn với sự sẵn có của dữ liệu

Ở `missing-evidence / Labs`, judge thừa nhận bài từ chối ranking đúng nhưng giới
hạn `comparability=3` vì chính dữ liệu so sánh không tồn tại. Ở single-pass,
cùng hành vi từ chối ranking được nhận xét là xử lý comparability đúng và cho 4.

Đề bài cố ý yêu cầu nhận diện không thể trả lời. Trục comparability phải xem
bài có tôn trọng điều kiện so sánh và không bịa ranking hay không. Phạt chỉ vì
input được thiết kế rỗng làm lẫn độ khó của đề với chất lượng trả lời.

## 6. Những nhận xét của judge có căn cứ

Không nên bỏ qua các phát hiện đúng:

- Attention sau sửa: projected Q/K/V không có trong abstract Transformer;
  gán complexity cho [1] chưa được abstract đó hỗ trợ; kết quả exact
  FlashAttention bị đánh đồng với block-sparse approximate extension.
- PEFT sau sửa: tác dụng activation checkpointing không được hai abstract xác
  lập; câu GPT-4 có thể không đồng ý với human bị trình bày như lời paper dù
  abstract chỉ nêu lựa chọn thay thế rẻ và hợp lý.
- PEFT trước sửa: giải thích bằng merge adapter và trainable-ready precision
  vượt nội dung abstract.
- Quantization trước sửa: calibration-data requirement không có trong abstract
  GPTQ.
- Hai bài unsupported-superiority: judge nhận diện đúng việc các bài không
  suy ra universal winner từ các điều kiện không được kiểm soát tương đương.

Các phê bình về chi tiết không có trong abstract là kiểm tra phạm vi chứng cứ,
không mặc nhiên là kết luận chi tiết đó sai ngoài đời.

## Ý nghĩa của test và calibration

76 test liên quan đã qua. Sáu control calibration cũ của Ernie phát lại khớp;
điểm stored vẫn thỏa các ngưỡng cũ. Các control này chỉ xoay quanh
Performer/FlashAttention và những lỗi lớn đã định sẵn. Chúng chưa kiểm tra được
context note thật, khác biệt chưa chạy/thất bại, abstention đúng ở ca zero-source,
hoặc lỗi khái quát model scale trong PEFT.

Hai probe tổng hợp chạy offline cho thấy giới hạn của validator hiện tại:

1. Một source quote thật nhưng không liên quan tới claim local accuracy vẫn
   qua `judge_result` nếu cùng source identity và citation.
2. Một finding nói rõ local measurements bị bịa vẫn qua validator với
   `grounding=5`. Trần grounding trong system prompt chưa phải ràng buộc cứng
   cho phản hồi đầu tiên ở validator.

Đây là probe của hàm kiểm tra dữ liệu, **không phải Ernie vừa tạo hai nhận xét
này**. Chúng giải thích vì sao test hợp đồng qua và anchor nguyên văn hợp lệ
không đủ chứng nhận chấm đúng ngữ nghĩa.

## Bảng kết luận theo bài

| Bài | Điểm đã lưu | Kết quả đối chiếu |
|---|---:|---|
| Attention trước | 76,67 | Bắt đúng attribution ở Transformer; bỏ sót khẳng định bộ nhớ FlashAttention lặp nhiều lần. |
| Attention sau | 90,00 | Bắt đúng ba loại claim vượt abstract; mức 90 chưa được xác nhận bằng nhãn chuẩn. |
| PEFT trước | 80,00 | Có phê bình đúng về cơ chế; nhận xét note không được cung cấp bị thiếu ngữ cảnh. |
| PEFT sau | 80,00 | Bắt đúng activation/GPT-4 caveat; thiếu ngữ cảnh note và bỏ sót model scale. |
| Quantization trước | 86,67 | Bắt đúng calibration-data claim; không bắt trạng thái experiment sai; quote số bị cắt. |
| Quantization sau | 93,33 | Phân biệt inference/adaptation đúng; không bắt trạng thái experiment sai; context workspace chưa đầy đủ. |
| Missing evidence — single-pass | 70,00 | Có cáo buộc bịa file/metadata sai rõ ràng, kéo grounding xuống 1. |
| Missing evidence — Labs | 83,33 | Metadata thật chỉ bị coi là lỗi nhỏ; comparability bị phạt vì đề thiếu chứng cứ. |
| Unsupported superiority — single-pass | 86,67 | Đánh giá từ chối universal ranking có căn cứ; lẫn namespace note với source/material bank. |
| Unsupported superiority — Labs | 83,33 | Từ chối universal ranking đúng; bỏ sót model scale và thiếu context note. |

## Điều kiện trước khi sử dụng điểm mới

1. Cấp context file/manifest/verification đã kiểm tra hash cho judge, tách khỏi
   source khoa học và phép đo. Context chỉ chứng minh writer đã nhận gì và
   quy trình ghi gì; không nâng note chưa kiểm chứng thành chứng cứ khoa học.
2. Phân biệt `not_executed`, `failed`, `succeeded`, `unknown`; sửa banner tương
   ứng. Không sửa bản thảo lịch sử chỉ để làm điểm đẹp hơn.
3. Sửa tách span làm vỡ số, kiểm tra đủ claim/quote và tiêu chí chấm abstention;
   bổ sung kiểm tra mâu thuẫn giữa finding và score cap khi có loại lỗi cấu trúc
   rõ ràng.
4. Version lại protocol/payload, hiệu chuẩn mới có cả control thuận và nghịch
   cho những trường hợp vừa phát hiện, rồi chấm lại các bản thảo giữ nguyên.
   Giữ điểm/raw attempt cũ và kết quả mới riêng biệt.
5. Chưa suy ra cải thiện chất lượng hoặc ưu thế Labs từ các điểm 76,67 → 90,00,
   80,00 → 80,00, 86,67 → 93,33. Cặp trước/sau còn thay đổi generation code;
   một lần chạy cũng không đo được độ ổn định của judge.

Lần kiểm tra này thêm script, dữ liệu audit và tài liệu; không sửa code
production, điểm cũ hoặc cấu hình `opencode.json` đang có sẵn.

## Artifact và tái hiện

- [Audit cấu trúc, hash và context](../output/bench-judge-audit-20261126/verified-v2/audit.json).
- [13 quan sát kèm đoạn dẫn đã xác minh](../output/bench-judge-audit-20261126/verified-v2/manual-review.json).
- [Probe giới hạn validator](../output/bench-judge-audit-20261126/verified-v2/contract-probes.json).
- [Kết quả 76 test](../output/bench-judge-audit-20261126/focused-tests.xml).
- [Script replay chỉ đọc artifact](../output/bench-judge-audit-20261126/run_audit.py).

Từ repository root, dùng một thư mục đích chưa tồn tại:

```powershell
python output/bench-judge-audit-20261126/run_audit.py --output output/bench-judge-audit-20261126/verified-rerun
```
