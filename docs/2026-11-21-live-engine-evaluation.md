# Đánh giá thực tế Labs và PaperOrchestra adapted - 21/11/2026

## Kết luận dùng để quyết định

Đã hoàn thành tuần tự việc chuẩn bị runtime, sửa lỗi tích hợp được phát hiện,
chạy model thật, biên dịch TeX thật, kiểm tra PDF và đối soát usage. Hai engine
đã tạo được PDF từ dữ liệu synthetic. **Chưa đủ bằng chứng để gọi một engine
tốt hơn, đủ tin cậy cho tác vụ tự động, hoặc tạo bài sẵn sàng nộp hội nghị.**

Trong cohort mô tả chính, mỗi engine hoàn tất 2/3 case. Đây là số đếm của ba
fixture, không phải ước lượng độ tin cậy 66,7%. Các lần chuẩn bị, sửa lỗi và
chạy xác nhận được giữ riêng. Bản adapted xác nhận cuối đã khắc phục tiêu đề
Draft, thiếu abstract và mất nguồn excerpt; case negative-trials của Labs vẫn
timeout khi chạy lại. Chưa chạy lại đủ ba case trên cùng phiên bản cuối.

Phạm vi là working tree hiện tại trên `master`, HEAD `9e4a177`, có nhiều thay
đổi tồn tại từ trước. Không tạo commit, stage hoặc coi toàn bộ diff là thay đổi
của đợt này. Manifest của từng attempt lưu identity mã sinh và đầu vào riêng.

## 1. Điều kiện thực nghiệm và runtime đã chạy

- Máy Windows không có Docker CLI/TeX sẵn. Chuẩn bị Docker 29.1.3 trong Ubuntu
  26.04.1 trên WSL2 có sẵn; không cài Docker Desktop Windows hay thêm quyền nhóm
  lâu dài. Lệnh kiểm tra cuối không còn container có tên `labs-*` đang chạy.
- Host chạy benchmark: Python 3.14.4 trong venv WSL; worker: Python 3.12 và TeX
  thực. Base setup tải dependency có chủ đích; worker build sau đó dùng
  `--network=none --pull=false`, base và image đều gắn digest bất biến.
- Research runtime:
  `sha256:13b08eea1cc456e70852b1140588262055674896012a001a0c49c3df38a69137`.
- Adapted runtime cuối, `runtime/orchestra-v8.json`:
  `sha256:2235edf1b12e627dfb5822a1ee499cd4463c73857c57547345055097da8c9eb2`.
  Đây là image ID cục bộ, không phải image đã publish vào registry.
- Giữ pin upstream `d9bae997e793a015ed38bb1605be9eb58c00284f`; adapter khai
  báo `labs-orchestra-3`, đồng thời manifest ràng buộc hash byte thực.
- Dùng configured OpenRouter key qua production transport; không ghi key vào
  báo cáo. Chỉ dùng exact model `:free`, zero-price provider caps, chính sách
  chặn MiniMax hiện có. Writer/reflection:
  `nvidia/nemotron-3.5-super-vl:free`; judge riêng:
  `nvidia/nemotron-3-ultra-550b-a55b:free`.
- Mỗi case chính được cho tối đa 40 request, allowance 1.000.000 token,
  90 giây/step, 900 giây/job; target chung 3.000 từ, temperature 0.7.
  Đây là profile opt-in. CLI/UI mặc định vẫn 100.000 token; không âm thầm nâng
  budget mặc định. Reservation bảo thủ, nhất là prompt có PDF, có thể làm hết
  allowance dù actual usage thấp hơn trần.
- Track đã chạy là `writing`: số liệu synthetic được nhập và phê duyệt, không
  chạy experiment của paper hoặc xác minh việc thu thập số liệu gốc. Hai nguồn
  công khai được đóng băng ở phạm vi excerpt; không phải đọc đủ toàn bộ paper.
  Không upload dữ liệu nghiên cứu riêng tư hay dùng gold để hướng dẫn writer.

**Giới hạn triển khai:** runtime WSL hoạt động không đồng nghĩa app desktop
Windows đã có transport sang Docker WSL. Chưa build/chạy EXE Windows trong đợt
này. File lock bundled vẫn chủ ý `not_prepared`; manifest đã chuẩn bị nằm trong
thư mục output của máy này.

## 2. Các lỗi đã sửa nhờ chạy thật

| Vấn đề phát hiện | Thay đổi và kiểm chứng |
| --- | --- |
| Worker thiếu module upstream | Bổ sung đúng byte `utils/prompt_utils.py` theo pin, hash vào manifest; build kiểm tra import toàn bộ agent graph. |
| Pipe treo với request nhỏ | Đọc pipe bằng `read1`; regression dùng subprocess/handshake thật. |
| Báo lỗi citation dù TeX đã resolve ở pass cuối | Kiểm tra `main.log` cuối, giữ toàn bộ compile transcript và yêu cầu đủ PDF/main.log/compile.log. Compile smoke thật thành công: 1 trang, 6,827 giây. |
| Sampling/structured-output không truyền xuyên broker | Validate temperature/JSON format, truyền qua production service và retry, yêu cầu provider hỗ trợ tham số; vẫn giữ zero-price caps. |
| Source ID outline sai kiểu; wrapper đòi 9.000 từ | Schema ID cụ thể, validate trước khi bind, feedback sửa JSON đúng lỗi; target chung 3.000 từ. |
| Native abstract quá ngắn và được viết trước body | Bật article-quality trong native common wrapper; approved-results viết abstract sau body. Cohort trước sửa vẫn giữ nguyên. |
| Adapted bỏ canonical block, sinh hình chưa cung cấp, hoặc vỡ TeX ở marker/tên file | Bảo vệ block, một lượt structural repair có tính budget; chặn asset không tồn tại; escape hẹp literal nội bộ, không sửa math tùy tiện. |
| Prompt upstream ép giấu limitations | Override trong adapter, không sửa byte upstream: giữ limitations/thử nghiệm thất bại, không bịa novelty, significance hay hình. |
| Nguồn excerpt bị upstream bỏ vì thiếu abstract | Bridge có nhãn rõ “full-text excerpt; not an abstract”, giữ scope; không bịa venue. Thêm scaffold title/abstract/body/bibliography, chặn placeholder còn sót. |
| Cutoff chỉ là ngầm định | Stage cutoff rõ ràng, lọc nguồn sau cutoff/ngày không đủ chính xác một cách bảo thủ. |

Các sửa này xác nhận hợp đồng kỹ thuật; không tự chứng minh mọi claim trong bài
đều được nguồn hỗ trợ. Chất lượng nội dung cần đánh giá riêng ở phần 4.

## 3. Kết quả chạy model thật

### Cohort mô tả chính - sáu lượt chạy

`complete` ở bảng dưới nghĩa pipeline đã trả manuscript; PDF được biên dịch và
kiểm tra sau đó. Không đồng nghĩa đạt chuẩn chất lượng hoặc đạt target độ dài.
Token là usage model trả về; `chưa đủ` không được thay bằng 0. Thời gian là
production elapsed, chưa cộng chấm độc lập và export PDF native sau production.

| Case | Engine | Trạng thái | Request | Actual token | Giây | PDF | Từ trích xuất |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| accuracy | Labs | complete | 9 | 107.252 | 121,480 | 4 trang | 2.855 |
| negative-trials | Labs | failed: model timeout | 2 | chưa đủ | 59,604 | không | - |
| multilingual | Labs | complete | 9 | 101.501 | 160,060 | 5 trang | 3.243 |
| accuracy | adapted, trước sửa excerpt/scaffold | complete | 16 | 69.307 | 183,544 | 2 trang | 917 |
| negative-trials | adapted, trước sửa excerpt/scaffold | complete | 14 | 66.170 | 157,471 | 2 trang | 1.009 |
| multilingual | adapted, trước sửa excerpt/scaffold | failed | 14 | 58.307 | 138,936 | không | - |

Adapted multilingual gặp lỗi compile/structured review/canonical block qua các
lượt retry upstream; không được nhận là thành công khi thiếu output hợp lệ.
Native negative-trials đã có 7.077 token từ receipt settle, nhưng một request
timeout không có usage đầy đủ: tổng actual của attempt là null.

### Chạy xác nhận tách riêng sau sửa

| Case và phiên bản | Kết quả | Request | Actual token | Giây | PDF |
| --- | --- | ---: | ---: | ---: | --- |
| adapted accuracy, sau sửa excerpt nhưng trước escape tên file | failed: TeX | 9 | 45.388 | 127,443 | không |
| adapted accuracy, adapter/runtime cuối | complete | 16 | 78.984 | 177,391 | 2 trang, 1.016 từ; abstract, 2 citation keys, không cảnh báo overfull |
| Labs negative-trials, retry riêng | failed: model timeout | 2 | chưa đủ | 59,576 | không |

Retry native có 7.189 token settle và một receipt chưa settle. Không gộp bản
adapted mới vào cohort cũ để tạo tỷ lệ đẹp hơn. Chưa biết adapted cuối sẽ xử lý
negative-trials và multilingual ra sao.

### Giữ đầy đủ lịch sử chuẩn bị

Tổng cộng giữ 17 production attempt: 5 có output complete và 12 failed qua nhiều
phiên bản/cấu hình. Không lấy tỷ lệ này làm độ tin cậy hiện tại. Trước cohort
chính có ba adapted smoke failed (37.536 / 40.811 / 41.236 token), native smoke
schema failed (3.881 token), native budget smoke failed (61.459 token), và ba
native case trước bật article-quality đều failed ở abstract ngắn (52.984 token
gộp). Các row/manifest/log gốc không bị viết lại thành thành công.

## 4. Chất lượng nhìn trực tiếp trên PDF

Đây là **quan sát của trợ lý trên bản render**, không phải phiếu human review,
không phải đánh giá chuyên gia khoa học. Năm PDF hoàn tất đều đã được render;
đã kiểm tra các trang của chúng. Danh sách trang/hash/findings nằm ở
`assistant-pdf-review.json`. Các PDF là mẫu đánh giá có lỗi được giữ nguyên.

| Tiêu chí | Labs accuracy/multilingual | Adapted cohort cũ | Adapted accuracy xác nhận cuối |
| --- | --- | --- | --- |
| Giá trị gốc | Literal 80 / 0.12500000000000001 có trong output; không xác minh measurement gốc | Có giá trị được cung cấp, có mô tả trial failed | Có 80; nói rõ user-reported/synthetic |
| Abstract/title | Có | Title Draft, không abstract | Có title đúng nội dung và abstract |
| Tài liệu tham khảo | 2 citation keys | 0 citation, map rỗng dù có nguồn cung cấp | 2 citation keys; venue chưa biết được ghi rõ |
| Limitations | Có và thận trọng; nhắc lại nhiều | Có, nhưng vẫn có phát biểu về reproducibility vượt quá trạng thái unverified | Có; không tuyên bố kiểm chứng experiment thật |
| Bố cục | Bảng rộng, raw JSON điều kiện và trial context lọt vào prose; ô giá trị/đơn vị multilingual chồng nhau; citation nội bộ `[local run artifact]`/`[o-1]` còn dạng literal | negative-trials trùng bảng canonical, bảng sinh thêm tràn lề 250,3508 pt; failed-value in `None` | Không thấy clipping; bảng float sang cột phải trang 2 để nhiều khoảng trống; chưa phải bố cục nộp bài |
| Độ dài và diễn giải | Gần target nhưng nhiều đoạn lặp và kéo dài từ một observation | Ngắn, thiếu thành phần bắt buộc | Chỉ 1.016 từ so với target 3.000; nội dung gọn nhưng chưa đáp ứng target đã khai báo |
| Grounding nội dung | Một số claim related-work rộng hơn đoạn evidence được cung cấp | Văn phong tổng quát, nguồn không được dùng | Việc có citation đã sửa; vẫn cần kiểm từng claim với evidence thật |

Số từ tính bằng regex trên PDF text, có cả thành phần layout/bibliography; không
phải word count riêng body. Nhiều từ hơn không chứng minh tốt hơn, nhất là khi
đầu vào chỉ một observation và hai excerpt rất ngắn. Đoạn methods lưu trong
fixture chỉ nói thiết kế prompt/decoding; không hỗ trợ mọi nhận định rộng về
replication, contamination hoặc cơ chế nghiên cứu mà model đã viết. Không lấy
citation count hay số đúng ở một chỗ làm bằng chứng grounding toàn bài.

Native có 2 và 3 cảnh báo overfull ở hai PDF. Adapted accuracy cũ không có
overfull nhưng vẫn thiếu abstract/title/citation; vì vậy compile sạch không đủ
làm quality gate. Bản sửa cuối cải thiện cấu trúc rõ ràng, chưa giải quyết toàn
bộ độ dài, page balance và support ngữ nghĩa.

## 5. Chấm độc lập, cặp review và tính công bằng

Đã dùng Ultra khác writer trên cùng dạng PDF-text với budget riêng. Trong năm
PDF complete có **3 kết quả chấm hợp schema và 2 kết quả bị từ chối**: một thiếu
quan hệ claim-material, một quote trỏ nhầm nguồn. Lần khởi tạo grader trước đó
lỗi project-question và gửi 0 request cũng được giữ lại. Không điền điểm vào
hai kết quả invalid, không lấy trung bình các điểm còn lại để xếp hạng engine.

Judge chưa được calibrate; đánh giá text không phát hiện đáng tin cậy clipping
và có thể bỏ sót source overreach. Không có human vote hay chuyên gia độc lập.

Đã đóng băng cặp accuracy gồm native và adapted cuối tại
`comparison-confirmation-accuracy/`, kiểm tra lại hash của cả hai PDF và mọi
asset trong packet. Có 1 cặp sẵn sàng đọc, **0 quyết định con người**.
`matched_engine_study_verified=false`, các mã mismatch là
`host`, `models`, `review`, `settings`: metadata không đủ hoặc không khớp.
Không tự điền metadata còn thiếu để lấy nhãn matched. Dù production ledger cho
thấy cùng ID writer/reflection, điều đó chưa chứng nhận toàn bộ điều kiện bằng
nhau. Các source/generation hashes của attempt giúp truy lại phiên bản đã dùng.

Đợt này không tái lập benchmark/paper gốc PaperOrchestra, model trả phí gốc,
corpus quy mô lớn, đánh giá người thật, novelty, scientific validity hoặc khả
năng generalize. Không chuyển kết quả công bố của paper sang adapted engine.

## 6. Usage và chi phí thực tế

| Khoản | Request | Token đã có receipt settle |
| --- | ---: | ---: |
| 17 production attempt, kể cả lỗi/chuẩn bị/xác nhận | 137 | 779.082 |
| Chấm độc lập, kể cả hai output invalid | 9 | 60.200 |
| Probe production transport | 1 | 60 |
| Tổng phần biết được | **147** | **839.342** |

**Tổng actual token đầy đủ là chưa biết**, vì hai request timeout không trả usage
đầy đủ. 839.342 chỉ là subtotal của receipt đã settle, không phải tổng chính xác
của tất cả request. Các attempt có usage hoàn chỉnh cộng lại là 764.816 token;
14.266 token settle từ hai attempt incomplete được cộng riêng vào subtotal trên.

Postflight lúc **22:31 ngày 21/11/2026, Asia/Saigon**: API key endpoint HTTP 200,
quota free-model used 147, remaining 853/1.000; khớp số request ba nhóm trên.
Không thu thập receipt tổng tiền: `total_monetary_cost=null`. Zero-price caps
được thực thi, nhưng không đổi null thành một tổng tiền “đã đo được bằng 0”.

## 7. Kiểm thử và bằng chứng có thể mở lại

- Full suite trên mã cuối: **881 passed, 2 skipped, 18 subtests passed**, 168,15 giây.
  Hai skip do quyền symlink trên Windows. Đây là kiểm chứng phần mềm, không phải
  chất lượng model. XML và log: `final-verified-tests.xml`, `final-verified-tests.log`.
- Real model probe, worker import/build, interactive broker, retry, TeX và fresh
  PDF đã chạy; không còn chỉ dựa vào mocked Docker/HTTP.
- `git diff --check` không báo lỗi whitespace; chỉ có cảnh báo line-ending của
  các README đã tồn tại. Không xóa/stage thay đổi khác trong workspace.
- Toàn bộ evidence dưới `output/live-engine-evaluation-20261121/`:
  `all-production-attempts.json`, `usage-summary.json`, `review/summary.json`,
  `assistant-pdf-review.json`, `packet-verification.json`, preflight/postflight,
  runtime locks/manifests và các thư mục attempt nguyên bản.

### Tái kiểm tra offline và cách chạy lại có chủ đích

Từ repository root, hai lệnh đầu không gọi provider:

```powershell
python -m pytest python-app/tests -q
python output/live-engine-evaluation-20261121/finalize_evaluation.py
```

Ví dụ chạy một attempt mới trên WSL đã chuẩn bị, **có gọi model thật**:

```powershell
wsl -d Ubuntu -u root --exec /usr/sbin/runuser -u soliruss -g docker -- /home/soliruss/.local/share/ailabs-evaluation-20261121/venv/bin/python /mnt/d/Projects/AI_labs/python-app/benchmarks/research/benchmark.py run --live --track writing --case accuracy-valid --engine paper_orchestra_adapted --model nvidia/nemotron-3.5-super-vl:free --tokens 1000000 --requests 40 --step-seconds 90 --seconds 900 --runtime-manifest /mnt/d/Projects/AI_labs/output/live-engine-evaluation-20261121/runtime/orchestra-v8.json --output /mnt/d/Projects/AI_labs/output/live-engine-evaluation-rerun
```

Thay engine bằng `labs` cho native. Key phải được cấu hình trong môi trường
chạy; không truyền key trong argv. Luôn chọn output mới; runtime/manifest cũ
không sửa tại chỗ. Đây là tái chạy hợp đồng trên snapshot mã tương ứng, không
hứa kết quả LLM/digest output lặp lại byte-for-byte. Nếu mã adapter hoặc runtime
đổi, build manifest mới trước; không lách kiểm tra identity.

## 8. Công việc còn lại theo thứ tự ưu tiên

1. **Chặn “complete nhưng bản thảo thiếu” ở cổng chất lượng.** Tách status sinh
   thành công khỏi title/abstract/source support/độ dài và layout; kiểm cả chế
   độ đầu vào ít evidence để tránh ép model kéo dài hoặc bịa nội dung.
2. **Sửa renderer bảng và provenance hiển thị.** Không dump raw JSON vào bài,
   không duplicate canonical table, không in `None` như giá trị đo; chuyển
   `[local run artifact]` thành tham chiếu đọc được và giữ precision trong data.
   Thêm render regression cho bảng rộng/decimal dài, rồi compile/nhìn lại.
3. **Cô lập nguyên nhân timeout native.** Case negative-trials thất bại hai lần
   với model hiện tại. Đo theo step/context trước khi thay deadline/model; mọi
   retry cần usage riêng, không giấu thất bại hay hạ validation để qua.
4. **Đóng băng phiên bản cuối rồi mở rộng pilot.** Chạy lại cả ba case, tiếp theo
   sáu family và nhiều project thực với permission/evidence phù hợp; báo cả lỗi,
   budget mặc định 100k và profile mở rộng riêng. Bổ sung metadata để matcher
   kiểm chứng được và có human review thật, không tự chọn engine thắng.
5. **Kiểm tra sản phẩm Windows riêng.** WSL transport, desktop UI, manifest
   discovery, build/launch EXE và Stop/recovery cần chạy từ app Windows thật.

Đợt đánh giá có giới hạn này đã hoàn tất; backlog trên còn mở. Trạng thái phù
hợp hiện tại là development/pilot có người kiểm tra, chưa phải tự động xuất bản.
