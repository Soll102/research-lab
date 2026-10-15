# Spec: QC & Đánh bóng báo cáo (Approach: hậu-xử lý sau-run)

Ngày: 2026-10-15 · Phạm vi: `python-app/core/` — thêm chuỗi chấm & sửa chất lượng
cho báo cáo crew · Trạng thái: awaiting user review

## 1. Hiểu chung (đã thống nhất với người dùng)

- **Mục tiêu:** báo cáo `08_report.md` do crew sinh ra phải sạch về **chính tả,
  nội dung, trình bày** trước khi đọc hoặc trích xuất.
- **Đầu vào: CHỈ báo cáo do crew sinh.** Không có upload file, không nhận
  `.md`/`.tex`/PDF từ người dùng. Giữ nguyên quyết định đã có ở spec
  `2026-10-09` (mục 11): người dùng chỉ nghiên cứu, không chạy code.
- **Ngôn ngữ đầu ra: có chọn** — Giữ ngôn ngữ hiện có (`output_lang`) ·
  Nature-style English · Song ngữ VI⇄EN.
- **Vòng lặp: tối đa 5 vòng**, review bằng model đáng tin.
- **Chỉ dùng model free OpenRouter.** Không có đường trả phí.
- **Ưu tiên phạm vi đã chọn:** quét nhất quán bằng code · lọc citation chống bịa ·
  verify reference qua API thật · xuất BibTeX/Zotero.
- **Không thêm dependency.** Chỉ stdlib (`re`, `unicodedata`, `difflib`).
- **Không sửa `crew_graph.NODES`.** Chuỗi nằm ngoài DAG.
- **Không làm:** rebuttal/cover letter (đã cân nhắc, bị loại khỏi phạm vi).

### Ngoài phạm vi spec này

| Nhóm | Nội dung | Lý do tách |
|---|---|---|
| A | Upload/parse PDF, dịch song ngữ có neo nguồn | Cần `pymupdf` — vi phạm chính sách dependency. Spec riêng. |
| B | Tra cứu khoa học (PubMed/ChEMBL/UniProt/ClinicalTrials) | Độc lập với QC. Spec riêng. |
| D | Bật lại sandbox để sinh figure | Người dùng đã chủ động tắt (`crew.stage5_run` là stub). Rủi ro riêng. |
| — | Rebuttal / cover letter | Không chọn khi khảo sát phạm vi. |

## 2. Vấn đề hiện tại (đọc từ code, không phỏng đoán)

1. **Lớp QC tất định gần như không tồn tại.** `harden_report()` (`crew.py:754`)
   và `scrub_cjk()` (`crew.py:187`) là hai cơ chế tất định duy nhất, và mỗi cái
   săn **đúng một loại lỗi**: `scrub_cjk` chỉ thay chữ Hán, `clean_headings`
   chỉ bỏ thẻ HTML model chèn. Không có gì kiểm thuật ngữ, đơn vị, độ chính xác
   số, chính tả hay cấu trúc Markdown.
2. **Bất biến chống bịa đã có và phải giữ vững.** `harden_report` được gọi ở
   `crew.py:1708`, bên trong `stage8_report`, mà `node_writer` gọi lại ở mỗi
   vòng revise (`crew_graph.py:920`). Nghĩa là vòng revise sẵn có **đã** được
   bảo vệ. Spec này **không sửa** điều đó — nó chỉ mở rộng: chuỗi `polish` là
   một đường ghi văn bản **mới**, và phải tự giữ bất biến đó thay vì tin vào
   `stage8_report` (xem P2).
3. Không có bước nào đối chiếu field của reference với nguồn gốc. `01_papers.json`
   giữ metadata thô từ API; report render lại nó, không đối chiếu.
4. Export chỉ có `.md` và PDF (`ui_main.py:1592-1628`). Không có đường ra cho
   quản lý tài liệu (BibTeX/RIS).
5. Model free **không hội tụ**. Repo đã phải dừng revise sớm khi `must_fix` lặp
   nguyên văn (`crew_graph.py:1167`) — bằng chứng rằng "lặp đến khi sạch" không
   thể là vô hạn.

## 3. Kiến trúc

Chuỗi hậu-xử lý 5 bước, kích hoạt thủ công, **nằm ngoài DAG crew**:

```
08_report.md  +  01_papers.json  +  evidence.json  +  verification.json
   │
   ├─[1] qc_scan      core/crew_qc.py       CODE THUẦN · 0 request
   │        └─→ 08_qc.json          {findings[], signature}
   │
   ├─[2] ref_verify   core/services.py      HTTP Crossref/OpenAlex · 0 LLM quota
   │        └─→ 08_refcheck.md      findings kind=ref_mismatch nối vào 08_qc.json
   │
   ├─[3] polish       Crew.ask(polish)      1 req · CHỈ sửa block QC đánh dấu
   │        └─→ 08_report_polished.md
   │
   ├─[4] review       Crew.ask(polish_reviewer)  1 req · chấm 4 tiêu chí
   │        └─→ 08_review_polish.json
   │
   └─[5] loop 3↔4    tối đa 5 vòng · harden_report sau MỖI vòng · QC quyết "sạch"
            └─→ 09_bibliography.bib · 09_bibliography.ris
```

### 3.1 Nguyên tắc bất di bất dịch

**P1 — QC tất định là trọng tái quyết "sạch".** Reviewer LLM mang tính tham
khảo, **không có quyền kết luận**. Kết luận `Clean` chỉ phát ra khi
`qc.findings == []`. Hệ quả: model free yếu không thể tuyên một report có lỗi
thật là sạch, vì code vẫn thấy lỗi và chạy vòng tiếp.

**P2 — `harden_report()` chạy sau MỖI lượt polish.** Bất biến này đã được
`stage8_report` giữ cho vòng revise của crew (`crew.py:1708` → `crew_graph.py:920`).
`polish` là đường ghi văn bản **mới**, không đi qua `stage8_report`, nên phải
**tự gọi lại**. Sau polish: chạy `coverage_gaps()` + `harden_report()`; nếu citation
hỏng → khôi phục đoạn gốc và ghi finding `kind="citation", severity="high"`.

**P3 — polish không bao giờ viết lại toàn bài.** Nó chỉ nhận các block đoạn lỗi
(±3 dòng, đã gộp chồng nhau) và trả về đúng các block đó. Code ghép lại vào
bản gốc. Phần không bị đánh dấu không bao giờ được nhìn thấy hay ghi đè.

**P4 — mọi LLM call đi qua `Crew.ask()`** (`crew.py:1038`), giữ nguyên bất biến
đã có. `crew_qc.py` và `ref_verify` là 0 request nên nằm ngoài.

**P5 — không thêm dependency.** `crew_qc.py` chỉ dùng stdlib.

## 4. Hợp đồng dữ liệu — `08_qc.json`

Mọi bước sau chỉ đọc file này. Đây là trung tâm thiết kế.

```python
{"line": 142, "col": 8,
 "kind": "precision",
 "excerpt": "tăng 15.0% so với 15% ở nhóm đối chứng",
 "message": "Độ chính xác số không nhất quán cho cùng một đại lượng",
 "severity": "low",
 "fix_hint": "chọn một dạng duy nhất cho toàn bài"}
```

| Trường | Ràng buộc |
|---|---|
| `line` | 1-based, vào `08_report.md` |
| `kind` | một trong `terminology`, `unit`, `precision`, `claim_drift`, `citation`, `spelling`, `formatting`, `ref_mismatch` |
| `severity` | `high` \| `medium` \| `low` |
| `excerpt` | trích nguyên văn, ≤200 ký tự, đủ để model định vị |
| `fix_hint` | gợi ý tất định, không phải chỉ dẫn cho LLM |

### 4.1 `signature()` — phát hiện không hội tụ

```python
def signature(findings) -> str:
    # BỎ QUA line/col — polish luôn làm dịch dòng. Nếu giữ số dòng thì
    # không bao giờ phát hiện được loop không hội tụ.
    return json.dumps(sorted({(f["kind"], f["message"]) for f in findings}),
                      ensure_ascii=False)
```
Cùng tinh thần với so sánh chữ ký `must_fix` ở `crew_graph.py:1166`.

## 5. Tám bộ quét tất định (`core/crew_qc.py`)

| # | `kind` | Quy tắc |
|---|---|---|
| 1 | `terminology` | Nhóm từ đồng nghĩa: `AI`/`trí tuệ nhân tạo`, `CNN`/`mạng tích chập`. **Từ điển tĩnh nhúng sẵn trong `crew_qc.py`** (0 request, không suy luận tự động) — khoảng 60 cặp, chỉ phủ miền công nghệ-AI/ML đúng chủ đề app. Bổ sung duy nhất: các thuật ngữ xuất hiện trong `01_papers.json` được đưa vào **danh sách miễn cảnh báo** để không bị báo nhầm là thuật ngữ lạ. Báo khi **cùng khái niệm dùng nhiều cách viết**. |
| 2 | `unit` | `µg`/`ug`/`μg`, `°C`/`C`, khoảng trắng số theo SI (chuẩn là không có: `10 kg`). |
| 3 | `precision` | Cùng đại lượng nhưng `15%` vs `15.0%` vs `15,00%`. Khoá theo ngữ cảnh số + đơn vị. |
| 4 | `claim_drift` | Một claim lặp lại ở 2 nơi nhưng diễn đạt khác nhau. Dùng `difflib.SequenceMatcher`, ngưỡng tương đối. |
| 5 | `spelling` | Bảng ngữ âm Việt dựng sẵn (offline, 0 request). Bỏ qua từ khoá tiếng Anh, tên riêng, thuật ngữ kỹ thuật trong từ điển paper. |
| 6 | `formatting` | Bảng lệch số cột · heading nhảy bậc (h1→h3) · `$...$`/`$$...$$` không đóng · `![](...)` trỏ file không tồn tại · đánh số mục đứt quãng · ref tắt không khớp `[n]` trong nội dung. |
| 7 | `citation` | Mở rộng `coverage_gaps()` (`crew.py:475`): `[n]` vượt danh sách paper, paper có nhưng không được trích. |
| 8 | `ref_mismatch` | Đối chiếu field qua Crossref/OpenAlex — xem §7. |

**Yêu cầu bắt buộc:** bộ quét **không được báo động giả**. Mỗi quy tắc phải
kèm phép loại trừ. Ví dụ: `15.0%` trong bảng số liệu có chủ đích là **không**
báo precision; chỉ báo khi cùng đại lượng xuất hiện ≥2 kiểu trong văn xuôi.

## 6. Vòng lặp & quy tắc dừng

```python
qc = scan(report)
round = 0; prev_sig = None; prev_n = 0
while True:
    if not qc.findings:                                  break  # SẠCH
    if round >= 5:                                       break  # đạt trần
    sig = signature(qc)
    if sig == prev_sig:                                  break  # lặp y hệt
    if prev_n and (prev_n - len(qc)) / prev_n < 0.30:    break  # giảm <30%
    prev_sig, prev_n = sig, len(qc)
    round += 1
    report = polish(report, qc.findings)   # 1 req
    review = review(report, qc)           # 1 req
    report = harden_report(report)        # 0 req — P2
    qc     = scan(report)                  # ground truth mới
```

`prev_n` đếm **chỉ findings `high` + `medium`**. Lỗi `low` (ví dụ precision)
không đủ lý do để đốt một vòng LLM.

**Số request:** 5 vòng × 2 lệnh gọi ≈ **11 request mỗi lần polish**. Chạy 10
báo cáo/ngày là 110 request — thoải mái trong trần 1000/ngày. Ràng buộc thật sự
là **token theo độ dài báo cáo**, không phải số request. Vì P3, `polish` chỉ
gửi các block lỗi nên chi phí token mỗi vòng thấp hơn nhiều một lần viết lại
toàn bài.

## 7. Kiểm chứng reference qua API — 0 LLM quota

```
01_papers.json  →  lấy DOI  →  Crossref /works/{doi}    polite pool: 1 req/s + mailto
                              ↘  OpenAlex /works/doi:…    đã có sẵn plumbing
   →  so sánh: tác giả · năm · tập/số · trang · tiêu đề
   →  08_refcheck.md (bảng) + findings kind=ref_mismatch
```

- Chỉ tốn băng thông, **không tốn quota LLM**.
- Reference **không kiểm chứng được** ghi *"chưa xác minh"* — **tuyệt đối không**
  ghi "đúng", để không tạo cảm giác an toàn giả.
- Chỉ kiểm reference thực sự được trích trong report.

## 8. Định tuyến model — 100% free

```python
# core/budget.py — thêm vào ROLE_MODELS / ROLE_LABEL / ROLE_EFFORT
"polish": ["dots-studio/dots-3-note-preview:free",   # 7/7 lượt đo thành công
           "apodex/apodex-1.1-mini:free",           # 3/3, output 235k
           "google/gemma-4-31b-it:free"],           # 429 → chỉ slot cuối
"polish_reviewer": ["dots-studio/dots-3-note-preview:free",   # CHỈ model đo 7/7 ở reviewer
                     "apodex/apodex-1.1-mini:free",
                     "inclusionai/ling-3.0-flash-sante:free"],
```

Xếp theo **số đo thực nghiệm** ghi trong `budget.py:97-110`, không theo cảm tính:

- `dots-3-note-preview:free` — lượt duy nhất đo thành công ở **cả** manager /
  evidence / critic / **writer** / **reviewer** (7/7).
- `apodex-1.1-mini:free` — 3/3 live, reasoning-first, trần output 235k.
- `ling-3.0-flash-sante:free` — dự phòng đa năng.

**Đã loại:**
- `inclusionai/ling-3.1-flash` — **không có bản `:free`** (`budget.py:75-77`), tốn tiền thật.
- `liquid/lfm-2.5-2.6b:free` — trần 8k token, không đủ viết khối dài.
- `google/gemma-4-26b-a4b-it:free` — 429 hai lần, "chưa rõ thất thường hay triều miên".

Giữ bất biến có sẵn của repo: **mọi role ≥2 model**. `ROLE_EFFORT`:
`polish = "none"`, `polish_reviewer = "low"`.

> **Hệ quả của việc chỉ dùng model free:** độ tin cậy reviewer thấp hơn model
> trả phí. Thiết kế đã dự phòng bằng P1 — QC tất định quyết "sạch", reviewer
> chỉ tham khảo. Người dùng **không có** đường nâng lên model trả phí.

## 9. Prompt `polish`

```
Bạn sửa lỗi trình bày trong báo cáo học thuật.

CHỈ sửa những đoạn được đánh dấu. TUYỆT ĐỐI không thêm, không bớt, không
viết lại nội dung ngoài các đoạn đó.

BẤT BIẾN — không được đổi:
  · Mọi con số, đơn vị, tỷ lệ phần trăm
  · Mọi trích dẫn [n] và danh mục References
  · Kết luận và phạm vi của lập luận

CHỈ SỬA:
  · Chính tả, ngữ pháp
  · Mạch lập luận nội bộ
  · Trình bày theo đúng khối bị đánh dấu

ĐỘ CHÍNH XÁC:
  · "tăng 15%"      ← giữ
  · "tăng 15.0%"    ← đổi thành "tăng 15%"
  · "usurped"       → "đã chiếm đoạt"

Trả về đúng format:
@@@BLOCK <id>
<nội dung đã sửa>
@@@END <id>
```

Chỉ `excerpt` + `fix_hint` + ngữ cảnh ±3 dòng được gửi. Không gửi toàn bộ báo cáo.

## 10. Artifact mới

| File | Nguồn |
|---|---|
| `08_qc.json` | `crew_qc.scan()` |
| `08_refcheck.md` | `ref_verify` — bảng đối chiếu field |
| `08_report_polished.md` | `polish` |
| `08_review_polish.json` | `review` |
| `09_bibliography.bib` | từ `01_papers.json`, thuần tất định |
| `09_bibliography.ris` | tương thích Zotero, thuần tất định |

`08_review_polish.json`: `{score, criteria{chinh_ta, noi_dung, trinh_bay, nhat_quan},
verdict, remaining[], must_fix[]}`. Chấm 0–5 mỗi tiêu chí, giống khung
`reviewer` hiện có.

BibTeX/RIS chỉ gồm paper **thực sự được trích**. Không cần LLM.

## 11. UI (trang Labs)

Thêm cụm cạnh nút export hiện có (`ui_main.py:1592-1628`):

```
[ Chấm & Sửa (QC) ]   Ngôn ngữ: [Giữ ngôn ngữ hiện có ▾]   Số vòng: [5]
```

Combo ngôn ngữ có 3 lựa chọn: **Giữ ngôn ngữ hiện có** (mặc định — dùng
`crew.output_lang`, đã được `detect_lang()` suy ra từ câu hỏi ở `crew.py:964`) ·
**Nature-style English** · **Song ngữ VI⇄EN**. Lựa chọn này **khác trục** với
`output_lang`: report đã được viết theo ngôn ngữ câu hỏi, combo này quyết định
dịch sang ngôn ngữ nào hay giữ nguyên.

- Tiến trình ghi vào **timeline sẵn có** qua `crew._log` — không tạo widget mới.
- Panel kết quả: findings xếp `high → medium → low`; bấm để xem `excerpt` + `message`.
- Export: `.md` đã polish · PDF · **BibTeX** · **RIS** · bảng kiểm chứng ref.
- Bấm lại "Chấm & Sửa" được — QC tất định chạy vài giây, **0 request** nếu sạch.
- **Không có** combo chọn model: chỉ model free.

## 12. Xử lý lỗi

| Sự cố | Xử lý |
|---|---|
| Crossref 429 / timeout | Backoff, thử lại 1 lần, đánh dấu *chưa xác minh* |
| Mạng chết | Bỏ qua `ref_mismatch`, tiếp tục — ref check **không bao giờ** làm hỏng pipeline |
| QC ra 0 lỗi ngay từ đầu | Dừng luôn. **0 request.** Báo "sạch" + xuất BibTeX |
| `polish` trả về sai marker | Giữ nguyên bản trước, tính 1 vòng hỏng, dừng loop |
| `polish` làm hỏng citation | Khôi phục đoạn gốc (P2) + finding `high` |
| Hết quota giữa chừng | `BudgetExhausted` nổi lên như crew; giữ mọi artifact đã tạo |
| `08_report.md` không tồn tại | Chặn ngay, báo rõ, không gọi LLM |

## 13. Kiểm thử

Theo chuẩn `python-app/tests/test_core.py`: assert thuần, **không pytest, không
mạng**, Qt `offscreen`.

**Tất định (quan trọng nhất — chạy được 100%, không cần LLM):**
1. Fixture `.md` cố tình chứa lỗi biết trước → assert `qc` bắt **đúng loại đó**.
2. **Chống báo động giả:** fixture hoàn toàn sạch → assert `qc.findings == []`.
   Test quan trọng nhất trong spec — nếu quét báo động giả, người dùng bỏ dùng ngay.
3. Độ phủ spelling: 200 từ tiếng Việt sai dấu → assert ngưỡng phủ hiện được.
4. Khôi phục citation: giả lập polish chế `[9]` khi chỉ có 5 paper → assert khôi phục.
5. Không hội tụ: findings không đổi giữa 2 vòng → assert loop dừng.
6. Trần 5 vòng → assert đúng 5 lần gọi.
7. Ngưỡng 30%: `prev_n` là số lỗi `high`+`medium`; giảm 1 trong 12 → assert dừng.
8. `output_lang` được `detect_lang()` suy ra từ câu hỏi (`crew.py:964`) → assert lựa chọn "Giữ ngôn ngữ" không ghi đè nó.

**Mạng (stub, không gọi thật):** Crossref trả 200 / 404 / 429 / timeout → assert
cả 4 đường đi đúng, và 429 **không** bị ghi nhầm thành "đúng".

**Hợp đồng:** mọi role trong `ROLE_MODELS` ≥2 model · chữ ký `harden_report` /
`coverage_gaps` không đổi · `BUDGET` vẫn đếm đúng request của polish.

## 14. File thay đổi

| File | Loại | Dòng ~ | Nội dung |
|---|---|---|---|
| `core/crew_qc.py` | **MỚI** | 380 | 8 bộ quét, `signature()`, 0 dependency |
| `core/crew_polish.py` | **MỚI** | 260 | Orchestrator 5 bước, prompt, quy tắc dừng |
| `core/services.py` | sửa | +60 | `crossref_lookup()` |
| `core/budget.py` | sửa | +10 | role `polish`, `polish_reviewer` |
| `core/ui_main.py` | sửa | +130 | Nút Chấm & Sửa, panel findings, 4 nút export |
| `tests/test_core.py` | sửa | +180 | 7 nhóm test §13 |

## 15. Rủi ro đã biết

1. **Spelling tiếng Việt offline sẽ sót.** Bảng ngữ âm không bao phủ hết.
   Chấp nhận độ phủ chứ không tuyệt đối. `severity="low"`, và người dùng bỏ
   được nhóm đó qua UI.
2. **Claim drift khó ngưỡng.** Ngưỡng `difflib` quá thấp → ồn, quá cao → sót.
   Chọn mặc định, ghi kèm để dễ chỉnh sau khi đo trên báo cáo thật.
3. **Model free có thể làm hồng block đã sửa.** Đã giảm thiểu bằng P3 (chỉ sửa
   block lỗi) + P2 (kiểm lại citation). Bản trước luôn được giữ để khôi phục.
4. **5 vòng có thể không đủ.** Báo cáo bẩn nặng có thể cần hơn. Trần cứng 5;
   UI hiện rõ "đạt trần, còn N lỗi" thay vì im lặng.
5. **Không có LLM trong ref verify nên không bắt được lỗi ngữ nghĩa** của
   reference (ví dụ tên tác giả đúng tiếng Việt hóa sai). Ngoài phạm vi.