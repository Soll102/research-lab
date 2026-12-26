# Research Lab — Kế hoạch sửa lỗi và phát triển bản desktop lâu dài

> **Quyết định ngày 26/12/2026.** Chỉ dựng EXE sau khi hoàn tất toàn bộ lộ trình R0–R5. Trong các mốc phát triển, kiểm thử từ mã nguồn. Mọi bước dựng gói, đo trên EXE và nghiệm thu bản Windows trong kế hoạch này chuyển về đợt cuối.

> Bản kế hoạch này giữ các tiêu chí nghiệm thu ban đầu. Xem [trạng thái theo từng phiên bản](WORKFLOW_PROGRESS.md) để biết việc đã xong và việc còn thiếu.
>
> [Lộ trình sản phẩm Labs ngày 25/12](2026-12-25-labs-product-roadmap.md) sắp xếp các việc kỹ thuật này theo sáu mốc sản phẩm, từ ổn định desktop tới agent tự chủ có giới hạn.

**Ngày lập: 23/12/2026 · Nền đối chiếu: `openrouter-free`, `d89b72c` + thay đổi tại máy · Trạng thái: kế hoạch triển khai, chưa phát hành.**

**Quyết định kỹ thuật:** giữ PySide6, Python và đồ thị nghiên cứu hiện có. Sửa theo từng luồng người dùng, không viết lại toàn bộ. Mốc đầu tiên không phải thêm model hay thêm agent nghiên cứu. Đó là một bản Windows cài được từ mã nguồn đã lưu trong Git, chạy đúng nội dung người dùng duyệt và mở lại được kết quả ngay cả khi có lỗi ghi lịch sử.

**Kịch bản nghiệm thu xuyên suốt:** nhập đề tài A → mở dự án kết quả B → xem đúng câu B, nguồn được phép gửi và giới hạn request/token → chạy → dừng ở mốc duyệt → đóng ứng dụng → mở lại và tiếp tục → lưu báo cáo khi chỉ mục bị lỗi → vẫn xem được báo cáo, số lượt gọi, token và việc còn phải duyệt → sửa chỉ mục mà không gọi lại AI. Trong cùng phiên, đổi A → B → A phải giữ nháp A; không tự lưu ngữ cảnh riêng tư qua phiên mới chỉ để đạt ca này. Bản tiếp theo cho phép chọn một câu trong báo cáo để xem đúng bằng chứng của câu đó.

| Ưu tiên | Kết quả cần giao | Bằng chứng tối thiểu |
|---|---|---|
| **P0 – chặn phát hành** | Dựng và mở được gói từ checkout sạch, không vay tệp riêng của máy dev. | Hai job CI trên cùng SHA đạt; EXE mở và đóng bình thường. |
| **P1 – chặn bản ổn định** | Người dùng chạy đúng câu hỏi, biết đã dùng bao nhiêu, giữ được kết quả, dữ liệu và quyền khi dừng hoặc chuyển máy. | C1–C4, D1–D2 và quyền chia sẻ có test trước/sau; 10 ca AT ở mục 08 đạt. |
| **P2 – phát triển sản phẩm** | Rút ngắn việc tra bằng chứng, sửa bản thảo và làm lại phần bị lỗi. | Đo thời gian tra câu, độ chính xác vị trí và số lần gửi tránh được trên cùng bộ mẫu. |

[01. Bằng chứng](#baseline) · [02. Mốc và phân công](#delivery) · [03. Hợp đồng kỹ thuật](#contracts) · [04. Công việc phát hành](#release) · [05. Sửa lỗi nghiệp vụ](#correctness) · [06. Dữ liệu và quyền riêng tư](#data) · [07. Kiến trúc và sản phẩm](#product) · [08. Kiểm thử](#verification) · [09. Phát hành và vận hành](#operations)

<a id="baseline"></a>

## 01. Bằng chứng và cách xác định đã sửa thật

- [Review Labs hiện tại](2026-12-24-labs-senior-review.md) đối chiếu các mã R1–R2, C1–C4, D1–D2. Ưu tiên theo [bảng quyết định](2026-12-24-labs-controls.md) và [nhật ký chung](WORKFLOW_PROGRESS.md). Xem [hướng dẫn Windows](../python-app/BUILD_WINDOWS.md) khi kiểm tra gói. Các đường dẫn `core/`, `tests/`, `tools/` bên dưới tính từ `python-app/`.
- **Kiểm tra lại ngày 23/12:** preflight trả `2`, lỗi đầu tiên `Excluded release dependency 'benchmarks.labs' in core/crew_bench.py:80`. Kiểm đếm mã nguồn: 10 import benchmark ở 6 module runtime; 125/125 đầu vào có trên máy, 15/125 chưa được Git theo dõi; 9 module `core` khác chưa nằm trong danh sách bắt buộc. Workflow Windows cũng chưa được theo dõi. Đây là các vấn đề riêng biệt.
- **Phát hiện thêm ngày 23/12:** áp dụng riêng `validate_dependency_source()` cho từng tệp Python trong phạm vi đóng gói: **7/137 tệp bị từ chối** (ghi nhận lỗi đầu mỗi tệp). Ngoài 6 tệp phụ thuộc benchmark còn có [Orchestra adapter dòng 273](../python-app/tools/orchestra_worker/adapter.py#L273): `Unbound dynamic import`. Chẩn đoán này không thay thế preflight toàn gói. Vì vậy REL-02 phải có cả phần **a** lẫn **b**.
- **Kiểm tra mới ngày 23/12:** trên bản sao tạm chỉ gồm mã `core/*.py` và [test Quality](../python-app/tests/test_research_quality_data.py), không mạng, không `.env`: **7 đạt, 1 bỏ qua** do quyền tạo symlink. Sau đó dùng `RunBudget` và `build_usage()` thật tạo 3 bộ JSON giả. Cả 3 đều bị `read_quality()` trả `execution_status=needs_review`, mất số lượt gửi và không ghi lỗi. Chi tiết bên dưới. Nhóm test cũ chưa kiểm tra đủ đường đi từ nơi ghi đến nơi đọc.
- **Số liệu cũ, không phải kết quả hôm nay:** ngày 22/12 bản sao có cả mã chưa commit dừng khi thu thập `test_article_measurement_receipt.py`. Chỉ khi tạm loại tệp để chẩn đoán mới có 2.311 đạt, 7 lỗi, 19 bỏ qua. Bảy ca measurement chạy tại máy còn lỗi đường dẫn cũ, là nhóm khác. Chưa có bằng chứng toàn bộ suite hoặc EXE đạt.

### Ca mẫu bắt buộc cho RUN-01

Cả ba ca đều có `run.json.execution_status=complete`, `status=needs_review` và `readiness.state=needs_review`. Một slot ngân sách đã đặt không nhất thiết là một lần gửi HTTP.

| Dữ liệu giả | HTTP đã xác nhận theo `10_usage.json` | Token thực theo `production_usage` | Quality hiện trả HTTP / token | Quality phải trả |
|---|---:|---:|---|---|
| Đã quyết toán: 83 vào + 40 ra, trong đó 5 reasoning | 1 | 123 | `null / null` | `1 / 123`, không cộng thêm 5 |
| Đã gửi, không nhận đủ số liệu | 1 | `null` | `null / null` | `1 / null`, báo thiếu số liệu |
| Mới đặt chỗ, chưa có xác nhận gửi | 0 | `null` | `null / null` | `0 đã xác nhận / null`, giữ phần đặt chỗ |

Cả ba phải hiện **Đã chạy xong · Bản thảo cần duyệt**, không phải “đủ điều kiện công bố”. Nếu không có bằng chứng đếm request thì hiện **chưa biết**, khác với 0 đã xác nhận trong ca thứ ba.

### Quy tắc đóng lỗi

1. Ghi lại đầu vào tối thiểu, hành động, kết quả sai và điều mong đợi. Viết test thất bại **đúng lý do** trên mốc nền. Nếu không tái hiện được, ghi rõ điều kiện còn thiếu; không đánh dấu đã sửa.
2. Sửa ở nơi tạo ra sai lệch. Test đi qua biên thật: UI → worker, bộ ghi → bộ đọc, tiến trình → hồ sơ, bản đóng gói → khởi động. Chỉ giả lập dịch vụ bên ngoài, đồng hồ và điểm gây lỗi cần thiết.
3. Chạy lại test mới, nhóm liên quan và hai luồng tích hợp. Đính kèm kết quả trước/sau đã loại dữ liệu riêng tư. QA kiểm tra độc lập. **Không** sửa cho qua bằng cách bỏ kiểm tra, nuốt ngoại lệ, tăng giới hạn đọc vô điều kiện, sửa receipt cũ hoặc biến `unknown` thành 0.

<a id="delivery"></a>

## 02. Mốc bàn giao và phân công agent

Đây là các **agent phát triển phần mềm**, không phải agent gọi AI trong Labs. Bốn lượt rà soát ở giai đoạn lập kế hoạch là chỉ đọc. Bảng dưới là lệnh giao việc khi bắt đầu triển khai, không có tác vụ phát triển nào đang chạy ngầm.

| Vai trò | Chịu trách nhiệm chính | Người duyệt chéo |
|---|---|---|
| **LEAD** — Senior / tích hợp | Chốt mã nền, hợp đồng chung, thứ tự ghép, duyệt thay đổi định dạng, quyết định dừng phát hành | QA + chủ dự án với quyết định ảnh hưởng dữ liệu |
| **REL** — Windows / Release | Danh sách nguồn, tách dev khỏi runtime, build, manifest và bản phân phối | RUN cho runtime; QA cho gói |
| **QA** — Kiểm thử độc lập | Fixture tổng hợp, CI, tái hiện, kiểm thử hai workflow, bằng chứng phát hành | REL cho CI; LEAD cho điều kiện đạt |
| **RUN** — Backend nghiên cứu | `RunSummary`, lưu kết quả, worker, điều phối, ngân sách và adapter model | DATA + QA |
| **UI** — Desktop | `RunSpec` phía Setup, Materials, Runs, Quality, khả năng sử dụng và hiệu năng Qt | RUN + QA |
| **DATA** — Lưu trữ / phục hồi | Khóa ghi, cache, định danh workspace, backup, khôi phục, phương án chuyển kho | RUN + QA |
| **PRIV** — Quyền dữ liệu | Đồng ý theo người nhận, chính sách giữ bản sao, chẩn đoán, gói chia sẻ | DATA + UI |
| **EVID** — Bằng chứng | Truy nguyên câu viết, liên kết số liệu, phiên bản, đánh giá trên bộ mẫu | RUN + người duyệt nghiên cứu |

Một người có thể nhận nhiều vai trò nhưng không tự duyệt PR của mình. Khi ít người, ưu tiên **REL + QA + RUN**, rồi lần lượt chuyển sang UI, DATA và PRIV. Tối đa **3 PR đang sửa mã** cùng lúc. Vai trò đứng đầu mỗi nhiệm vụ là chủ sở hữu; các vai trò sau là bên phối hợp. Việc lớn chia thành PR nhỏ có thể kiểm thử và hoàn tác độc lập.

### Lịch dự kiến và điều kiện chuyển mốc

`T0` là ngày chủ dự án xác nhận mã nền có thể sử dụng. Ước lượng dưới đây dành cho tối đa ba luồng triển khai song song, có người duyệt và máy Windows kiểm thử; không phải cam kết ngày phát hành. Nếu thiếu đầu vào hợp lệ, kéo dài mốc, không hạ tiêu chí.

| Mốc | Khoảng từ T0 | Công việc | Chỉ chuyển mốc khi |
|---|---|---|---|
| **M0 — Chốt nền** | 1–2 ngày đầu | BASE-00 | Có mã nền tái tạo được, bảng phân loại tệp, ca lỗi và dữ liệu giả. |
| **M1 — Chạy được trên máy sạch** | Tuần 1–2 | REL-01/02, QA-01/02 | Checkout mới qua preflight, test bắt buộc và mở/đóng EXE thử nghiệm. Chưa phân phối. |
| **M2 — Đúng việc, đúng kết quả** | Tuần 3–4 | RUN-01/02/03, UI-01/02, DATA-01 | C1–C4 và D1 có test hồi quy đạt; không chạy lại AI vì hỏng chỉ mục. |
| **M3 — Giữ được dữ liệu và quyền** | Tuần 5–6 | DATA-02/03, PRIV-01/02 | Khôi phục sang thư mục mới thành công; từ chối hoặc thu hồi quyền có hiệu lực; không mất bản gốc. |
| **M4 — Bản ứng viên ổn định** | Tuần 7–8 | ARC-01, QA-03, REL-03 | Bản đóng gói qua kiểm thử hồi quy, nâng cấp, quay lui và dùng thử. Phát hành công khai có điều kiện riêng ở mục 09. |
| **M5 — Đọc bài và kiểm chứng** | Tuần 9–12 | EVID-01, RUN-04, ARC-02 | Chọn được câu → bằng chứng đúng phiên bản; retry không lặp bước hợp lệ; không thay đổi cách trừ quota. |
| **M6 — Duy trì** | Tháng 4–6 trở đi | EVID-02, DATA-04 nếu cần, OPS-01 | Từng tính năng có số đo trước/sau, không đánh đổi khả năng phục hồi hoặc quyền riêng tư. |

### Điều phối ngay khi bắt đầu

- [ ] **BASE-00 · LEAD + QA.** Lập danh sách `git status --short -uall`, phân loại nguồn đang sửa, tệp chưa theo dõi, fixture được phép phân phối và dữ liệu riêng. Ghi lại SHA và danh sách thay đổi được chủ dự án chấp nhận. Không `git add .`, không reset/stash hàng loạt, không kéo toàn bộ `experiments/`, `output/`, `.env` vào bản nền. Không giao agent chỉ checkout `d89b72c` rồi tưởng đã có toàn bộ code hiện tại.
- [ ] **Lượt 1:** REL nhận REL-01; QA nhận QA-01; RUN viết ca đỏ RUN-01 trong **tệp test mới** `tests/test_run_summary_contract.py` và đề xuất cấu trúc đọc. Chưa sửa `research_quality_data.py` khi REL còn tách benchmark. Ca đỏ được lưu trên nhánh công việc, không ghép một mình làm hỏng nhánh tích hợp.
- [ ] **Lượt 2:** REL nhận REL-02; QA dựng hai job QA-02; DATA chuẩn bị test hai tiến trình trong `tests/test_profile_writer.py`. LEAD kiểm tra giao diện của bộ đọc, điểm khởi tạo và các tệp dùng chung trước khi ghép.
- [ ] **Sau M1:** RUN xử lý RUN-01 → RUN-02 → RUN-03; UI làm UI-01 rồi UI-02; DATA hoàn thiện DATA-01. Được chuẩn bị test của mốc sau, không công bố mốc trước đã đạt khi chưa có biên bản.

**Quy tắc tránh ghi đè:** bàn giao `ui_main.py` từ REL-02 → UI-01 → UI-02 → phần tích hợp PRIV → ARC-01; `research_quality_data.py` từ REL-02 → RUN-01 → EVID-01; `crew.py` từ REL-02 nếu cần → RUN-02 → PRIV-02 → ARC-01/02; `crew_state.py` từ RUN-03 → DATA-03 → RUN-04. DATA sở hữu `storage.py`, RUN gọi qua giao diện đã thống nhất. REL sở hữu danh sách đóng gói: mọi module runtime mới phải được REL kiểm tra trong **cùng PR**, không chờ tới cuối. Nếu trùng tệp ngoài kế hoạch, dừng phần chồng lấn và báo LEAD.

<a id="contracts"></a>

## 03. Hợp đồng kỹ thuật cần chốt trước khi sửa

**Đây là thiết kế đề xuất**, không phải mô tả các lớp đã tồn tại. Bắt đầu bằng module nhỏ trong `core/`, giữ đường gọi cũ qua bộ chuyển đổi. Không di chuyển hàng loạt 112 module, không thêm server chỉ để tách lớp.

| Thành phần | Phải làm | Không được làm |
|---|---|---|
| Qt / `LabsPresenter`, `RunsPresenter` | Hiển thị trạng thái, nhận thao tác, dùng đúng kết quả theo `run_id` và lần mở | Tự phân tích lại JSON nghiệp vụ, đọc toàn bộ artifact trên luồng UI |
| `RunCoordinator` | Chuẩn bị, bắt đầu, dừng, duyệt, tiếp tục, kết thúc; gọi DAG hiện có | Phụ thuộc widget, lấy câu hỏi mới từ Setup khi resume |
| `RunSpec`, `RunSummary`, quy tắc quyền và ngân sách | Biểu diễn dữ liệu bất biến, kiểm tra điều kiện, phân biệt dữ liệu đủ/thiếu | Import Qt, HTTP, benchmark hoặc đọc kho mặc định khi import |
| `ArtifactStore`, `RunIndex`, `ModelGateway`, nguồn tìm kiếm | Ghi/đọc có giới hạn, kiểm tra quyền lúc gửi, xử lý hủy và timeout | Cấp quyền mới, biến lần gửi không rõ kết quả thành lần chưa tốn ngân sách |
| Công cụ dev / benchmark | Gọi nghiệp vụ chung để đo, kiểm tra fixture và chấm bài | Được runtime import ngược, quyết định chất lượng bài của người dùng |

### A. `RunSpec` — hợp đồng trước khi bắt đầu

- Có phiên bản; gồm định danh workspace, workflow, `task_kind`, câu hỏi hiệu lực, định danh và phiên bản project nếu có, danh sách đầu vào kèm dấu vết nội dung, tham chiếu phê duyệt/quyền, nguồn chat nếu dùng, chế độ tìm kiếm, giới hạn từ/request/token/thời gian, vai trò model, cổng duyệt và chính sách lưu. Không chứa API key. Dùng giá trị bất biến cả trong danh sách lồng nhau.
- **Chỉ chuẩn bị một lần** cho mỗi bản xem trước. Start sử dụng đúng đối tượng đã hiển thị. Nếu nội dung, workspace, người nhận, ngân sách hay quyền đổi, hủy bản xem trước và yêu cầu xác nhận lại. API key được lấy tại biên thực thi. Việc giữ một tham chiếu quyền không thay thế kiểm tra quyền hiện hành.
- Resume tạo lệnh từ checkpoint đã xác minh, **không** lấy câu hỏi/giới hạn từ bản nháp hiện tại. Nếu không đủ thông tin để tiếp tục an toàn, vẫn cho xem báo cáo cũ và nêu lý do.

### B. `RunSummary` — một cách đọc cho Worker, Runs, Quality và báo cáo

| Nhóm | Quy tắc đọc, ghi và tương thích |
|---|---|
| Nhận dạng | `summary_version`, `run_id`, `attempt_id`, `commit_id` cho lần ghi kết quả, workflow, loại bài, câu hỏi, thời điểm. Chuyển `id` cũ khi đọc. Không tự ghi phiên bản mới vào run lịch sử. |
| Thực thi | Đọc `execution_status` của nguồn phù hợp: `run.json` cho Labs thông thường; `engine_result.json` cho lượt engine. Giữ `status` cũ để tương thích. `needs_review` một mình không chứng minh đã chạy xong. Nếu không xác định, hiển thị `unknown`. |
| Bản thảo | `readiness.state`, lý do, `pending_gates`, dấu vết phiên bản báo cáo và mức bao phủ kiểm chứng. Nếu nội dung đổi, phán định cũ mất hiệu lực. `publication_ready` vẫn là `false`. |
| Mức dùng | Tách `logical_calls`, `confirmed_http_attempts`, `reserved_requests`, `actual_tokens`, `usage_complete`, hạn mức còn lại. Dùng receipt của `production_usage` và đối chiếu `10_usage.json.totals` / `attribution`; không cộng hai nguồn. Không dùng quota cả ngày để đo một run. |
| Mức tin cậy | Ghi nguồn từng số liệu và cảnh báo `missing`, `partial`, `conflict`, `stale`. Chỉ hiển thị tổng token xác nhận khi đủ số liệu. Xung đột cùng phạm vi thì không chọn số thuận lợi hơn. Dữ liệu không hợp lệ không nâng trạng thái duyệt. |
| Lưu trữ | Tách `save_failed` của kết quả chính và các cảnh báo phụ như `index_pending`, `header_pending`, `usage_report_pending`. Giữ thư mục có thật và phần sử dụng đã biết. Những cờ phụ do lớp kết quả trả về hoặc đối soát lại, không sửa ngược bản ghi gốc chỉ để cập nhật chỉ mục. |

Giữ bộ đọc cũ trong giai đoạn chuyển tiếp; không tăng `schema` của mọi tệp cùng lúc. [Bộ đọc Quality](../python-app/core/research_quality_data.py) hiện giới hạn loại, kích thước và phiên bản. Adapter mới phải giữ các kiểm tra này. Phiên bản chưa hỗ trợ chỉ được xem phần đã xác minh, không Resume hoặc ghi đè.

### C. Thứ tự lưu và khôi phục

1. Xác định kết quả của DAG, tình trạng duyệt, mức dùng và artifact bắt buộc **theo trạng thái**. Một run đang chờ duyệt có thể chưa có báo cáo; một run tuyên bố có báo cáo phải chứng minh được đúng bản. Không báo đã lưu khi dữ liệu bắt buộc thiếu.
2. Ghi các thành phần chính có liên kết phiên bản, sau đó ghi nguyên tử `run.json` làm mốc xác nhận của lần kết thúc. Checkpoint và biên nhận ngân sách vẫn phải lưu trong lúc chạy. Không giả định nhiều lần đổi tệp nguyên tử là một giao dịch chung. Nếu tắt máy giữa chừng, phát hiện phiên bản lệch, cho xem bản còn hợp lệ và yêu cầu phục hồi.
3. Sau mốc xác nhận, tạo hoặc cập nhật `run_header.json`, báo cáo sử dụng, chẩn đoán, chỉ mục và tài liệu phụ. Nếu một thành phần chưa xong, ghi cảnh báo theo loại; tuyệt đối không gọi lại mô hình để sửa metadata. Không để `run.json` khẳng định tệp phụ đã có khi chưa ghi được.
4. Khi mở lại, đối chiếu bản ghi với các thành phần phụ, dựng lại **chỉ khi có quyền ghi**, theo cùng `run_id`/`attempt_id`/`commit_id`. Chạy sửa chữa hai lần vẫn chỉ có một kết quả. Giữ `context/resume.json` là chỉ dẫn tiếp tục nhỏ; `run_header.json` chỉ phục vụ danh sách, không phải giấy phép Resume.

<a id="release"></a>

## 04. M1 — Gỡ chặn phát hành mà không hạ chuẩn

### REL-01 · R2 · Danh sách nguồn phát hành — REL, sau BASE-00

- [ ] Đối chiếu [checker](../python-app/tools/check_release_inputs.py), [manifest](../python-app/tools/write_build_manifest.py), [build](../python-app/build_exe.ps1) và Git. Với 15 đầu vào chưa được theo dõi: 9 module, 4 tệp `.in`/lock, 2 helper; xác định nguồn hợp lệ, chủ sở hữu và cách đưa vào Git. Kiểm tra riêng [workflow Windows](../.github/workflows/ai-labs-windows-build.yml). Thiếu quyền phân phối thì báo chặn, không lấy tệp tạm từ máy khác.
- [ ] Phân loại 9 module chưa có trong roster: `bookmark_library`, `crew_claim_batch`, `crew_editorial`, `crew_entailment`, `free_model_pool_ui`, `loading_skeleton`, `news_feeds`, `news_social`, `news_social_ui`. Nếu cần ở runtime, khai báo rõ và kiểm tra việc vắng mặt ngay từ đầu. Cập nhật cả `ENTRY_INPUTS` độc lập ở [test inventory](../python-app/tests/test_ai_build_inventory.py). Không thay roster bằng quét những gì tình cờ còn trên đĩa. Manifest có hash không chứng minh đầu vào đã nằm trong Git.
- [ ] **Đạt:** từ checkout sạch, đầu vào bắt buộc không thiếu, không chỉ có trên máy dev. Thử bỏ một module khởi động ở cây nguồn giả phải báo đúng tệp và dừng trước cài đặt. Chạy lại bộ kiểm tra inventory, manifest và lệnh build giả. REL-01 riêng lẻ **không** đủ đóng R1.

### REL-02 · R1 · Hai PR sửa phụ thuộc phát hành — REL, RUN duyệt, sau REL-01

**02a — Cắt phụ thuộc benchmark.**

| Vị trí | Cách xử lý bắt buộc |
|---|---|
| [crew_bench.py](../python-app/core/crew_bench.py) | Giữ `measure_run()` cho chẩn đoán của `Crew.run()`. Chuyển `inspect_benchmark()` và phụ thuộc đọc benchmark sang phần dev. |
| [pipeline_bench_ui.py](../python-app/benchmarks/labs/pipeline_bench_ui.py), [ui_main.py](../python-app/core/ui_main.py) | Đưa panel, dataset và worker chuyên benchmark ra ngoài cây runtime. Cho entrypoint dev đăng ký tính năng. Bản thường không tạo panel, không để tham chiếu lỗi khi bật trạng thái bận, Stop hoặc đóng cửa sổ. Không xóa nhầm trang so sánh model độc lập. |
| [research_documents.py](../python-app/core/research_documents.py), [research_engines.py](../python-app/core/research_engines.py) | Tách `resource_match` và `frozen_search` nếu runtime cần, để benchmark gọi lại cùng hàm thuần. Test cùng corpus cho cùng thứ tự, điều kiện so khớp và kết quả. |
| [research_quality_data.py](../python-app/core/research_quality_data.py), [research_quality_ui.py](../python-app/core/research_quality_ui.py) | Tách đọc `row.json` của benchmark và so sánh ablation sang dev. Giữ đọc run thường, review nguồn và so sánh engine phù hợp. Thư mục benchmark trong bản thường phải được báo không hỗ trợ, không bị nhận nhầm là run trống. |

- [ ] Cập nhật caller, test, tài liệu, roster và manifest trong cùng thay đổi tương ứng. Giữ CLI benchmark hoạt động ở môi trường dev. Kiểm tra lại CLI `inspect`, `test_pipeline_bench_ui.py`, `test_labs_evaluation.py`, `test_engine_comparison.py` và `test_research_benchmark_pipeline.py`. Không dùng import động để né kiểm tra, không đưa dataset/judge vào EXE, không chỉ ẩn nút.
- [ ] **Đạt phần a:** cả 6 tệp qua kiểm tra nguồn riêng. Trên cây giả không có `benchmarks/`, mở Labs, chạy DAG giả, xem Quality, so sánh được phần runtime, đóng bình thường. Trên bản dev, kiểm tra benchmark vẫn chạy. Dùng test cố ý thêm import bị cấm trong fixture để chứng minh checker vẫn từ chối.

**02b — Khai báo tường minh phụ thuộc Orchestra.**

- [ ] Trong [install_adapters](../python-app/tools/orchestra_worker/adapter.py#L273), thay việc ghép tên module khi import bằng bốn đích cố định hiện có, sau khi cài lớp tương thích. Giữ nguyên kiểm tra nguồn upstream, không sửa mã upstream và không nới checker. Adapter đổi thì [adaptation_identity()](../python-app/core/orchestra_jobs.py#L10) đổi: không dùng manifest runtime cũ; chuẩn bị lại trong môi trường được duyệt trước khi bật tích hợp này.
- [ ] **Đạt phần b:** [test import động](../python-app/tests/test_ai_build_boundaries.py#L164) vẫn từ chối phụ thuộc không khai báo; [test import Orchestra](../python-app/tests/test_orchestra_live_contract.py#L12) nạp được đồ thị thật mà không gọi provider. Không coi đó là bằng chứng đã chạy container. **Đóng REL-02** chỉ khi preflight toàn gói trả 0; nếu hiện lỗi tiếp theo, lập ca tái hiện mới, không bỏ qua.

### QA-01 · R2 · Test không phụ thuộc máy cá nhân — QA, sau BASE-00

- [ ] [Measurement](../python-app/tests/test_article_measurement_receipt.py): bỏ nạp `verify_article_measurements.py` từ thư mục thí nghiệm ngay khi thu thập. Đưa logic dùng chung được phép phân phối vào module được quản lý phiên bản; tạo bộ số liệu tổng hợp nhỏ có phép tính độc lập, đủ **1 ca đúng và 6 dạng sai** như test hiện tại. Không dùng chính đầu ra của hàm cần kiểm tra làm đáp án.
- [ ] [MT-Bench](../python-app/tests/test_mt_bench_pipeline.py) và [retry](../python-app/tests/test_retry_from.py): tách phần cần thiết từ `run_mt_bench.py`, `review_mt_bench.py`, `recover_ref_reviews.py`, `run_lab.py` khỏi đường dẫn `experiments/`. Dùng fixture câu hỏi nhỏ có nguồn và quyền sử dụng rõ. Giữ phép kiểm tra danh tính dữ liệu chuẩn trong job tích hợp khi cần corpus thật, không thay hash chuẩn bằng hash mẫu.
- [ ] Giữ bộ đo lịch sử riêng, nhận đường dẫn gốc tường minh, kiểm tra manifest và từng đầu vào; không dựa vào đường dẫn cố định trên máy cá nhân, không sửa receipt cũ. Thiếu dữ liệu thì job lịch sử báo `blocked` khi được yêu cầu, không báo đạt. Test ngoại tuyến mặc định vẫn phải bắt các lỗi cùng loại.
- [ ] **Đạt:** thu thập test không lỗi; nhóm measurement/MT-Bench/retry độc lập vẫn chạy khi đổi tên thư mục và không có dữ liệu riêng. Giữ [bộ hồi quy legacy trong tiến trình con](../python-app/tests/test_legacy_script.py). QA lập bảng ca cũ → ca thay thế, tránh mất độ bao phủ.

### QA-02 · Hai job độc lập — QA + REL, ghép sau REL-02 và QA-01

- [ ] Kiểm thử trong môi trường chỉ cài lock. `pydantic` và `tqdm` xuất hiện ở upstream Orchestra nhưng chưa có trong lock kiểm thử. Xác nhận trên môi trường trắng rồi bổ sung phụ thuộc test và tạo lại lock có hash; không lấy gói có sẵn trên máy dev làm bằng chứng. Giữ [test thứ tự cổng CI](../python-app/tests/test_ai_review_followup.py#L49) nhưng kiểm trong từng job thay vì dựa vào vị trí `pip install` đầu tiên của cả YAML.
- [ ] **Job A – ứng dụng:** cài theo lock kiểm thử, chạy thu thập, toàn bộ test offline và `validate` hai benchmark. Cô lập hồ sơ, chặn mạng trong bước chạy test, lưu tên test lỗi, số bỏ qua và lý do. Không phụ thuộc job B.
- [ ] **Job B – Windows** kiểm tra đầu vào trước cài đặt, PowerShell giả, danh mục tệp và các giới hạn đóng gói trên checkout mới. Không tạo EXE trong job này.
- [ ] **Đợt cuối sau R5** chạy thủ công với `roadmap_complete` được xác nhận. Khi cả hai job đạt trên cùng SHA, `windows-exe` dựng hai dạng gói, kiểm manifest và nội dung archive, chạy `--selftest`, mở và đóng EXE với hồ sơ trống. Kiểm tra riêng đúng dạng gói sẽ phân phối.
- [ ] **Đạt:** cả hai job bắt buộc trên cùng SHA, lỗi B vẫn có kết quả A. Không dùng `continue-on-error` để phát hành; danh sách bỏ qua có lý do, chủ và môi trường chạy bù. Phép kiểm tra bắt buộc bị bỏ qua không được tính là đạt. Cập nhật hướng dẫn build sau khi có bằng chứng thực tế.

<a id="correctness"></a>

## 05. M2 — Sửa bốn lỗi từ Setup tới báo cáo

### RUN-01 · C2 · Không mất token hoặc nhầm trạng thái — RUN, ghép sau REL-02

- [ ] Tạo `core/run_summary.py` và adapter đọc theo mục 03B. Đợt đầu thay **reader** trước, không đổi writer. Tận dụng [crew_usage.py](../python-app/core/crew_usage.py) và [run_budget.py](../python-app/core/run_budget.py) để dùng chung cách xác nhận HTTP. Giữ giao diện dict cho caller cũ; `usage.requests` phía Quality phản ánh lượt gửi đã xác nhận, không phải số slot đặt chỗ.
- [ ] Nối `read_quality()` và [panel Quality](../python-app/core/research_quality_ui.py) vào cùng kết quả. Không để cảnh báo index làm mất trạng thái duyệt còn hiệu lực. Không thay đổi hạn mức để sửa lỗi hiển thị.
- [ ] **Đạt:** cả 3 ca mục 01, thêm 1 lần gọi logic có 2 lần gửi, run bị ngắt có bản thảo, nguồn engine, run cũ không có usage, số liệu xung đột. Kiểm tra cả JSON, dict và nội dung hiển thị. Điểm bám: [test transport](../python-app/tests/test_crew_usage_transport.py), [test Quality UI](../python-app/tests/test_research_quality_ui.py). Mẫu test thực thi ở mục 08.

### RUN-02 · C3 · Không báo hỏng nghiên cứu vì hỏng lịch sử — RUN, sau RUN-01

- [ ] Tách đoạn cuối [Crew.run](../python-app/core/crew.py#L3077) thành bước lưu kết quả chính và các bước phụ theo mục 03C. Hiện chẩn đoán chạy trước `run.json`; `_write_usage()` đã bắt lỗi riêng, `save_crew_run()` thì chưa. Phân loại đúng lỗi, không bọc toàn bộ `run()` bằng một `except` trả thành công.
- [ ] [CrewWorker](../python-app/core/workers.py#L174) phát đúng một kết quả, giữ `dir`, số đã quan sát, trạng thái chạy và lý do lỗi. UI hiện “Đã lưu báo cáo; chưa cập nhật lịch sử”, có **Mở thư mục** và **Cập nhật lại lịch sử**; thao tác thứ hai không đi qua Start. Trường hợp chưa có dữ liệu đo dùng `null`, không tạo số 0 giả.
- [ ] **Đạt:** dùng DAG giả với worker thật; lần lượt gây `OSError` ở ghi `run.json`, diagnostics, usage phụ và index. Lỗi chính không cập nhật chỉ mục, không che bản hợp lệ trước đó. Lỗi phụ giữ kết quả `complete`, 1 HTTP, 123 token. Khởi động lại, sửa chỉ mục 2 lần chỉ có 1 bản ghi, 0 lần gọi model mới. Thử tắt giữa ghi chính và ghi phụ; checkpoint hỏng phải dừng riêng. Bám [test workflow](../python-app/tests/test_semi_autonomous.py) và [test lưu checkpoint](../python-app/tests/test_long_run.py).

### RUN-03 · C4 · Tách metadata của run dài — RUN, sau RUN-02

- [ ] Sinh `run_header.json` từ `RunSummary`, mục tiêu **≤ 16 KiB**. Chứa ID, phiên bản, nhãn câu hỏi có giới hạn, loại bài, thời gian, trạng thái, mức dùng gọn và cờ có báo cáo. Không chứa `steps`, prompt, nội dung nguồn, danh sách receipt hoặc đường dẫn tuyệt đối. Câu hỏi dài phải có dấu hiệu rút gọn; mở chi tiết đọc bản thật.
- [ ] Nếu header thiếu, khác lần ghi hoặc lỗi, đọc có giới hạn trong tác vụ nền; vượt ngưỡng an toàn thì hiện lý do, không giả là run trống. Thư mục chỉ đọc không bị ghi lại. Khi [retry_from](../python-app/core/crew_state.py#L293) đổi lần thử, lưu trữ hoặc vô hiệu hóa header, diagnostics và `10_usage.*` cũ **kể cả retry reviewer**; giữ đúng sổ ngân sách tích lũy.
- [ ] **Đạt:** 95 sự kiện × 1.450 ký tự với `run.json` > 128 KiB vẫn hiện đúng câu hỏi, loại bài, trạng thái. Mở lại khi header chưa tạo, hỏng, có ID cũ, sau retry và khi chỉ có checkpoint. Không tăng ngưỡng 128 KiB để che lỗi.

### UI-01 · C1 · Câu người dùng thấy là câu được chạy — UI, sau REL-02, RUN duyệt adapter

- [ ] Tại [Labs Setup](../python-app/core/labs_ui.py), [Materials](../python-app/core/research_materials_ui.py) và [MainWindow](../python-app/core/ui_main.py#L3053), giữ nháp riêng theo workspace và workflow: câu hỏi, tệp chọn, chat và nguồn chờ chuyển. Khi dùng project, hiển thị câu hỏi của project chỉ đọc, có **Edit in Materials**. Bỏ liên kết hoặc trở về workflow cũ thì lấy lại đúng nháp.
- [ ] Chuẩn hóa sự kiện nạp project: `projectChanged` hiện phát trước khi `use_project` được bật. Không mở khóa vô điều kiện khi `_on_crew_done()` chạy; không để `inputsChanged` hiện tệp của A ở B. Cùng một đường kiểm tra cho Enter, click và đổi workspace. Cho sửa Materials chưa lưu xong rồi mới cho Start.
- [ ] Dùng `RunSpec` mục 03A từ preview đến `CrewWorker`. `literature_synthesis` → `survey`; `paper_from_existing_results` → `paper`, không tìm kiếm ngoài. Không tự truyền `research_mode` khi không có `project_file`. Cả hai mặc định không thực thi thí nghiệm; duy trì bốn mốc duyệt và đúng hai trường Limits của v1.
- [ ] **Đạt:** dùng [LabsWindow và FakeCrewWorker](../python-app/tests/test_labs_ui.py) bắt tham số với **hai câu khác nhau**, rồi test thêm đường qua Materials thật. A → B → Start → hoàn tất/lỗi → A; đổi B sang C; đổi workspace; mở Resume khi Setup đang có A. So cả câu, tệp, chat, trần gọi và loại bài. Không lẫn A vào B, không mất A. Dữ liệu sửa sau preview phải bị chặn trước worker.

### UI-02 · C3/C4 · Runs không phụ thuộc kích thước báo cáo — UI, sau UI-01 và RUN-03

- [ ] Phân biệt chỉ mục `crew_runs` giữ 20 mục gần nhất với [Runs](../python-app/core/ui_main.py#L3312) đang lấy tối đa 100 thư mục. Phân trang, lọc theo dự án/trạng thái; tìm được run cũ hơn cả hai giới hạn. Dùng header cho danh sách, không lấy `store.json` làm danh sách đầy đủ.
- [ ] [Artifacts](../python-app/core/ui_main.py#L4388) chỉ đọc nội dung khi mở, tải theo giới hạn trên worker. Khi chuyển run hoặc đóng trang, hủy hoặc bỏ callback không khớp `(run_id, attempt_id, selection_id)`. Liên kết cảnh báo và thao tác phục hồi của RUN-02. Trạng thái có chữ, không chỉ dựa vào màu.
- [ ] **Đạt:** trên 250 run giả, tìm và mở được mục 1, 101, 250. Đo số lần đọc: mở danh sách không đọc nội dung artifact; chọn A rồi B khi A trả chậm không ghi vào B. Thử bàn phím và Qt ở 1000×760, 1280×720, 1440×900. So `Runs`, `Quality`, `Report` cùng bản kết quả sau khi đóng/mở app.

<a id="data"></a>

## 06. M2–M3 — Không mất dữ liệu, không gửi ngoài phạm vi đã duyệt

### DATA-01 · D1 · Một tiến trình ghi trên mỗi hồ sơ — DATA, sau M1

- [ ] Chọn đúng hồ sơ `ResearchLab` hoặc hồ sơ cũ `AILabs`/`NewsReports` **trước** khi tạo lock/cache. [app.py](../python-app/app.py) import UI từ đầu; [budget.py](../python-app/core/budget.py#L1012) có `BUDGET = Budget()` khi import. Dời phần nạp trạng thái sang sau bước nhận khóa; chỉ thêm khóa trong `main()` mà giữ import cũ là chưa đủ.
- [ ] Dùng một cơ chế khóa liên tiến trình theo đường dẫn hồ sơ đã xác định, ưu tiên thử `QLockFile`. Dùng chung cho GUI, CLI có ghi, công cụ dev và `--selftest`; giữ đến khi worker kết thúc. Xử lý đường thoát riêng của self-test. Nếu bận thì từ chối ghi trước khi nạp snapshot; không chủ động xóa khóa còn hoạt động. Duy trì khóa trong tiến trình và [ghi nguyên tử](../python-app/core/atomic_io.py).
- [ ] Rà luồng ghi ngầm: chuyển dữ liệu credential cũ, lịch sử chat, bookmark, quota và [lessons.json](../python-app/core/crew_lessons.py). Hai hồ sơ khác nhau vẫn có thể chọn cùng workspace: cần khóa ghi workspace riêng cho sửa project, cấp quyền và thay đổi run, không dùng khóa này cho mọi lần lưu setting. Chốt thứ tự lấy/nhả khóa, không giữ khóa chờ thao tác người dùng trong giao dịch ngắn.
- [ ] **Đạt:** đồng bộ 2 tiến trình tại cùng một điểm, lặp 30 vòng GUI/CLI. Chỉ một bên được ghi tại một thời điểm; bên bị từ chối mở lại, đọc giá trị mới rồi ghi thành công. Không mất cập nhật hoặc trừ quota lặp. Thử thoát bất thường, tự kiểm tra, 2 hồ sơ khác nhau và hồ sơ legacy. Mở rộng [storage integrity](../python-app/tests/test_storage_integrity.py), [branding](../python-app/tests/test_research_labs_branding.py), [quota](../python-app/tests/test_quota.py).

### DATA-02 · Sao lưu trước, tách cache sau — DATA, sau DATA-01, chia 2 PR

1. **02a — Sao lưu và nhập thử.** Dừng ghi, lập manifest có phiên bản, đường dẫn tương đối, kích thước và SHA-256 cho dữ liệu cần phục hồi: workspace kể cả run cũ, cấu hình được phép, chat, bookmark, quota theo ngày/phạm vi và lessons. Không sao chép khóa, `.env` hoặc kho credential; không xuất thô JSON cũ có thể chứa bí mật. Gói backup là dữ liệu riêng, không phải gói chẩn đoán. Khôi phục vào thư mục trống, kiểm tra trước chuyển đổi. Không xóa lịch sử chưa chuyển hết; có test trên 40 mục cũ và vượt giới hạn chat. Giữ bản gốc khi gặp trường lạ hay hết dung lượng.
2. **02b — Cache riêng, có hạn.** Tách cache khám phá khỏi [storage.py](../python-app/core/storage.py#L460). Ngưỡng ban đầu đề xuất: 64 MiB hoặc 1.000 mục, áp dụng ngưỡng chạm trước, TTL theo nguồn, dọn mục cũ ít dùng. Giữ fallback offline có hạn và đánh dấu dữ liệu cũ. `get_bookmark_library()` có thể cần cache đã hết hạn để khôi phục thẻ: ghi bền `bookmark_entries` trước, giữ ID chưa giải được; không dọn bản gốc nếu chuyển lỗi. Không tính tài liệu nghiên cứu là cache.

- [ ] **Đạt:** khôi phục thử hai lần không nhân đôi; sau lỗi giữa chừng vẫn mở được bản trước. Với cache 0/5/20 MiB, lưu tùy chọn không tuần tự hóa cache; kiểm tra số byte ghi và thời gian ở mục 08. Bám [bookmark](../python-app/tests/test_saved_bookmark_library.py), [benchmark UI](../python-app/tests/test_bench_ui.py), [UI performance](../python-app/tests/test_ui_performance.py). Chỉ triển khai 02b khi 02a đã khôi phục thử thành công.

### DATA-03 · D2 · Mở bản sao và tiếp tục ở nơi mới — DATA, sau DATA-02a và RUN-03

- [ ] Tách **Open read-only** và **Restore as new run**. Chế độ xem không gọi `workspace.set_root()` nếu tạo cây thư mục, không cập nhật chỉ mục, grant hay checkpoint. Bao phủ cả [Resume](../python-app/core/crew_state.py#L144), [xác minh project](../python-app/core/research_project.py#L186) và [Authoring](../python-app/core/research_authoring_ui.py#L304), không chỉ chặn một nút.
- [ ] Thêm `workspace_id` vào metadata phiên bản mới, tách khỏi đường dẫn. Khi chuyển gốc A → B: hiển thị đường dẫn và ảnh hưởng, xác minh manifest, phiên bản workflow, project, input, checkpoint, phê duyệt, quyền hiện tại, ngân sách và thời gian còn lại. Bản cũ thiếu định danh chỉ cho xem cho đến khi có quy trình đối chiếu đủ dữ kiện. Không suy ra từ tên thư mục.
- [ ] Sau xác nhận, tạo nhánh có ID mới tại B, tham chiếu lần nguồn; giữ bản ở A bất biến, không tự thừa kế quyền chạy code hoặc gửi dữ liệu. Không gọi `retry_from()` để sao chép vì hàm này thay artifact tại chỗ. Bảo toàn các khoản đã dùng, khoản chưa quyết toán và thời gian đã tiêu.
- [ ] **Đạt:** khi A còn, khi A mất, khi B đổi byte, khi thiếu receipt, khi thu hồi quyền và khi trùng tên. Mở B không ghi về A. Từ chối phục hồi phải không thay nội dung, không gửi request. Kiểm tra qua [resume](../python-app/tests/test_research_project_resume.py), [budget](../python-app/tests/test_run_budget.py), [authoring](../python-app/tests/test_conference_authoring_ui.py). Sửa hướng dẫn sao lưu tại README sau khi kiểm thử.

### PRIV-01 · Xem trước và xác nhận dữ liệu gửi — PRIV, sau UI-01 và DATA-01

- [ ] Tạo bản xem trước từ **cùng phép chọn dữ liệu** với [backend](../python-app/core/crew_research.py) và [provider_projection](../python-app/core/research_sharing.py#L120). Không dùng riêng `start_options()` làm bằng chứng nội dung gửi: phần kiểm tra giao diện không có đủ nội dung snapshot. Cho biết người nhận, loại dữ liệu, tệp được chọn, dữ liệu dẫn xuất, tìm kiếm ngoài, trần gọi và nơi lưu. Không hiển thị bí mật.
- [ ] Tách duyệt nội dung, cấp quyền cho model, chia sẻ reviewer và công bố. Dùng một nơi cập nhật `research_sharing.json` có kiểm tra phiên bản cho Materials và Authoring. Tệp gắn nhanh và **Use in run** cũng phải được xem trước. Kiểm tra lại trước từng lần gửi, retry, resume và export; từ chối trước khi phát sinh lượt gửi mới. Thu hồi không thể lấy lại nội dung đã gửi đi trước đó.
- [ ] **Đạt:** tạo 2 tệp giả có chuỗi đánh dấu khác nhau, chỉ cấp 1 tệp cho đúng người nhận. Đối chiếu bản xem trước với payload adapter giả, gói [review](../python-app/core/research_reviews.py) và [công bố](../python-app/core/research_export.py) riêng. Đổi tệp, project, người nhận hoặc thu hồi giữa 2 lần gửi phải chặn lần sau; không mất grant mới khi hai panel cùng sửa. Dùng `project_fixture` và `offline_transport`; thêm biến thể `task_kind=paper` đúng đường UI thay vì chỉ dùng helper `research`. Mở rộng [test retry khi thu hồi](../python-app/tests/test_existing_results_pipeline.py#L110) và [test sharing](../python-app/tests/test_research_sharing.py).

### PRIV-02 · Tuổi thọ dữ liệu và chẩn đoán — PRIV, sau PRIV-01 và DATA-02a

- [ ] Đổi Remove thành **Remove from this run**. Hiển thị nơi lưu, dung lượng, tham chiếu và lý do giữ `notes/attached/`, `material-review-*`, `inputs/`, ngữ cảnh workspace/chat, `context/request-*`, checkpoint, nội dung bước trong `run.json`, lịch sử sửa và bản xuất. Bỏ chọn không xóa nguồn.
- [ ] Cho chọn lưu tối thiểu hoặc nhật ký đầy đủ với thời hạn rõ. Mặc định đề xuất cho run mới: không lưu prompt thô nếu không cần cho phục hồi; nếu bắt buộc giữ, nói rõ phần nào và vì sao. Không hứa “không lưu nội dung” khi checkpoint còn dữ liệu. Không áp dụng hồi tố hoặc tự xóa bản cũ. Tính năng dọn chỉ cho xem trước bản tạm không còn tham chiếu, kiểm tra lại khi xác nhận; chưa xác định được thì giữ.
- [ ] Gói hỗ trợ dùng danh sách trường được phép: phiên bản, mã lỗi, số đếm và ID thay thế. Xem trước, xuất cục bộ, không tự gửi. Không đưa câu hỏi, endpoint riêng, nội dung, đường dẫn thật hay credential vào gói. Bản phân phối phải mở được khi không có `.env` hoặc API key.
- [ ] **Đạt:** Attach → bỏ chọn → Validate lặp → hủy dọn → xác nhận dọn bản đủ điều kiện → mở lại/Resume. Không mất tệp nguồn, dữ liệu của run khác hay bằng chứng đã duyệt. Kiểm tra cả 2 chế độ lưu và các chuỗi đánh dấu trong gói hỗ trợ. Khi có nghi vấn, vô hiệu hóa tác vụ dọn nhưng giữ trang kiểm kê.

<a id="product"></a>

## 07. M4–M6 — Kiến trúc dễ bảo trì và tính năng đáng phát triển

### ARC-01 · Tách lớp theo luồng chạy — LEAD + RUN, sau M3

- [ ] Ghi lại hành vi trước khi tách bằng test mô phỏng các lệnh `prepare`, `start`, `approve`, `stop`, `resume`, `finalize`. Đưa từng lệnh vào `RunCoordinator` không phụ thuộc Qt. Giữ `CrewWorker` làm cầu nối QThread, `MainWindow` ghép trang, `LabsPresenter`/`RunsPresenter` quản lý trạng thái hiển thị. Không đổi thuật toán DAG và giao diện công khai trong cùng PR tái cấu trúc.
- [ ] Mỗi sự kiện có `run_id`, `attempt_id`, bước, số thứ tự và mã lỗi khi có. Tách thời gian chờ duyệt khỏi thời gian xử lý. Không ghi nội dung riêng vào sự kiện tổng hợp. Giữ một quyết định hợp lệ cho đúng phiên bản nội dung; đổi nội dung phải duyệt lại. Khi chưa có quyết định thì tiếp tục chờ hoặc tạm dừng, không tự chấp nhận.
- [ ] Dùng kiểm tra import trong CI để cấm lớp nghiệp vụ mới phụ thuộc Qt, adapter HTTP và benchmark; chặn phát sinh cặp phụ thuộc hai chiều mới. Con số 42 cặp trong review chỉ là mốc đo, không phải 42 lỗi. **Đạt:** chạy hai luồng qua coordinator với đồng hồ, kho và model giả mà không tạo `QApplication`; test Qt riêng xác nhận kết quả và thao tác Stop/Resume không đổi.

### EVID-01 · Chọn câu để xem bằng chứng — EVID + UI, ưu tiên đầu tiên sau M4

**Lợi ích:** người viết xác minh một nhận định ngay trong Review, không tự dò nhiều tệp JSON. Làm bản chỉ đọc trước, chưa thêm agent AI hay tự động sửa bài.

- [ ] Đọc `08_report.md`, `08d_article_audit.json`, `evidence_ledger.json`, quan sát định lượng và quyết định hiện có. Dùng [claim/quote span](../python-app/core/crew_evidence.py#L540), `claim_ref`, `source_id`, `source_sha256` và [finding_target](../python-app/core/research_quality_data.py#L170). Dùng audit của đúng bản thảo cuối; không giả định ledger của tài liệu trước đó có cùng vị trí.
- [ ] Từ một câu mở toàn bộ nguồn liên quan, đoạn trích hoặc hàng số liệu, đơn vị, phạm vi abstract/toàn văn/quan sát, phán định và lý do. Phân biệt “tìm thấy đoạn trích” với “đoạn trích hỗ trợ kết luận”. Có bộ lọc mâu thuẫn, chưa chắc, chưa đánh giá và hết hiệu lực. Tránh lấy lần xuất hiện đầu tiên của câu trùng; kiểm cả ký tự Unicode khi đổi từ vị trí văn bản sang vị trí Qt.
- [ ] Nếu hash đổi, giữ lịch sử cũ nhưng không tô sáng sai bản. Trường hợp không thể xác minh phải hiện lý do. Bước sau mới thêm ghi chú cục bộ gắn phiên bản; không biến ghi chú thành quyền gửi hay duyệt công bố.
- [ ] **Đạt:** bộ mẫu gán nhãn tay tối thiểu 30 ca, gồm câu lặp, nhiều nguồn, số giống nhau khác đơn vị, thiếu nguồn và đổi bản thảo. 100% ca xác định được mở đúng vị trí; 100% ca không còn hợp lệ hiển thị chưa xác minh, không tự nâng verdict. Đo thời gian tìm bằng chứng trên cùng 10 tác vụ có đảo thứ tự, mục tiêu giảm trung vị ≥ 30% so với dò thủ công. Báo riêng số người thử; không dùng chỉ số này để kết luận chất lượng khoa học. Bám [evidence integrity](../python-app/tests/test_evidence_integrity_pipeline.py) và [quantity binding](../python-app/tests/test_quantity_binding.py).

### RUN-04 · Chạy lại có chọn lọc và lịch sử bản thảo — RUN + UI, sau EVID-01 và DATA-03

- [ ] Trước khi chạy, liệt kê nút DAG giữ lại, nút làm lại, artifact sẽ lưu phiên bản, quyền cần xác nhận và ngân sách còn. Dùng [retry_from](../python-app/core/crew_state.py#L293) cho writer/reviewer đủ điều kiện; không viết engine retry thứ hai. Không mở đường chạy experiment cũ.
- [ ] Kiểm tra graph signature, predecessor, receipt và nội dung đang xem **trước khi** lưu trữ lại. Lần reviewer giữ nguyên bài đã chọn, lần writer tạo phiên bản mới, lịch sử nhận xét bất lợi không biến mất. So hai bản theo đoạn, số liệu và nguồn đã đổi.
- [ ] **Đạt:** [test retry](../python-app/tests/test_retry_from.py) cộng test từ UI chứng minh không gọi lại discovery khi đầu vào hợp lệ, không đặt lại quota, không dùng lại đánh giá cũ. Đầu vào đã sửa hoặc quyền hết hiệu lực → 0 lần gửi, bản cũ nguyên vẹn. So số request thật với chạy lại toàn bộ trên cùng fixture; không dựa vào số dòng log.

### ARC-02 · Tách `Crew.ask()` và dịch vụ ngoài — RUN, sau ARC-01, không ghép cùng PR đổi chất lượng bài

- [ ] Tách lần lượt: chọn model hợp lệ → chuẩn bị ngữ cảnh được phép → giữ hạn mức → gửi qua `ModelGateway` → quyết toán → đánh giá phản hồi. Tách adapter tìm nguồn khỏi [services.py](../python-app/core/services.py). Giữ chính sách model miễn phí, timeout, hủy, retry giới hạn và phân biệt quota ngày với hạn mức mỗi run.
- [ ] Giữ [công cụ JSON do ứng dụng điều phối](../python-app/core/crew_web_tools.py) qua cùng cơ chế kiểm tra quyền. Nếu thử giao thức tool mới, adapter không được tăng quyền. Mặc định không chạy thí nghiệm; trường hợp riêng cần đồng ý và môi trường cách ly sẵn sàng, không tự chuyển sang chạy trực tiếp trên máy người dùng.
- [ ] **Đạt:** với cùng chuỗi phản hồi giả (thành công, thiếu usage, timeout, giới hạn tần suất, hủy trước/sau gửi, retry), so số lần gửi, receipt, token, quyền, thời gian và lý do dừng trước/sau. Không gọi live trong bộ hồi quy. Bất kỳ chênh lệch trừ quota nào chưa giải thích được đều chặn ghép.

### EVID-02 và DATA-04 · Chỉ đầu tư khi có dữ liệu

| Đầu việc | Điều kiện khởi động và sản phẩm nhỏ nhất | Khi nào dừng |
|---|---|---|
| **EVID-02 · EVID** — thư viện nguồn theo workspace | Sau EVID-01, nối [Saved](../python-app/core/bookmark_library.py) với bản nguồn đã đọc. Tìm cục bộ theo DOI, tiêu đề, tác giả, năm; lập bảng nghiên cứu – phương pháp – số liệu – giới hạn, có liên kết bằng chứng. Đo top 5 trên 30 truy vấn gán nhãn; mục tiêu tìm được nguồn đúng trong ≥ 27 truy vấn. | Nếu không bảo toàn phiên bản, nhầm abstract với toàn văn hoặc tự dùng quyền từ run khác thì chưa mở tái sử dụng. Chưa cần vector DB. |
| **DATA-04 · DATA** — SQLite cục bộ có điều kiện | Chỉ khi sau tách cache vẫn vượt ngưỡng ghi ở mục 08 trên 2 đợt đo, hoặc có nhu cầu nhiều tiến trình ghi đã được duyệt. Chuyển chỉ mục trước, rồi chat; quota là bước riêng cuối. Dùng giao dịch, cập nhật theo phiên bản và giới hạn số lần thử. Artifact vẫn là tệp. | Không đặt DB điều phối trong thư mục đồng bộ. Chạy nhập thử, đối chiếu số lượng, ID, số dư theo ngày/phạm vi, thử gián đoạn và phục hồi. Sai 1 bản ghi bắt buộc thì chưa chuyển nguồn chính. Không duy trì hai nguồn ghi vô thời hạn. |

**Cải tiến trải nghiệm sau M4, cần duyệt thay đổi v1:** UI thử mở Labs lần đầu, những lần sau về trang gần nhất. Cho người dùng biết ngay cạnh Start họ còn thiếu tệp, phê duyệt hay model nào; bấm là đến đúng mục. Không tự chạy phép thử model để kiểm tra sẵn sàng. Nạp News khi người dùng mở trang. So với bản cũ bằng số thao tác từ lúc mở app đến khi có thể bắt đầu hai workflow; kiểm tra vẫn mở được báo cáo không cần key và không làm hỏng điều hướng bàn phím.

**Chưa làm trong bản ổn định:** chuyển sang web/microservice, đồng bộ đám mây mặc định, đổi framework, thêm hàng loạt agent tác vụ hoặc tự động công bố. Nếu cần cộng tác, kiểm chứng trước bằng gói phản biện có phiên bản và nhập lại quyết định. Chỉ mở dự án máy chủ khi đã có yêu cầu liên máy, xác thực tổ chức và thu hồi quyền tập trung.

<a id="verification"></a>

## 08. Cách kiểm tra và bằng chứng phải nộp

### Ca hồi quy RUN-01 có thể giao ngay

**Đã kiểm tra phần đỏ ngày 23/12/2026:** trích nguyên khối Python bên dưới thành tệp test trong bản sao tạm, chạy riêng bằng pytest trên mã hiện tại. **3/3 ca thất bại ở phép so sánh cuối**, khác biệt đầu tiên là `needs_review` thay vì `complete`. Các kiểm tra ở phía ghi đều đạt. Bản sao tạm không được đưa vào dự án. Khi thực hiện RUN-01, yêu cầu 3/3 đạt mà không nới assertion.

Đặt vào `python-app/tests/test_run_summary_contract.py` **khi triển khai**. Mẫu này kiểm tra hành vi công khai của reader, không đặt giả định rằng phải dùng đúng tên lớp mới. Chạy trên bản sao thử nghiệm không có `.env` hoặc dữ liệu thật.

```python
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.mark.parametrize("case, sent, tokens", [
    ("settled", 1, 123),
    ("missing_usage", 1, None),
    ("pending", 0, None),
])
def test_native_quality_preserves_execution_and_confirmed_usage(tmp_path, case, sent, tokens):
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality
    from core.run_budget import RunBudget

    budget = RunBudget()
    budget.reserve("req1", 200, 80)
    if case != "pending":
        budget.settle("req1", {"usage_complete": case == "settled",
                               "prompt": 83, "total": 40, "reasoning": 5})
    ready = {"state": "needs_review", "publication_ready": False}
    run = {"id": case, "execution_status": "complete", "status": "needs_review",
           "readiness": ready, "steps": [], "calls": sent, "tokens": tokens or 0,
           "production_usage": budget.snapshot()}
    usage = build_usage(run, run_dir=tmp_path)
    assert usage["attribution"]["confirmed_http_attempts"] == sent
    assert run["production_usage"]["actual_tokens"] == tokens
    for name, record in [("run.json", run), ("readiness.json", ready), ("10_usage.json", usage)]:
        (tmp_path / name).write_text(json.dumps(record), encoding="utf-8")
    result = read_quality(tmp_path)
    assert (result["execution_status"], result["quality"]["manuscript"],
            result["usage"]["requests"], result["usage"]["actual_tokens"],
            result["usage"]["usage_complete"], result["publication_ready"]) == (
                "complete", "needs_review", sent, tokens, case == "settled", False)
```

Giá trị `tokens or 0` bên trên mô phỏng bộ đếm thô cũ; chính **reader** phải biết rằng 0 thô không chứng minh số token thực bằng 0. Bổ sung ca thiếu toàn bộ receipt, ca xác nhận **đúng 0 token** và ca một HTTP đã quyết toán cộng một khoản còn treo để tránh sửa theo đúng ba mẫu.

### Lệnh chuẩn cho QA và REL

Chạy từ **thư mục gốc của checkout kiểm thử sạch**, trên Windows x64, Python 3.11, môi trường test riêng cài theo lock của PR. Dùng hồ sơ Windows thử nghiệm, `LOCALAPPDATA` riêng, không có khóa thật hoặc `.env` ở gốc hay trong `python-app/`. Tắt mạng trong lúc test/smoke và dùng adapter giả; biến tắt refresh **không** chặn mọi truy cập News/provider. Không dùng cấu hình người dùng đang làm việc. Dừng job nếu bất kỳ lệnh nào có mã thoát khác 0. Nếu tách nhiều bước CI, đặt lại biến môi trường và `working-directory: python-app` cho các lệnh sau `Set-Location` của job B.

```powershell
# Job A – sau bước cài dependency test đã kiểm hash
$env:QT_QPA_PLATFORM = 'offscreen'
$env:NEWSREPORTS_NO_AUTO_MODEL_REFRESH = '1'
python -I -B -X utf8 -m pytest python-app/tests --collect-only -q
python -I -B -X utf8 -m pytest python-app/tests -q --tb=short -rsf
python -I -B -X utf8 python-app/benchmarks/labs/benchmark.py validate
python -I -B -X utf8 python-app/benchmarks/research/benchmark.py validate
```

```powershell
# Job B – preflight phải đứng trước cài đặt; không chạy build trên hồ sơ thật
python -I -B -X utf8 python-app/tools/check_release_inputs.py --root python-app
Set-Location -LiteralPath .\python-app
.\tests\test_ai_windows_build.ps1
python -m pip install --disable-pip-version-check --require-hashes -r requirements-win-test.lock.txt
# Giữ cả bước chuẩn bị thư mục tạm của workflow hiện tại trước các runner.
python -I -B tests/run_ai_review_followup_offline.py
python -I -B tests/run_ai_build_inventory_offline.py -k inventory
python -I -B tests/run_ai_build_inventory_offline.py -k boundaries
python -I -B tests/run_ai_build_boundaries_cli_offline.py
.\build_exe.ps1 -FastStart
```

`validate` chỉ kiểm tra fixture. Đánh giá khả năng viết cần [quy trình đánh giá riêng](../python-app/benchmarks/labs/README.md), nguồn đóng băng, ngân sách được chủ dự án cho phép và người đọc độc lập. Ghi mọi lần thất bại. Không chạy model thật, Docker, phân phối EXE hay ký bản phát hành chỉ vì có kế hoạch này.

### QA-03 · Ma trận nghiệm thu bản ứng viên — QA, sau M3 và ARC-01

| ID | Tình huống phải chạy | Kết quả chấp nhận |
|---|---|---|
| AT-01 | Checkout mới không có tệp của máy dev, Windows sạch, thiếu key | Hai job đạt. Mở/đóng bình thường, đọc báo cáo cũ được, hành động cần key hướng đến Settings, không tự gọi model. |
| AT-02 | Hai workflow, đổi project và workspace, Enter/click, resume | Câu hỏi và giới hạn đúng từ Setup đến worker; không lẫn tệp. Bốn mốc duyệt đúng nội dung, timeout không tự duyệt, thay nội dung phải duyệt lại. |
| AT-03 | Dừng ở từng mốc, khởi động lại, hết hạn mức khi còn bước duyệt thuần người | Khôi phục đúng bước; không lặp bước hợp lệ. Cho duyệt khi không cần gọi thêm model; không phát sinh HTTP vượt trần. |
| AT-04 | 3 ca mục 01 + retry hai lần gửi + lỗi ghi chính/phụ | Worker, Quality, Runs, báo cáo đồng nhất theo cùng phạm vi đo. Không tính reasoning hai lần, không mất số liệu đã xác nhận. |
| AT-05 | 250 run, run lớn, đổi lựa chọn nhanh, artifact chưa mở | Tìm được mọi run, callback cũ bị loại, không đọc nội dung trước khi cần, không treo thao tác Stop. |
| AT-06 | 2 tiến trình, hết dung lượng, đóng bất thường, nâng cấp hồ sơ cũ | Không mất ghi đã xác nhận; khôi phục bản hợp lệ; không tự reset quota, xóa lịch sử hoặc đổi hồ sơ. |
| AT-07 | Backup → B khi A còn/mất; B đổi dữ liệu; Authoring mở bản sao | Chỉ xem mặc định, không ghi ngược A; bản hợp lệ tạo nhánh sau xác nhận. Bản sai không được chạy. |
| AT-08 | Thu hồi giữa retry, đổi người nhận, gói hỗ trợ, xuất cục bộ và xuất công bố | Không có dữ liệu ngoài phạm vi trong payload/gói; không gọi thêm khi bị từ chối. Lưu PDF nội bộ không đồng nghĩa cấp phép công bố. |
| AT-09 | Thiếu runtime cách ly, không có quyền ghi, schema chưa hỗ trợ | Có hướng xử lý cụ thể, không tự chạy code trên máy, không ghi đè dữ liệu cũ. |
| AT-10 | Cài bản ứng viên, tạo dữ liệu giả, chuyển về bản tốt gần nhất và mở lại | Đọc được dữ liệu đã xác minh hoặc chuyển chỉ đọc có thông báo; không mất cập nhật mới vì khôi phục đè. |

**Ngưỡng hiệu năng đề xuất, chưa phải kết quả:** đo trên cùng máy Windows, cùng loại gói và bộ dữ liệu. Ghi cấu hình máy, phiên bản, số mẫu, trung vị và p95 (mức mà 95% mẫu không vượt quá). Chốt máy chuẩn ở BASE-00; không so thời gian chạy từ source với mở EXE một tệp.

| Đo gì | Cách đo | Mục tiêu ban đầu |
|---|---|---|
| Lưu thiết lập | 5 lượt làm nóng + 50 lần đổi giá trị thực ở mỗi cỡ cache 0/5/20 MiB | p95 ≤ 25 ms ở 20 MiB; không ghi lại cache khi đổi thiết lập. Review cũ đo **trung vị** 147,9 ms tại 20,2 MiB, không phải p95. |
| Danh sách Runs | 250 run, 50 lần mở, đo từ thao tác đến trang đầu có thể chọn | p95 ≤ 500 ms, không đọc `steps` hoặc nội dung artifact cho run mới có header hợp lệ. |
| Độ đáp ứng UI | Dùng bộ đếm nhịp Qt khi đổi run, tải artifact, thu gọn và Stop với dữ liệu giả | Không có khoảng ngừng do I/O đồng bộ > 100 ms trong ca chuẩn. Nếu trượt, ghi lại thao tác và vị trí chặn. |
| An toàn dữ liệu và chi phí | So manifest, số lần gửi, quota và quyết định duyệt trước/sau AT-02…AT-09 | 0 cập nhật mất, 0 lần gửi sai quyền, 0 lần gọi lại do sửa metadata. Không lấy trung bình cho phép có lỗi. |

<a id="operations"></a>

## 09. Phát hành, quay lui và duy trì

### REL-03 · Bản ứng viên và quyết định phát hành — REL + LEAD, sau QA-03

- [ ] Khóa SHA của bản ứng viên đã qua QA. Xây từ checkout mới, không thay code sau kiểm thử. Đối chiếu manifest nguồn, lock, archive và gói. Lưu riêng `build-manifest.json` từng kiểu vì `-FastStart` và bản một tệp dùng chung đích. Nếu phân phối một tệp, chạy thêm `build_exe.ps1` mặc định trên môi trường riêng và kiểm thử **chính tệp đó**.
- [ ] Thử khởi động thông thường ngoài `--selftest`, đi qua hai workflow với dữ liệu giả, đóng khi rảnh và khi đang chờ duyệt. Thử nâng cấp và khôi phục từ bản trước. Nếu chưa có bản phân phối tốt nào, dùng snapshot nền đã xác minh cho bài thử phục hồi và ghi rõ giới hạn; không giả định có EXE để hạ cấp.
- [ ] Cho dùng thử nội bộ có kiểm soát tối thiểu 7 ngày, ghi sự cố và làm lại các ca chịu ảnh hưởng sau thay đổi. Không mở rộng phát hành nếu còn lỗi chặn. Trước phân phối công khai: chủ dự án duyệt phạm vi hỗ trợ, bản Windows được ký, xác minh chữ ký và hash **sau ký**, thử khởi động lại, có hướng dẫn backup/restore, thay đổi định dạng, lỗi đã biết và đầu mối hỗ trợ.
- [ ] Nếu chỉ kiểm chứng offline, ghi rõ phạm vi. Muốn công bố hai luồng chạy thật với provider cần xác nhận riêng trên tài liệu không nhạy cảm, giới hạn chi phí được duyệt và ghi kết quả từng luồng. Không coi test giả, kiểm tra fixture hoặc `reviewed_draft` là chứng nhận chất lượng nghiên cứu.

**Dừng phát hành ngay** khi còn P0/P1 về tính đúng, mất dữ liệu, đồng ý chia sẻ hoặc quota; khi có ca AT bắt buộc chưa đạt; khi không đối chiếu được nguồn gói hay không thể khôi phục. Mốc lịch không có quyền bỏ qua điều kiện này. Lỗi hiệu năng cần biên bản nguyên nhân và quyết định của LEAD trước khi phát hành.

| Nếu xảy ra | Hành động đầu tiên | Điều kiện mở lại |
|---|---|---|
| Bản mới lỗi khởi động hoặc đóng gói | Ngừng phân phối bản đó, giữ manifest và gói lỗi; quay về gói đã kiểm chứng nếu có. | Checkout sạch dựng lại được, chạy lại AT-01 và kiểm thử đúng gói. |
| Sai lưu trữ, quota hoặc phục hồi | Ngừng ghi và gửi; giữ bản hiện tại và bản trước migration riêng, phục hồi thử vào đích mới. Không chép đè bản cũ lên cập nhật mới. | Đối chiếu ID, dữ liệu, quota và quyền; bổ sung test lỗi; DATA và QA cùng xác nhận. |
| Sai phạm vi gửi hoặc dọn dữ liệu | Tắt đường gửi/dọn có vấn đề, giữ chế độ đọc cục bộ. Không tự gửi log để điều tra. | Xác định phạm vi ảnh hưởng, sửa nguyên nhân, lặp AT-08 và kiểm tra chéo từng người nhận. |
| Tính năng mới làm lệch kết quả | Tắt tính năng mới, quay về luồng đã kiểm chứng; không hạ chuẩn duyệt để chạy tiếp. | So hai luồng trên cùng đầu vào; không sai khác chưa giải thích về quyền, receipt và nội dung duyệt. |

### OPS-01 · Trách nhiệm sau phát hành — LEAD, QA, REL và DATA

- **Mỗi PR:** test lỗi trước/sau, kiểm tra import, thay đổi định dạng, hướng dẫn sử dụng và khả năng quay lui. Chỉ LEAD cập nhật trạng thái công việc trong tài liệu này; agent trả biên bản riêng, không cùng sửa bảng kế hoạch.
- **Hằng tuần:** QA tổng hợp số ca thất bại, lần dừng do giới hạn, phục hồi thành công, chỉ mục chờ sửa, tỷ lệ thiếu usage và thời gian chờ duyệt tách khỏi thời gian chạy. Dùng fixture hoặc thông tin tổng hợp người dùng chủ động chia sẻ; mặc định không thu telemetry từ máy người dùng.
- **Hằng tháng:** REL kiểm tra lại môi trường cài sạch và phụ thuộc đã khóa; DATA diễn tập backup/restore, kiểm tra tăng trưởng bộ nhớ đệm, dung lượng run và đọc bản cũ. Thay đổi dependency đi PR riêng với kiểm thử lại, không nâng cấp hàng loạt trong PR sửa lỗi.
- **Mỗi bản ổn định:** lưu fixture của phiên bản trước và bản mới cho test tương thích, ghi điều kiện xem/tiếp tục đối với dữ liệu cũ. Nếu bỏ hỗ trợ Resume một định dạng, vẫn cung cấp đường đọc/xuất phù hợp và thông báo trước. Sau 30 ngày dùng thử, dùng số liệu để quyết định ưu tiên EVID-02 hay DATA-04.

### Mẫu giao việc và mẫu trả kết quả cho từng agent

```text
Giao: [ROLE] xử lý duy nhất [TASK-ID] trên [SHA nền đã duyệt].
Đọc: mục nhiệm vụ, hợp đồng mục 03, ca AT liên quan và test đang có.
Quyền sửa: [danh sách tệp/module], cấm sửa ngoài phạm vi khi chưa bàn giao.
Đầu ra: thay đổi nhỏ + test hồi quy + hướng dẫn kiểm chứng + cách quay lui.
Không thay đổi dữ liệu thật, dùng key thật, gọi provider, chạy Docker,
ký, đẩy mã hay phát hành nếu chưa được giao quyền riêng cho hành động đó.
Dừng và báo LEAD nếu thiếu nguồn, xung đột tệp, thay schema hoặc đổi quyền.

Trả: [TASK-ID] | Chưa làm / Đang làm / Bị chặn / Chờ duyệt / Đã nghiệm thu
- Nguyên nhân và cách tái hiện; kết quả trước → sau.
- Tệp thay đổi, quyết định và tác động với dữ liệu cũ.
- Lệnh đã chạy, mã thoát, số đạt/lỗi/bỏ qua; ca chưa thử và lý do.
- Bằng chứng đã lọc dữ liệu riêng; thao tác quay lui; rủi ro còn lại.
- Người duyệt, SHA/PR, kết quả chạy độc lập, đầu việc tiếp theo được mở.
```

**Việc đầu tiên của LEAD:** hoàn thành BASE-00, chốt ba phạm vi REL-01 / QA-01 / test đỏ RUN-01. Không khởi động đồng loạt toàn bộ kế hoạch. Không đánh dấu bất kỳ lỗi nào đã sửa chỉ vì tài liệu này đã được viết.
