# Log triển khai — 3 Phase nâng cấp Crew nghiên cứu & viết báo

Ngày: 2026-10-07 · Người thực hiện: AI (Muse Spark) + chủ project
Phạm vi: `python-app/core/` — hệ thống CrewAI DAG (manager → literature → data →
experiment → evidence → writer → reviewer), pool model free OpenRouter
(trừ Nemotron theo yêu cầu), 8 nguồn paper.

Mục tiêu: báo cáo viết ra là bài hoàn thiện, đầy đủ nguồn thật, không bịa số
liệu/trích dẫn.

---

## 1. Tổng quan 7 ý tưởng → 3 phase

| # | Ý tưởng | Phase | File mới | Trạng thái |
|---|---------|-------|----------|------------|
| 6 | Tiered Models (Eco/Balanced/Premium) | 1 | — (sửa `config.py`, `budget.py`, `crew.py`, `workers.py`, `ui_main.py`) | ✅ xong |
| 4 | Semantic Gap Detection | 1 | `core/crew_gap.py` | ✅ xong |
| 1 | Citation Verifier (multi-hop) | 2 | `core/crew_verifier.py` + node `verify` trong `crew_graph.py` | ✅ xong |
| 7 | Self-Consistency Voting (ensemble) | 2 | `core/crew_ensemble.py` | ✅ xong |
| 2 | Two-Stage Literature (taxonomy + deep reader) | 3 | `core/crew_taxonomy.py` | ✅ xong |
| 3 | Evidence-Based Experiment (inventory + labeling) | 3 | `core/crew_inventory.py` | ✅ xong |
| 5 | Structured Reasoning Chain (JSON + reflection) | 3 | `core/crew_reasoning.py` | ✅ xong |

Nguyên tắc xuyên suốt: **mọi tính năng mới đều có fallback an toàn** (lỗi →
bỏ qua, đi tiếp pipeline cũ) và **bị khóa bởi `budget_mode`** — eco/balanced
giữ nguyên hành vi cũ, chỉ premium mới tốn thêm requests.

---

## 2. Phase 1 — Quick Wins

### 2.1. Ý tưởng 6: Tiered Models (`config.py`, `budget.py`)

- Thêm `CREW_BUDGET_MODES` trong `core/config.py`:

  ```python
  eco:      max_rounds=1, paper_per_source=4, tất cả enable_*=False
  balanced: max_rounds=2, paper_per_source=6, enable_gap_detection=True (mặc định)
  premium:  max_rounds=3, paper_per_source=8, deep_papers=True, bật hết
  ```
- `budget.py`: thêm 5 role mới vào `ROLE_MODELS`/`ROLE_LABEL`/`ROLE_EFFORT`:
  `taxonomy`, `deep_reader`, `verifier`, `reflection`, `judge`
  (mỗi role ≥2 model — test bắt buộc).
- `crew.py`: `Crew.__init__` nhận thêm `budget_mode="balanced"`;
  `stage1_papers` đọc `paper_per_source` từ mode (deep checkbox cũ vẫn ưu tiên
  cao nhất để giữ hành vi cũ); `run()` ghi `budget_mode` vào summary.
- `workers.py`: `CrewWorker` nhận + truyền `budget_mode`.
- `ui_main.py`: thêm `cbo_budget` (Eco/Balanced/Premium, lưu setting
  `crew_budget_mode`), truyền vào `CrewWorker` khi bấm chạy.

### 2.2. Ý tưởng 4: Semantic Gap Detection (`core/crew_gap.py`, mới)

- 4 hàm pure-code (0 requests LLM):
  - `extract_concepts(roadmap)` — rút thuật ngữ viết hoa (RAG, GPT-4…) từ
    title/subquestions/literature_focus/experiment_spec (khớp schema roadmap
    thật, không phải `aspects` như bản nháp đầu).
  - `coverage_analysis(concepts, papers)` — fuzzy match từng concept trong
    title+abstract+why+claim; trả `covered/gaps/coverage_rate`.
  - `gap_queries(gaps, question)` — tạo tối đa 2 query targeted
    (`"{gap} {main_topic}"`).
  - `should_expand(...)` — chỉ mở rộng khi coverage <60% + có gaps + kept ít
    so với roadmap.
- Tích hợp trong `node_literature` (`crew_graph.py`): chạy sau `stage1_papers`,
  chỉ khi `enable_gap_detection` (balanced/premium). Kết quả judge đợt gap
  được gắn prefix `[GAP]` vào `why` để truy vết. Lưu `01d_gap_analysis.md`.

---

## 3. Phase 2 — Core Quality

### 3.1. Ý tưởng 1: Citation Verifier (`core/crew_verifier.py`, mới + node mới)

- `extract_claims(literature_md)` — rút claims có `[n]`/`[n,m]`/`[n-m]` theo
  dòng (bỏ header `#`), trả `citations/line_no`.
- `verify_claim_batch` / `verify_all_claims` — judge LLM theo batch 5 claims,
  verdict `SUPPORTS | CONTRADICTS | NOT_MENTIONED`, kèm confidence.
- Node `verify` mới trong DAG: sau `evidence`, trước `synthesizer`
  (deps `["literature", "evidence"]`). **Luôn tồn tại trong `NODES` nhưng tự
  skip ở eco/balanced** (`return {"verify": None}`) nên pipeline cũ không đổi.
- Kết quả: `verification.json` + `evidence_verify.md`; claims đáng ngờ →
  `crew.warnings` + cảnh báo chèn vào prompt synthesizer.
- DAG research giờ có **11 node** (10 cũ + verify); forecast vẫn bỏ `experiment`.

### 3.2. Ý tưởng 7: Self-Consistency Voting (`core/crew_ensemble.py`, mới)

- `pick_majority_json` — vote JSON theo Jaccard similarity của key phẳng.
- `ask_ensemble(crew, role, stage, messages, voters=3)` — chạy N model cho cùng
  prompt rồi vote. Mô phỏng `force_model` bằng cách tạm hoán đổi slot 0 của
  `ROLE_MODELS[role]` (vì `Crew.ask` không có tham số force) — có restore
  trong `finally`, thread-safe ở mức đủ dùng vì mỗi voter gọi tuần tự.
- Áp dụng cho **manager** (roadmap) và **reviewer** (verdict), chỉ ở premium;
  hỏng → fallback 1 model như cũ. Ghi log voters/winner để chẩn đoán.

---

## 4. Phase 3 — Advanced

### 4.1. Ý tưởng 2: Two-Stage Literature (`core/crew_taxonomy.py`, mới)

- `classify_papers` (role `taxonomy`, +1 req): xếp papers vào
  core(≤3)/context/methods(≤4)/contrast(≤2); paper chưa xếp dồn vào context
  (không mất paper); fallback khi LLM hỏng.
- `deep_read_core_papers` (+3 req): đọc sâu top-3 core (abstract + extended
  ar5iv, cắt 6000 ký tự), trích claims/methods/results/limitations có
  confidence; số liệu giữ nguyên văn bản gốc.
- Kết quả gắn vào `paper["deep_read"]` để `stage2_literature`/writer dùng số
  thật; lưu `02c_taxonomy.json`, `02c_deep_reads.json`, `02c_taxonomy.md`.

### 4.2. Ý tưởng 3: Evidence-Based Experiment (`core/crew_inventory.py`, mới)

- `scan_resources(papers)` — **pure code, LUÔN chạy ở mọi mode**: regex quét
  datasets (MS MARCO, ImageNet, HumanEval…), APIs (GitHub/arXiv/HF…), metrics
  (nDCG@k, BLEU…) từ title+abstract+extended. Lưu `03c_resources.json`.
- `inventory_constraint_text` — câu ràng buộc chèn vào spec trước khi viết
  code (premium strict hơn: cấm tuyên bố synthetic là số thật).
- `label_results(code, results)` — gắn `is_real/data_kind`:
  code chứa `SYNTHETIC DATA`/`np.random.randn`/… → synthetic.
- `result_banner` — writer/harden dùng để gắn nhãn mục Kết quả.

### 4.3. Ý tưởng 5: Structured Reasoning (`core/crew_reasoning.py`, mới)

- `build_structured_reasoning` (+1 req, role `synthesizer`): sinh JSON
  `{connections, patterns, knowledge_gaps}`.
- `reflect_reasoning` (+1 req, role `reflection`): loại connections trích paper
  không tồn tại, flag confidence <0.6, xin verdict `sound|shaky`.
- `reasoning_context_text` — chuyển JSON đã validate thành context chèn vào
  prompt prose synthesizer (cùng cảnh báo verifier).
- Lưu `synthesis_reasoning.json` + `synthesis_reflection.json`.

---

## 5. Lỗi gặp + kết quả ngoài dự đoán (đã xử lý)

| # | Lỗi / bất ngờ | Cách xử lý |
|---|---------------|------------|
| 1 | Test collection rớt: `vai trò inventory cần ít nhất 2 model` — test bắt mọi role trong `ROLE_MODELS` có ≥2 model, mà inventory là pure-code nên để `[]` | Xóa `inventory` khỏi `ROLE_MODELS`/`ROLE_LABEL` (giữ module pure-code độc lập) |
| 2 | Test rớt: `len(NODES) == 10` nhưng có 11 (thêm node verify) | Cập nhật test → 11 + chú thích verify tự skip ở eco/balanced |
| 3 | Test rớt: `layers[3] == ["synthesizer"]` — giờ là `["verify"]` | Cập nhật test: tầng 3 = verify, synthesizer → tầng 4, critic/idea → 5, writer → 6, reviewer → 7 |
| 4 | Nháp đầu `extract_concepts` đọc `roadmap["aspects"]` — schema thật dùng `subquestions`/`literature_focus` | Viết lại hàm theo schema thật trong `crew_graph.DEFAULT_ROADMAP` |
| 5 | `Crew.ask` không có `force_model` cho ensemble | Mô phỏng bằng tạm hoán đổi slot 0 `ROLE_MODELS[role]`, restore trong `finally` |
| 6 | Smoke test in emoji ⚠️ lỗi `UnicodeEncodeError cp1252` trên console Windows | Chỉ là lỗi hiển thị console, không phải bug — chạy lại với `stdout.reconfigure(utf-8)` thì pass |
| 7 | Ngoài dự đoán (tốt): full DAG mock vẫn **13 requests** như cũ ở balanced — gap detection không kích hoạt vì coverage đủ, chứng tỏ gate `should_expand` hoạt động đúng, không tốn request thừa | Không cần sửa gì; premium mới phát sinh thêm requests |

Kết quả kiểm chứng cuối:
- `py_compile` 12 file core: **COMPILE_OK**.
- `pytest tests/`: collection sạch (test suite dạng script, chạy ở import),
  research 13 req / forecast 12 req / paper = research — đúng quan hệ cũ.
- Smoke test pure-code (gap/inventory/ensemble/verifier/reasoning): **ALL_SMOKE_OK**.

---

## 6. Ước tính requests theo mode (khi chạy thật, chưa tính retry)

| Mode | Base | +Gap | +Verify | +Tax/Deep | +Ensemble | +Reason | Tổng |
|------|------|------|---------|-----------|-----------|---------|------|
| Eco | ~50 | — | — | — | — | — | **~50** |
| Balanced | ~80 | +0-1 | — | — | — | — | **~80** |
| Premium | ~80 | +1 | +2-3 | +4 | +4 (mgr+rev) | +2 | **~95-110** |

---

## 7. File thay đổi / thêm mới (tổng hợp)

Mới (7): `crew_gap.py`, `crew_verifier.py`, `crew_ensemble.py`,
`crew_taxonomy.py`, `crew_inventory.py`, `crew_reasoning.py`, `IMPLEMENTATION.md`.

Sửa (6): `config.py` (CREW_BUDGET_MODES), `budget.py` (5 role mới),
`crew.py` (budget_mode + per_source + summary), `crew_graph.py` (node verify,
ensemble mgr/rev, taxonomy, inventory, reasoning, run_graph max_revise,
artifacts), `workers.py` (passthrough), `ui_main.py` (dropdown Eco/Balanced/
Premium), `tests/test_core.py` (node count 10→11, layers).

---

## 8. Test premium thật (2026-10-08)

Câu hỏi (ngẫu nhiên): *"So sánh các kỹ thuật lượng tử hóa (quantization) để
chạy mô hình ngôn ngữ lớn trên máy cá nhân: GPTQ, AWQ và GGUF"*
— `budget_mode="premium"`, `max_papers=6`, `allow_run=False`
(thí nghiệm không chạy = mặc định UI an toàn).

Run dir: `%LOCALAPPDATA%\NewsReports\crew\run-20261008-080546\`

### 8.1. Số liệu thực đo

| Chỉ số | Giá trị |
|--------|---------|
| Thời gian | 1339s (~22 phút) |
| Requests | 47 (quota đếm 45) — thấp hơn ước tính 95-110 vì gate hoạt động tốt |
| Tokens | 233.345 |
| Papers giữ | 6 (3 ban đầu + 3 từ gap expansion) |
| Verdict | Revise (hết 3 vòng premium) → reviewer 29/100 → **gắn banner đỏ** (đúng thiết kế: không giấu báo cáo yếu) |
| Model usage | dots-3-note ×18, ling-3.1-flash ×14, apodex ×12 (10 tính quota), north-mini-code ×2, lfm-2.5 ×1 |

### 8.2. Từng tính năng mới đã chứng minh hoạt động

- **Ensemble manager**: 3 voters (dots OK, ling 429×2 → loại, apodex OK),
  vote 2 outputs hợp lệ → winner dots-3-note. Fallback 429 đúng như thiết kế.
- **Gap detection**: coverage 33% (6/18 concepts) → phát hiện 12 gaps thật sự
  liên quan (GGUF, WikiText2, Perplexity, Latency…) → expansion thêm 3 papers.
- **Taxonomy**: CORE=0 (model phân loại bỏ trống nhóm core — điểm yếu đã biết,
  xem 8.3), nhưng fallback "top theo score" cứu được deep reads.
- **Deep reader**: trích SỐ THẬT khớp paper gốc — PPL 7.43/8.12 (AWQ),
  speedup 3.25x A100 / 4.5x A6000 + "4 GPU-giờ cho 175B" (GPTQ, đúng paper).
- **Verifier**: 10 claims → 8 SUPPORTS, 2 NOT_MENTIONED với lý do hợp lý
  (1 claim là đề xuất nghiên cứu bị trích sai, 1 số nằm ngoài excerpt cụt).
  Cảnh báo lan tới synthesizer + warnings báo cáo.
- **Reviewer ensemble**: vote đa số, hoạt động qua cả 3 vòng revise.
- **Harden**: stub Kết quả/Thảo luận/Kết luận (không chạy thí nghiệm), thay
  References bằng đúng 6 papers thật (GPTQ 2210.17323, AWQ 2306.00978… —
  kiểm tra URL đều tồn tại).
- **Quality gate**: 29/100 < 70 → banner đỏ đầu báo cáo + giữ nguyên bài
  (không xóa, không giấu).

### 8.3. Vấn đề phát hiện khi chạy thật

1. **Taxonomy CORE rỗng**: model phân loại không xếp paper nào vào core dù
   GPTQ/AWQ rõ ràng là core. May có fallback top-score nên deep reads vẫn
   chạy. → Cải tiến tương lai: ép prompt taxonomy "core không được rỗng khi
   có papers điểm cao", hoặc auto-fill core = top-3 score khi rỗng.
2. **ling-3.1-flash 429 triền miên** trong lượt này (manager, critic, idea,
   reviewer đều dính) — apodex/dots gánh thay tốt, nhưng nếu cả 3 cùng 429
   thì lượt chạy sẽ chết. Cơ chế hiện tại đã đủ (fallback + skip 403/404),
   chỉ cần theo dõi.
3. **Thực tế rẻ hơn ước tính** (47 vs ~100 requests): ước tính ban đầu cộng
   dồn worst-case mọi nhánh; gate (should_expand, skip khi đủ) cắt được
   nhiều. Cập nhật bảng mục 6 khi có thêm lượt chạy.

### 8.4. Review báo cáo lượt 1 (đọc tay toàn bộ artifact)

- **Literature (`02_literature.md`)**: cấu trúc tốt (câu hỏi → 4 hướng tiếp cận
  → so sánh → gaps → câu hỏi mở), số liệu trích đúng deep reads (1% salient
  weights [3], 4 GPU-giờ [2]). Điểm trừ: paper [4] không abstract nhưng vẫn
  được trích 2 lần — verifier đã flag 1/2 claims này (NOT_MENTIONED).
- **Reasoning JSON**: 4 connections có confidence phân biệt được (0.75-0.8 cho
  quan hệ chắc, 0.4-0.5 cho quan hệ yếu) → reflection flag đúng 2 cái yếu.
  Gaps trùng khớp với mục Hạn chế của báo cáo → pipeline nhất quán.
- **Reviewer (29/100)**: must_fix cụ thể, đúng bệnh (đòi chạy thí nghiệm thật,
  kiểm chứng [4]/[1], điền Kết quả). Verdict Revise × 3 vòng không hội tụ vì
  yêu cầu "chạy thí nghiệm thật" không thỏa mãn được ở chế độ chỉ-đọc —
  đúng trường hợp dừng sớm đã thiết kế (so chữ ký must_fix), nhưng ở đây mỗi
  vòng must_fix khác nhau nên chạy hết 3 vòng. Chấp nhận được.
- **Kết luận review**: báo cáo trung thực, không bịa số — đạt mục tiêu đề ra.
  Điểm thấp là do thiếu thí nghiệm + tài liệu mỏng, không phải do ảo giác.

### 8.5. Bugs phát hiện khi review (đã fix, test suite vẫn pass)

1. **Inventory race (nặng)**: `node_experiment` chạy SONG SONG với
   `node_literature` ở tầng 1 → `scan_resources` quét lúc `crew.papers == []`
   → `03c_resources.json` luôn rỗng. Fix: finalize lại trong `node_evidence`
   (deps gồm cả experiment + literature) — quét lại + label lại results, ghi
   đè 2 artifact. Kiểm chứng lượt 2: `datasets=2, has_real_data=true`.
2. **Taxonomy CORE rỗng**: model không xếp paper nào vào core. Fix 2 lớp:
   prompt thêm "KHÔNG được để rỗng" + `ensure_core()` auto-fill top-3 score
   (pure code). Kiểm chứng lượt 2: core=2 mà KHÔNG cần auto-fill → prompt đã
   có tác dụng (lưới an toàn giữ lại phòng trường hợp xấu).
3. **`01_papers.json` stale**: gap expansion append vào `crew.papers` SAU khi
   `stage1_papers` đã ghi file → file có 4/8 papers (summary + báo cáo nói 8).
   Fix: ghi đè `01_papers.json` trong `node_literature` trước
   `stage2_literature`.
4. **Headings bẩn**: model copy desc prompt + tag HTML rác vào heading
   (`## 6. Thảo luận (…có/không]</b> endors</b>…)`). Fix: `clean_headings()`
   pure-code trong `crew.py`, gọi trước `harden_report` (xóa tag HTML + phần
   `(...)` cuối dòng heading, không chạm thân bài). Đã unit-test tay.
5. **Không phải bug**: query "sánh kỹ thuật…" thiếu "So" là do `limit=7` +
   ưu tiên từ latin (thiết kế đúng — arXiv lập chỉ mục tiếng Anh), kết quả
   vẫn trúng GPTQ/AWQ. Không sửa.

## 9. Test case 2 — RAG retrieval (chủ đề giàu tài liệu, 2026-10-08)

Câu hỏi: *"So sánh các phương pháp cải thiện truy xuất trong RAG: embedding
dày DPR Contriever BGE, reranker cross-encoder và truy xuất lai hybrid"* —
chọn vì tài liệu dồi dào (DPR, Contriever, BGE, ColBERT, cross-encoder,
hybrid, HyDE) + benchmarks chuẩn (MS MARCO, BEIR, MTEB, NQ) để kiểm chứng
fix inventory. Premium, max_papers=8, allow_run=False.

Run dir: `%LOCALAPPDATA%\NewsReports\crew\run-20261008-092652\`

| Chỉ số | Lượt 1 (quantization) | Lượt 2 (RAG) |
|--------|----------------------|--------------|
| Thời gian | 1339s | 1180s (~20 phút) |
| Requests | 47 | 45 |
| Papers | 6 (3+3 gap) | 8 (4+4 gap) |
| Gap | 12 gaps, coverage 33% | 8 gaps, coverage 56%, query targeted "MonoBERT Contriever", "BEIR Contriever" |
| Taxonomy core | 0 (chưa fix) | 2 (không cần auto-fill) |
| Inventory | rỗng (bug) | datasets=2, has_real_data=true (đã fix) |
| Verifier | 10 claims, 8 verified | có 2 suspects → warnings |
| Reviewer | 29/100 | 32/100 → banner đỏ |
| `01_papers.json` | stale 4/8 (bug) | đã fix code, lượt sau đủ 8/8 |

Nhận xét lượt 2:
- Báo cáo RAG đầy đủ 8 mục, trích dẫn đúng ([7] survey dense retrieval,
  [5] MTEB, [4] LURE-RAG…), Hạn chế tự nhận [1][2][3] thiếu abstract.
- Reviewer vẫn chấm thấp (32/100) vì cùng 2 nguyên nhân cấu trúc: không chạy
  thí nghiệm + papers thiếu abstract — không phải do ảo giác. Muốn báo cáo
  đạt điểm cao cần: (a) bật chạy code (allow_run) để có số thật, (b) chủ đề
  mà papers có abstract đầy đủ. Đây là giới hạn đúng đắn của hệ thống, không
  phải lỗi.

## 10. Test case 3 — RAG + allow_run=True (2026-10-08)

Cùng câu hỏi lượt 2 nhưng bật chạy code (backend duy nhất: subprocess, WSL
chưa chuẩn bị). Mục tiêu: có số thật → reviewer Accept? harden giữ số đo?

Run dir: `%LOCALAPPDATA%\NewsReports\crew\run-20261008-100252\`

| Chỉ số | Lượt 2 (chỉ-đọc) | Lượt 3 (allow_run) |
|--------|------------------|--------------------|
| Requests | 45 | 50 (+1 tự sửa code, còn lại do phân bố 429) |
| Reviewer | 32/100 | 33/100 → banner đỏ |
| Verdict | Revise ×3 | Revise ×3 |
| Thí nghiệm | Bỏ qua (đúng) | **Thất bại: backend wsl chưa sẵn sàng, exit=-1** |
| Lỗi font | không | **CÓ — banner đỏ 🈲 đã gắn (cơ chế hoạt động thật)** |

### 10.1. BUG #5: backend chưa sẵn sàng vẫn tốn request tự sửa + ran=True sai

Chuỗi sự kiện: setting `crew_sandbox="auto"` → `SB.run` thử wsl dù chưa chuẩn
bị → exit=-1, stdout rỗng. Vì output không chứa "No module named", hệ thống
tưởng lỗi LOGIC → tốn 1 request coder tự sửa + chạy lại → fail tiếp (lỗi môi
trường, sửa code vô ích). Đã vậy `ran=True` dù chưa thực thi dòng nào.

Fix trong `stage5_run` (`crew.py`):
1. Nhận diện lỗi môi trường (`"chưa sẵn sàng" in res.note`) → skip vòng tự
   sửa, log hướng dẫn "Chuẩn bị sandbox".
2. `ran = not env_broken`: chỉ False khi chưa thực thi gì. Giữ `ran=True`
   cho exit!=0 do thiếu gói/lỗi logic (test cũ dòng 2444 bắt buộc, analyst
   cần phân biệt "chạy hỏng" với "chưa chạy").

### 10.2. CJK glitch xuất hiện thật — cơ chế chống chữ Hán hoạt động

Lượt 3 là lần đầu model chèn chữ Hán vào báo cáo. Chuỗi phòng thủ chạy đúng:
scrub → `[lỗi font]` → reviewer bắt Revise → hết 3 vòng còn sót → banner đỏ
"ĐỪNG trích dẫn các câu này". Không cần fix thêm.

### 10.3. Kết luận sau 3 lượt chạy thật

Muốn báo cáo đạt Accept cần ĐỦ 3 điều kiện (thiếu 1 là rớt):
(a) papers có abstract đầy đủ (nguồn Crossref/DOAJ hay thiếu),
(b) backend sandbox sẵn sàng (WSL đã "Chuẩn bị" hoặc chọn subprocess),
(c) câu hỏi có số liệu khả thi trên CPU-only.
Hệ thống hiện tại trung thực với cả 3 — không bịa để đạt điểm. Đây là hành vi đúng.

## 11. Task kind mới: survey — Tổng quan nghiên cứu KHÔNG cần code/sandbox

Yêu cầu người dùng: chỉ muốn crew viết báo cáo nghiên cứu (bài toán, nội dung,
phân tích) mà không dính dáng sandbox/chạy code. Trả lời: **được** — thêm loại
nhiệm vụ thứ 4 `survey`, theo đúng mẫu `forecast` (loại đã bỏ nhánh code).

Triển khai:
- `crew.py`: `TASK_KINDS += survey`; `REPORT_STRUCTURES["survey"]` 8 mục
  (Tóm tắt → Giới thiệu → Tổng quan tài liệu → Phân tích và so sánh →
  Khoảng trống → Hạn chế → Kết luận → Tham khảo), KHÔNG có Thí nghiệm/Kết quả;
  writer nhánh riêng (cấm bịa số, số trong paper phải kèm [n]); harden đi nhánh
  `_harden_no_experiment` (survey không bao giờ có số vì không chạy code nên
  nhánh `has_numbers` không chạm `_sec("ket_qua")` thiếu key — đã kiểm tra).
- `crew_graph.py`: `nodes_for_kind`/`artifacts_for_kind` bỏ nhánh experiment
  cho survey (chung `_NO_CODE_KINDS` với forecast); manager/critic/idea có
  kind_line survey; **reviewer rubric riêng: CẤM must_fix dạng "chạy thí nghiệm
  thật", chấm bao quát/so sánh/trích dẫn/trung thực** — sửa đúng nguyên nhân
  reviewer 29-33/100 ở các lượt trước.
- `ui_main.py`: combo thêm "Tổng quan nghiên cứu" ở CUỐI (index 0-2 cũ đã lưu
  setting không lệch).
- `tests`: cập nhật `TASK_KINDS`, combo count 3→4, test DAG survey + test chạy
  trọn survey mock (11 requests, Accept, khung đúng, không code).

## 12. Demo survey thật (balanced, 2026-10-08)

Câu hỏi: *"Tổng quan cơ chế attention: từ Bahdanau đến Transformer và các biến
thể Linformer Performer FlashAttention"*. Run dir:
`%LOCALAPPDATA%\NewsReports\crew\run-20261008-150132\`

| Chỉ số | Giá trị |
|--------|---------|
| Thời gian / requests | 712s (~12 phút) / **22** (rẻ nhất từ trước tới nay) |
| Papers | 3/18 (judge giữ chặt) |
| Khung báo cáo | đúng survey, headings sạch (clean_headings hoạt động) |
| Reviewer | 58/100 (cao gấp đôi research — rubric survey không trừ điểm thí nghiệm) |

### 12.1. BUG #6 (đã fix): trích dẫn bịa sống sót qua revise

Writer trích [4]–[8] trong khi chỉ có 3 papers; coverage gate bắt được
("bịa: [4,5,6,7,8]"), reviewer bắt sửa, nhưng 2 vòng revise writer bịa lại y
hệt → bản cuối vẫn treo [4]–[8] trong khi refs chỉ có [1]–[3]. Harden cũ chỉ
thay mục refs, không chạm thân bài.

Fix trong `run_graph` (cạnh banner CJK): sau revise, quét `coverage_gaps` lần
cuối — còn `bad` thì gắn banner đỏ liệt kê đúng số bịa + append warnings.
Lý do không xóa số trong thân bài: xóa làm câu mất nghĩa mà không ai biết;
banner giữ minh bạch (đúng triết lý hệ thống).

## 13. Việc còn lại

1. Tùy chọn: vẽ knowledge graph từ `synthesis_reasoning.json` lên UI.
2. Tùy chọn: eco pool model rẻ hơn (hiện eco mới chỉ giảm requests).
3. Chuẩn bị sandbox WSL trên máy test rồi chạy lại lượt 3 để kiểm chứng đường
   "có số thật → Accept" đi hết được không.
