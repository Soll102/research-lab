# AI Labs: đánh giá và pipeline nghiên cứu v2

Ngày: 05/11/2026. Phạm vi: Crew trong `python-app/`; nghiên cứu, thực thi tùy chọn và viết article.

Pipeline đã được sửa trong mã nguồn. Các thay đổi dưới đây bảo vệ điều kiện thực thi và chất lượng bản nháp; chúng không chứng nhận một công trình đã đủ điều kiện công bố khoa học.

## Các vấn đề của phiên bản trước

| Vấn đề | Hành vi và hậu quả | Cách sửa trong v2 |
|---|---|---|
| Sai thứ tự role | Literature, Data và Experiment cùng tầng; Experiment đọc `crew.papers` khi có thể còn rỗng. Critic duyệt kế hoạch sau khi code đã chạy. | Discovery hoàn tất trước evidence, synthesis và final design; Critic duyệt trước khi sinh code. |
| Manager kiêm thiết kế cuối cùng | Kế hoạch được đưa ra trước khi biết bài báo, dữ liệu, baseline và hạn chế thật. | Roadmap của Manager là sơ bộ. Research Designer dùng synthesis và hồ sơ nguồn để lập protocol cuối. |
| Data gây nhiễu nghiên cứu | News và GitHub trending được đưa vào bài khoa học dù không phải benchmark hay dữ liệu thực nghiệm phù hợp. | Research/Paper chỉ inventory input đã đóng băng; Forecast mới dùng news/trending làm bối cảnh. Survey bỏ Data. |
| Audit thiếu nhưng báo hoàn thành | Giao 12 claim nhưng nhận 1 claim hợp lệ vẫn có thể báo `assessed`, không đếm 11 claim mất tích. | Lưu assignment, yêu cầu đúng một kết quả cho mỗi ID; missing/duplicate/unknown được ghi rõ và chặn hoàn tất audit. |
| Tỷ lệ kiểm chứng sai | Verifier cũ đếm nhiều response trùng một index, có thể báo 300%; response thiếu biến mất khỏi thống kê. | Mỗi index có đúng một kết quả. Response thiếu thành `NOT_VERIFIED`; sai kiểu, ID lạ hoặc trùng làm batch không được chấp nhận. Mẫu số luôn là tập được giao. |
| Suy đoán provenance | Không thấy `np.random` trong code và chạy thành công thì gắn `is_real=true`; XOR tự tạo có thể bị coi là dữ liệu thật. `random.seed` lại bị coi là bằng chứng dữ liệu giả. | Chạy thành công và nguồn gốc dữ liệu được tách riêng. Không có xác minh độc lập thì `data_kind=unknown`, `is_real=false`; chỉ đánh dấu synthetic được khai báo. |
| Thiếu nội dung phương pháp | Extended text chỉ lấy Introduction/Conclusion; verifier chỉ xem 1.500 ký tự đầu. | Trích đoạn Methods/Experiments/Evaluation/Results/Limitations được giữ; verifier truy xuất đoạn liên quan đến claim và lưu phạm vi ngữ cảnh. |
| Reviewer lỗi vẫn Accept | Đường viết cũ có thể chấp nhận JSON reviewer hỏng; điểm thấp hoặc must-fix chưa xử lý vẫn có thể đồng hành với Accept. | JSON lỗi không tạo Accept. Điểm dưới 70/100 hoặc còn must-fix buộc Revise. Chế độ chất lượng bắt buộc review hợp lệ. |
| Done gây hiểu nhầm | `status=ok` dù validation false; giao diện xanh. | Tách `execution_status`, `readiness`, `validation_passed`; bài chưa đạt hiển thị `needs_review` màu vàng. |
| Approval và resume thiếu chặt | Gate tự duyệt sau 15 phút. Một node hoàn thành bị chạy lại khi node cùng tầng lỗi. | Timeout giữ yêu cầu approval. Long run checkpoint từng node, cùng chữ ký DAG và hash input/output; node đã hoàn thành không bị lặp vì peer lỗi. |
| Subprocess không cách ly | `-I`, cwd và AST scan không chặn đọc file host hay truy cập mạng. | Code nghiên cứu yêu cầu WSL/Docker đã chuẩn bị; không được hạ xuống subprocess. Docker thêm giới hạn process và quyền. |

## Luồng thực thi

```mermaid
flowchart TD
    M[Manager: câu hỏi và phạm vi sơ bộ] --> L[Literature: tìm, sàng lọc, giữ nguồn]
    M --> D[Data: input snapshots hoặc forecast context]
    L --> E[Evidence: claim và quote có địa chỉ]
    D --> E
    E --> V[Verifier: đủ kết quả cho tập claim được giao]
    V --> S[Synthesizer: cơ chế, so sánh, mâu thuẫn, gaps]
    S --> P[Research Designer: protocol cuối]
    P --> C[Method Reviewer: duyệt hoặc chặn]
    C --> X[Experiment Engineer: code và thực thi tùy chọn]
    X --> A[Results Analyst: giải thích số đo và giới hạn]
    C --> I[Future Research: giả thuyết cho bước sau]
    A --> W[Writer: outline, từng section, sửa có phạm vi]
    I --> W
    C --> W
    W --> R[Reviewer: bài đầy đủ và audit claim riêng]
    R --> Q{Validation và readiness}
    Q -->|Đạt kiểm tra nội bộ| F[Reviewed draft: chờ đánh giá khoa học độc lập]
    Q -->|Thiếu hoặc còn lỗi| N[Needs review: giữ draft và hồ sơ]
    R -->|Revise có giới hạn| W
```

Research/Paper có 13 node khi bật nhánh Experiment. Tắt Experiment bỏ Experiment và Analysis. Survey còn 10 node vì bỏ thêm Data; Forecast còn 11 node và giữ Data làm bối cảnh. Chỉ các node độc lập chạy song song: Literature/Data, và Experiment/Future Research sau khi phương pháp đã được duyệt. Future Research không đọc kết quả của thí nghiệm đang chạy.

## Trách nhiệm của từng role

| Role | Sở hữu đầu ra | Ranh giới |
|---|---|---|
| Manager | Câu hỏi, subquestions, roadmap sơ bộ | Không có quyền duyệt thí nghiệm. |
| Literature | Nguồn đã lấy, abstract/extended snapshots, search log | Không được diễn giải đoạn trích như toàn bộ paper; nguồn đã chọn không đại diện đầy đủ cho lĩnh vực. |
| Data | Danh sách input đã đóng băng và context cho forecast | File có sẵn không chứng minh tính đại diện hay nguồn gốc thực; stars/news không chứng minh hiệu quả phương pháp. |
| Evidence | Claim, quote, source ID, offsets và hash | Quote tồn tại chỉ chứng minh provenance. |
| Verifier | Một kết quả cho mỗi claim được giao | Thiếu, sai hoặc không xác minh được phải giữ trạng thái unresolved. |
| Synthesizer | So sánh theo điều kiện, consensus, mâu thuẫn và khoảng trống | Không đổi khác biệt benchmark thành xếp hạng chung. |
| Research Designer | Hypothesis, method, metric, baseline, data, success, controls | Phải dựa trên discovery đã hoàn tất. |
| Method Reviewer | Method review và quyết định trước execution | `OK`, tổng điểm nhất quán ≥12/20 và không còn must-fix mới mở nhánh code. REJECT hoặc review lỗi sẽ chặn. |
| Experiment Engineer | Code thực chạy, results, input snapshots, execution manifest | Không tự chứng nhận dữ liệu thật hoặc scientific validity. |
| Results Analyst | Phân tích số đo và giới hạn | Chỉ đọc kết quả đã ghi; không bịa measurements hoặc causal conclusion. |
| Future Research | Giả thuyết mới và cách kiểm tra tiếp theo | Giả thuyết chưa được kiểm tra không được trình bày như kết quả. |
| Writer | Outline, section drafts và revision | Dựa vào protocol và evidence; sửa đúng section, giữ các đoạn đã chấp nhận. |
| Reviewer | Đánh giá bài đầy đủ, kiểm tra claim riêng và must-fix | Không tự tạo Accept từ lỗi JSON hay kiểm tra mới hoàn thành một phần. |

Role contracts được lưu trong mỗi `research_protocol.json`. Đầu ra node phải là object; input context của các node song song được sao chép riêng. Engine vẫn dùng một đối tượng Crew để giữ trạng thái: đây là thiết kế desktop một người dùng, chưa phải hệ thống worker phân tán.

## Protocol và điều kiện chuyển bước

**Nghiên cứu thực nghiệm:** final design bắt buộc có hypothesis, method, metric, baseline, data và success, cùng controls: split, seeds, leakage prevention, uncertainty và failure policy. Schema sai được sửa tối đa một lần. Method Reviewer có thể yêu cầu sửa một lần; kế hoạch sửa phải được reviewer đánh giá lại. Code chỉ được sinh khi kế hoạch cuối có trạng thái approved và không bị đổi sau approval.

**Tổng hợp tài liệu:** protocol ghi rõ `narrative_synthesis`. Không chạy code, không đánh giá thiếu GPU như lỗi, không giả có dữ liệu mới. App chưa thực hiện systematic review với screening độc lập theo PRISMA. `Scientific Paper` là dạng trình bày; nó không tự xác lập novelty hay loại đóng góp khoa học.

**Forecast:** protocol ghi `conditional_forecast`. News/trending là bối cảnh; bài phải trình bày kịch bản, điều kiện, bất định và giới hạn. Độ chính xác dự báo cần đo riêng theo thời gian.

**Audit article:** tối đa 12 claim được chọn và lưu trước khi gọi model. Từng claim có đúng một response; tổng assigned, assessed, unresolved và assignment errors đều được giữ. Một kết quả `uncertain` có thể hoàn tất kiểm tra claim đó nhưng vẫn là issue cần xử lý. Hoàn tất tập được giao không có nghĩa đã kiểm chứng tất cả claim trong bài.

**Readiness:** `reviewed_draft` cần article checks đạt, audit hoàn tất trên đúng hash bài hiện tại, không còn claim issue, reviewer Accept ≥70/100 và không còn must-fix. Nghiên cứu có kế hoạch thực nghiệm còn cần execution thành công và có số đo định lượng hữu hạn; chỉ in `DONE: ok` chưa đủ. `publication_ready` luôn false trong đánh giá tự động: cần review khoa học và biên tập độc lập.

## Hồ sơ cần đọc khi kiểm tra một run

| Tệp | Nội dung |
|---|---|
| `search_log.json` | Truy vấn, thời điểm UTC, candidates, selected, lý do đã ghi, lỗi và giới hạn screening. Không tự điền lý do cho candidate chưa được đánh giá. |
| `research_protocol.json` | Loại đóng góp, phương pháp cuối, nguồn có hash, input snapshots, giới hạn bằng chứng, role contracts và approval. |
| `03b_critic_plan.json` | Review phương pháp trước execution; các phản hồi raw và lần sửa được giữ riêng. |
| `execution_manifest.json` | Hash code cuối, input snapshots, backend, kết quả execution, hash metrics và trạng thái provenance. Không chứng minh dataset đã được code sử dụng đúng. |
| `verification.json` | Tập literature claims được giao, kết quả từng claim, unresolved và tỷ lệ có mẫu số đầy đủ. |
| `08d_claim_assignment.json` | Tập claim article được giao trước audit. |
| `08d_article_audit.json` | Coverage của assignment, hỗ trợ nguồn, offsets, hash draft và lỗi còn lại. |
| `08g_article_review.json` | Đánh giá article có điểm; được tái dùng chỉ khi hash bài không đổi. |
| `08f_validation.json` | English/sections/duplicates/citations/audit/review acceptance. |
| `readiness.json` | Trạng thái draft, lý do chưa đạt, giới hạn scientific assessment. |
| `context/checkpoint.json` | Long-run state, version workflow, chữ ký DAG, node receipts và gate đang chờ. |

Mỗi node receipt có hash input/output và kết quả trả về. Nó giúp biết phần nào được tái dùng; chưa phải cache phân tán hoặc chứng thực chống sửa hồ sơ. Prompt/version của workflow được quản lý trong mã nguồn; thay topology làm checkpoint không tương thích.

## Dùng pipeline mới

1. Mở Labs từ mã nguồn mới. Để nghiên cứu tài liệu, giữ **Evidence-first articles** bật và **Experiments** tắt. Article vẫn viết tiếng Anh; câu hỏi có thể nhập tiếng Việt.
2. Chọn workspace, đóng băng các input cần dùng và chọn Long run nếu cần checkpoint/resume.
3. Bật Pause at gates khi muốn duyệt Literature, phương pháp trước execution và chất lượng cuối. Sau 15 phút không trả lời, run dừng ở gate; không tự chấp thuận.
4. Khi cần thực nghiệm, chuẩn bị WSL/Docker rồi bật Experiments. Docker image/package availability và giới hạn WSL vẫn cần được kiểm tra theo môi trường cài đặt. Pipeline không tự chuẩn bị hoặc cấp quyền hệ thống.
5. Đọc readiness cùng audit, protocol và execution manifest. Bản nháp còn issue có thể mở và sửa, nhưng không được xem là đã qua review.

Run cũ vẫn mở được. Checkpoint thiếu workflow v2 không được tiếp tục trên DAG mới vì thứ tự Experiment trước discovery sẽ làm trạng thái không còn hợp lệ. Giữ draft/inputs cũ và bắt đầu run mới. Run v2 resume với quyền execution hiện tại, không khôi phục quyền chạy code từ checkpoint.

## Kiểm tra và giới hạn còn lại

```powershell
python -m pytest python-app/tests -q
python -m compileall -q python-app/core
```

Các regression mới kiểm tra audit 1/12, duplicate/unknown/invalid IDs, kiểm chứng thiếu response, truyền claim unresolved sang synthesis, nguồn gốc XOR và seed, method rejection và re-review, timeout approval, chặn subprocess, resume node cùng tầng và một luồng literature chạy hết với model được mô phỏng. Kiểm thử nguồn trích xác nhận Methods/Results/Limitations còn trong ngữ cảnh.

Kết quả xác nhận ngày 05/11/2026:

- Bộ toàn ứng dụng: **182 passed, 18 subtests passed** trong 88,06 giây. Bộ này bao gồm script hồi quy cũ với **216 checks PASS**.
- Sau chỉnh sửa cuối về truyền claim chưa xác minh xuống synthesis, kiểm tra lại `test_research_pipeline.py`, `test_long_run.py` và `test_labs_ui.py`: **68 passed** trong 11,39 giây; có **24 regression cases** cho pipeline mới.
- `compileall` và `git diff --check`: đạt. Các số kiểm thử trên có phần bao phủ trùng nhau, không cộng thành một tổng mới.

Kiểm thử offline không đo chất lượng khoa học thực tế của model. Những việc cần đánh giá tiếp bằng dataset gán nhãn độc lập gồm: semantic support, đánh giá phương pháp, novelty, citation coverage toàn bài, lựa chọn paper, bảng/công thức và tính hợp lệ của số đo. Provenance của dataset chưa được xác minh độc lập nên kết quả chạy mặc định giữ `unknown`; execution manifest chỉ ghi điều có thể quan sát.

WSL/Docker mạnh hơn subprocess nhưng không được coi là bảo đảm cách ly tuyệt đối. Registry dataset đã xác minh, sandbox với policy được kiểm toán, reviewer khoa học độc lập và benchmark chất lượng article là các bước tiếp theo nếu muốn tiến tới publication workflow.
