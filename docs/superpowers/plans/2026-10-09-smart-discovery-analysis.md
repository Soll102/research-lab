# Smart Discovery & Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Nâng cấp pipeline tìm + phân tích tài liệu của crew AI (multi-strategy search, smart rerank, lightweight analysis) trong ngân sách ~30–50 requests/báo cáo.

**Architecture:** 3 modules mới pure-code-first (`crew_search`, `crew_rerank`, `crew_analysis`) tích hợp vào `node_literature` hiện tại; LLM chỉ làm triage/judge/metadata/deep-read; mọi tầng có fallback về hành vi cũ.

**Tech Stack:** Python (PySide6 desktop app), scikit-learn TF-IDF+KMeans (đã có trong sandbox deps), OpenRouter free models, decisions API (mercury triage).

**Spec:** `docs/superpowers/specs/2026-10-09-smart-discovery-analysis-design.md`

## Global Constraints

- Chỉ dùng model free OpenRouter; tổng ≤ 60 requests/run mock (mục tiêu thật ~30–50).
- Không sửa chữ ký hàm cũ nào; tham số mới phải có default giữ hành vi cũ.
- Eco mode (`enable_smart_search=False`) chạy flow cũ 100%, không gọi code mới.
- Test duy nhất: `cd python-app; python tests/test_core.py` (script assert-thuần, stub toàn bộ mạng, không chạm store.json thật). Không dùng pytest.
- Không commit git (user chưa yêu cầu); không thêm dependency mới.
- Mọi LLM call đi qua `Crew.ask()` / `mercury_triage()` (quota + fallback), không gọi `services.chat_complete` lẻ.

## Review Focus

- sklearn không có sẵn lúc runtime → `cluster_papers` phải trả rỗng chứ không raise; test T2b pin điều này.
- Judge trả thiếu key `role` hoặc role lạ → mặc định `"empirical"`, không rớt `stratified_select`; test T3b pin.
- Paper abstract rỗng + không arxiv_id → metadata/deep-read bỏ qua êm, literature vẫn viết được; test T5b pin.
- Triage/judge trả `idx` vượt danh mục brief → bỏ mục đó, không khớp nhầm paper; test T3c pin.
- `build_queries` với câu hỏi toàn stopwords (vd "Nghiên cứu là gì") → fallback `search_queries()` cũ, không trả rỗng; test T1b pin.

---

### Task 1: M1 multi-strategy search (`crew_search.py`)

**Files:**
- Create: `python-app/core/crew_search.py`
- Test: `python-app/tests/test_core.py` (append block `[10g]`, cuối file trước `[11]`)

**Interfaces:**
- Consumes: `crew.keyword_query(q: str, limit=7) -> str`, `crew.search_queries(q) -> list[str]`, `crew_tools._ascii_keywords(s) -> str`, `crew._STOPWORDS: set[str]`
- Produces: `SYNONYMS: dict[str, list[str]]`, `detect_domain(text: str) -> str` (`"medical"|"econ"|"cs"`), `build_queries(question: str, roadmap: dict, max_queries: int = 6) -> list[str]`, strategy classes `KeywordStrategy / SemanticExpandStrategy / DomainStrategy / TemporalStrategy` (mỗi class có `generate_queries(question, roadmap) -> list[str]`)

- [ ] **Step 1: Write failing tests T1/T1b** — append vào `tests/test_core.py`:
```python
print("[10g] smart search")
from core import crew_search as SR
qs = SR.build_queries("Research rerankers for RAG retrieval", {})
assert 4 <= len(qs) <= 6 and all(q.strip() for q in qs)
assert any("foundation model" in q or "cross-encoder" in q for q in qs), qs
qm = SR.build_queries("Hieu qua dieu tri ung thu clinical trial", {})
assert any("clinical trial" in q for q in qm), qm
assert SR.detect_domain("patient drug dose") == "medical"
assert SR.detect_domain("GDP fiscal policy") == "econ"
assert SR.build_queries("Nghien cuu la gi", {}) == SR.build_queries("Nghien cuu la gi", {}) and len(SR.build_queries("Nghien cuu la gi", {})) >= 1
ok("smart search: 5-6 queries, expand + domain, fallback khong rong")
```
- [ ] **Step 2: Run to verify it fails** — Run: `cd python-app; python tests/test_core.py` → Expected: FAIL `ModuleNotFoundError: core.crew_search` (suite dừng ở `[10g]`).
- [ ] **Step 3: Implement `crew_search.py`** — 4 strategy classes + `SYNONYMS` (~60 entries: AI/CS + medical + econ theo spec §4.1) + `detect_domain` (regex medical/econ, default `"cs"`) + `build_queries` (gộp, khử trùng giữ thứ tự, fallback `search_queries()` khi rỗng). Không gọi LLM.
- [ ] **Step 4: Run suite** — Run: `cd python-app; python tests/test_core.py` → Expected: PASS toàn bộ, có dòng `PASS smart search`.
- [ ] **Step 5: Regression check** — Expected: số `tests PASS` = baseline cũ + 1, không test cũ nào rớt.

### Task 2: M2 rerank pure-code (`crew_rerank.py`, không LLM)

**Files:**
- Create: `python-app/core/crew_rerank.py`
- Test: `python-app/tests/test_core.py` (append block `[10h]`)

**Interfaces:**
- Consumes: `crew.prefilter_candidates(papers, keywords, top_n, pin_ids)`, `crew.scored_keep(pick, max_papers, min_keep, max_per_source)`, `crew_gap.extract_concepts`, `crew._STOPWORDS`
- Produces: `cluster_papers(papers, n_clusters=5) -> dict` (`{"labels","names","members"}`), `coverage_prefilter(papers, keywords, top_n, pin_ids=()) -> list[dict]` (thêm `cluster_id`, bonus +1.5), `extract_concepts_v2(roadmap) -> list[str]`, `stratified_select(scored, cand, max_papers, clusters) -> tuple[list, list]`

- [ ] **Step 1: Write failing tests T2/T2b/T3/T3b/T3c/T4**:
```python
print("[10h] smart rerank")
from core import crew_rerank as RR
_p = [{"id": f"a{i}", "title": "Transformer reranker retrieval", "abstract": "dense passage retrieval",
       "published": "2024-01-01", "venue": "SIGIR", "citations": i} for i in range(5)]
_p += [{"id": f"b{i}", "title": "Clinical trial cancer drug", "abstract": "patient survival oncology",
        "published": "2023-01-01", "venue": "J Med", "citations": i} for i in range(5)]
cl = RR.cluster_papers(_p, 2)
assert len(cl["names"]) == 2 and all(cl["names"]) and len(cl["labels"]) == 10
assert RR.cluster_papers(_p[:2], 5)["labels"] == []
_sc = [{"idx": i + 1, "score": 5 if i < 8 else 4, "source": "arXiv", "role": "empirical"} for i in range(10)]
_sc += [{"idx": 11, "score": 5, "source": "PubMed", "role": "survey"},
        {"idx": 12, "score": 4, "source": "DOAJ"}]  # thiếu role -> empirical
_cd = [{"id": f"x{i+1}"} for i in range(12)]
kept, _ = RR.stratified_select(_sc, _cd, 8, cl)
assert len(kept) == 8 and sum(1 for x in kept if x.get("source") == "arXiv") <= 4
assert len({x.get("role", "empirical") for x in kept}) >= 2
_sc_bad = [{"idx": 99, "score": 5}]  # idx vượt danh mục
k2, _ = RR.stratified_select(_sc_bad, _cd, 8, {"labels": []})
assert k2 == []
cv = RR.extract_concepts_v2({"title": "Reranker", "subquestions": ["quantization methods for LLM"],
    "literature_focus": "pruning techniques", "experiment_spec": {}})
assert any("quantization" in c.lower() for c in cv) and any("pruning" in c.lower() for c in cv)
ok("rerank: cluster + stratified + concepts-v2 + idx lac bo qua")
```
- [ ] **Step 2: Run to verify it fails** — Expected: FAIL `ModuleNotFoundError: core.crew_rerank`.
- [ ] **Step 3: Implement `crew_rerank.py`** — `cluster_papers` bọc try/except (lỗi → labels rỗng); `coverage_prefilter` = prefilter cũ + bonus paper đầu mỗi cluster; `extract_concepts_v2` = concepts cũ + cụm 2–3 từ (bỏ stopwords, len ≥ 6, dedup lowercase); `stratified_select` = `scored_keep(cap=ceil(max/2))` rồi ép role ≤ ceil(max/2) + mỗi cluster ≥ 1 suất + bỏ idx lạ + pin-check.
- [ ] **Step 4: Run suite** — Expected: PASS, có `PASS rerank`.
- [ ] **Step 5: Regression check** — không test cũ nào rớt.

### Task 3: M2 judge gộp role (LLM, 1 prompt)

**Files:**
- Modify: `python-app/core/crew_rerank.py` (thêm `judge_with_roles`)
- Test: `python-app/tests/test_core.py` (append vào block `[10h]`)

**Interfaces:**
- Consumes: `crew.extract_json`, `crew.norm_keep`, `crew_tools.brief_papers`, `Crew.ask(role="extract", stage="tim-paper", ...)`
- Produces: `judge_with_roles(brief, question, max_papers, crew) -> list[dict]` (mỗi item `{idx, score, why, claim, role}`; role lạ/thiếu → `"empirical"`)

- [ ] **Step 1: Write failing test** — tạo Crew mới trong block (không dùng lại biến block khác): stub `Crew.ask` của instance đó trả `'{"scored": [{"idx": 1, "score": 5, "why": "sát", "claim": "x"}]}'` (thiếu role) + 1 item role `"khong-co"`:
```python
_cj = CR.Crew("Test judge role", "k", out_dir=Path(tempfile.mkdtemp()) / "run-jr")
_cj.ask = lambda role, stage, messages, want_tokens=2500, max_try=4: (
    '{"scored": [{"idx": 1, "score": 5, "why": "sat", "claim": "x"},'
    ' {"idx": 2, "score": 4, "why": "y", "claim": "z", "role": "khong-co"}]}')
_j = RR.judge_with_roles([{"idx": 1, "id": "a"}, {"idx": 2, "id": "b"}], "Reranker?", 4, _cj)
assert [x["role"] for x in _j] == ["empirical", "empirical"], _j
```
dùng `c_ev`-style Crew mock có sẵn trong suite (tạo `CR.Crew` với `chat_complete` stub như block evidence). Batch 12: brief 25 items → stub đếm đúng 3 calls.
- [ ] **Step 2: Run to verify it fails** — Expected: FAIL `AttributeError: judge_with_roles`.
- [ ] **Step 3: Implement `judge_with_roles`** — reuse rubric JSYS cũ + thêm dòng role; chia `_chunks(brief, 12)`; parse mỗi batch qua `extract_json`/`norm_keep`; normalize role về 1 trong 5 giá trị.
- [ ] **Step 4: Run suite** — Expected: PASS.
- [ ] **Step 5: Regression check** — không test cũ rớt.

### Task 4: M3 analysis (`crew_analysis.py`, 5 req)

**Files:**
- Create: `python-app/core/crew_analysis.py`
- Test: `python-app/tests/test_core.py` (append block `[10i]`)

**Interfaces:**
- Consumes: `crew_taxonomy.deep_read_paper(paper, crew)`, `Crew.ask(role="analyzer", ...)`
- Produces: `ANALYZER_SYS: str`, `extract_metadata_batch(papers, crew) -> list[dict]`, `build_timeline(papers) -> dict` (`{"years","narrative"}`), `cross_validate_claims(metadata, crew) -> dict` (`{"consensus","controversial","single_source"}`), `deep_read_tops(papers, roles_or_taxonomy, crew, top_n=3) -> list[dict]` (sắp `(-score, -citations)`, bỏ paper không abstract/extended; `roles_or_taxonomy` được phép `None`)

- [ ] **Step 1: Write failing tests T5/T5b**:
```python
print("[10i] analysis")
from core import crew_analysis as AN
_ca = CR.Crew("Test analysis", "k", out_dir=Path(tempfile.mkdtemp()) / "run-an")
_ca.ask = lambda *a, **k: "rac khong phai json"
_tl = AN.build_timeline([
    {"id": "o", "published": "2017-06-01"}, {"id": "m", "published": "2021-01-01"},
    {"id": "r", "published": "2025-01-01"}])
assert set(_tl["years"]) == {"2017", "2021", "2025"} and "recent" in _tl["narrative"].lower()
_one = [{"id": "p1", "title": "T", "abstract": "abs"}]
assert AN.extract_metadata_batch(_one, _ca) == []
assert AN.cross_validate_claims([{"key_claims": ["c1"]}], _ca) == {"consensus": [], "controversial": [], "single_source": []}
assert AN.deep_read_tops([{"id": "e", "title": "Empty", "score": 5}], None, _ca) == []
ok("analysis: timeline + fallback rong + bo paper khong noi dung")
```
(`_ca.ask` stub trả rác để 2 asserts giữa đi đúng nhánh parse-hỏng → rỗng.)
- [ ] **Step 2: Run to verify it fails** — Expected: FAIL `ModuleNotFoundError: core.crew_analysis`.
- [ ] **Step 3: Implement `crew_analysis.py`** — đúng chữ ký spec §4.3; mọi parse hỏng → giá trị rỗng (không raise).
- [ ] **Step 4: Run suite** — Expected: PASS.
- [ ] **Step 5: Regression check** — không test cũ rớt.

### Task 5: Tích hợp DAG + config + budget

**Files:**
- Modify: `python-app/core/config.py` (balanced/premium thêm `enable_smart_search=True`; eco `False`), `python-app/core/budget.py` (thêm role `analyzer`: `ROLE_MODELS` + `ROLE_LABEL` + `ROLE_EFFORT["analyzer"]="none"`), `python-app/core/crew.py` (`stage2_literature(self, focus="", metadata=None, timeline=None)`), `python-app/core/crew_graph.py` (viết lại `node_literature` thành M1→M2→M3 + `GRAPH_ARTIFACTS` thêm 2 dòng)
- Test: `python-app/tests/test_core.py` (block `[10j]`: eco regression T7)

**Interfaces:**
- Consumes: Task 1–4 (`build_queries`, `cluster_papers`, `coverage_prefilter`, `extract_concepts_v2`, `judge_with_roles`, `stratified_select`, `extract_metadata_batch`, `build_timeline`, `cross_validate_claims`, `deep_read_tops`), `tool_search_papers`, `merge_papers`, `mercury_triage`, `coverage_analysis`/`should_expand` (giữ), `stage1 full-text` (giữ logic, gọi trong node mới)
- Produces: `node_literature(crew, ctx)` mới (cùng chữ ký) + artifacts `01e_clusters.json`, `01f_timeline.json`, `01g_validation.json`, `01h_metadata.json` + `01b_pool.json` thêm key `queries_expanded`

- [ ] **Step 1: Write failing test T7** — `budget_mode="eco"`, stub đếm calls vào `crew_search.build_queries`/`crew_rerank.cluster_papers` (monkeypatch flag), run mock như block e2e cũ:
```python
assert _smart_hit["n"] == 0, "eco khong duoc goi code moi"
```
- [ ] **Step 2: Run to verify it fails** — Expected: FAIL (`enable_smart_search` chưa tồn tại / node cũ không có hook).
- [ ] **Step 3: Implement integration** — theo spec §5: node mới đọc flag mode; eco → gọi đúng `crew.stage1_papers()` + `stage2_literature(focus)` cũ; balanced/premium → pipeline M1→M2→M3; giữ tên artifact cũ + ghi 4 file mới; `stage2_literature` thêm `[METADATA]`/`[TIMELINE]` khi có.
- [ ] **Step 4: Run suite** — Expected: PASS.
- [ ] **Step 5: Regression check** — các asserts DAG cũ (`layers`, 11 nodes, forecast/survey) vẫn pass.

### Task 6: E2E mock + nghiệm thu (T6)

**Files:**
- Test: `python-app/tests/test_core.py` (block `[10k]`)
- Verify: toàn suite + đếm requests

- [ ] **Step 1: Write failing test T6** — stub `tool_search_papers` trả 12 papers (như `FAKE_CANDIDATES`), reuse `fake_complete` + bổ sung nhánh cho prompt metadata/validation/judge-role (trả JSON tối thiểu hợp lệ); run `CR.Crew(..., budget_mode="balanced")`:
```python
assert s6["status"] == "ok" and s6["calls"] <= 60
for _a in ("01e_clusters.json", "01f_timeline.json", "01g_validation.json", "01h_metadata.json"):
    assert (d6 / _a).exists(), _a
```
- [ ] **Step 2: Run to verify it fails** — Expected: FAIL (artifacts mới chưa được ghi).
- [ ] **Step 3: Fix integration gaps** — chỉ sửa code (không sửa test) cho tới khi T6 pass: nhánh stub nào thiếu thì node phải fallback êm (đúng spec §7), không phải làm stub dễ hơn.
- [ ] **Step 4: Run FULL suite** — Run: `cd python-app; python tests/test_core.py` → Expected: `=== N tests PASS ===`, N = baseline + 6, không FAIL.
- [ ] **Step 5: Acceptance check** — đối chiếu spec §9: (1) suite pass, (2) calls ≤ 60 + đủ artifacts, (3) không đổi chữ ký cũ (`git diff --stat` chỉ hiện 3 file mới + 4 file sửa + 1 test), (4) eco behavior giữ nguyên (T7 pass).
