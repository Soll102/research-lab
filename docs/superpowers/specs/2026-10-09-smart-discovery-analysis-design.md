# Spec: Smart Document Discovery & Analysis (Approach A)

Ngày: 2026-10-09 · Phạm vi: `python-app/core/` — nâng cấp pipeline tìm + phân tích
tài liệu của crew AI · Trạng thái: awaiting user review

## 1. Hiểu chung (đã thống nhất với người dùng)

- **Mục tiêu:** crew AI viết được báo cáo khoa học chi tiết, tin cậy được, ở mức
  học thuật nâng cao (IEEE/ACM conference, journal article, survey) trên phạm vi
  rộng: công nghệ-AI, y tế, khoa học, kinh tế.
- **Người dùng chỉ muốn AI nghiên cứu, không chạy code** — task kinds không code
  (`survey`/`forecast`/`paper`-chỉ-đọc) là đường chính; nhánh experiment giữ nguyên
  nhưng không phải trọng tâm của spec này.
- **Chỉ dùng model free OpenRouter.** Quota 1000 requests/ngày.
- **Ngân sách: 50–100 requests/báo cáo** (để chạy 10–20 báo cáo/ngày). Thiết kế này
  chốt mục tiêu **35–50 requests/báo cáo** (worst-case có retry), còn buffer ~50 req.
- **Ưu tiên:** cải thiện tìm tài liệu + phân tích tài liệu trước, synthesis sau.
- **Những gì đã có và giữ nguyên:** 8 nguồn paper, `merge_papers` khử trùng,
  `prefilter_candidates` + `scored_keep` + `mercury_triage`, gap detection cơ bản,
  taxonomy/deep-reader (premium), evidence/citation-verifier, `harden_report`,
  DAG 11 node, `CREW_BUDGET_MODES` eco/balanced/premium.

## 2. Vấn đề hiện tại (đã đo từ code + IMPLEMENTATION.md)

1. `search_queries()` chỉ sinh 2 queries cố định (`kw`, `kw + survey review`) —
   bỏ sót foundation papers và hướng niche.
2. `keyword_query()` + prefilter là keyword-matching thuần — paper đúng nhưng dùng
   từ khác (LLM vs foundation model) bị loại.
3. Judge chấm 1 lần 0–5, không diversity constraint — top papers có thể cùng 1
   hướng, thiếu survey/empirical/critique.
4. `extract_concepts()` trong `crew_gap.py` chỉ rút thuật ngữ VIẾT HOA — bỏ sót
   khái niệm thường (`quantization`, `pruning`).
5. Full-text ar5iv đã fetch (`01d_fulltext_*.txt`) nhưng `stage2_literature` không
   dùng có cấu trúc; taxonomy + deep-reader bị khóa ở premium.
6. Không có timeline (idea evolution), không cross-validate claims mặc định.

## 3. Kiến trúc mới

```
node_literature (crew_graph.py, sửa)
├── M1 crew_search.py (MỚI, 0 LLM req)
│   ├── KeywordStrategy   — reuse keyword_query()
│   ├── SemanticExpandStrategy — từ điển đồng nghĩa built-in (~60 entries)
│   ├── DomainStrategy    — detect CS/medical/econ + hậu tố domain
│   └── TemporalStrategy  — recent advances + foundational review
│   └── 5–6 queries × 8 sources → pool ~80–120 sau merge
├── M2 crew_rerank.py (MỚI, 0 req pure + 6–7 req LLM)
│   ├── cluster_papers()      — TF-IDF + KMeans k=5 (pure code)
│   ├── coverage_prefilter()  — prefilter cũ + cluster_bonus +1.5
│   ├── gap detect mở rộng    — noun-phrases, không chỉ từ viết hoa
│   ├── targeted expansion    — HTTP only, 0 req
│   ├── mercury triage        — reuse, ~4 req / 100 papers
│   └── judge_with_roles()    — chấm 0–5 + role cùng 1 prompt, 2 req
│   └── stratified_select()   — role/cluster/source constraints (pure code)
└── M3 crew_analysis.py (MỚI, 5–6 req)
    ├── extract_metadata_batch() — 1 req / 8 papers
    ├── build_timeline()         — pure code, group theo năm
    ├── cross_validate_claims()  — 1 req
    └── deep read top-3 core     — reuse crew_taxonomy.deep_read_paper, 3 req
```

### 3.1 Toán ngân sách (worst-case, đã tính retry 429)

| Chặng | Req | Loại |
|---|---|---|
| M1 search (HTTP 8 nguồn × 5–6 queries) | 0 | HTTP thường |
| M2 cluster + prefilter + gap | 0 | pure code |
| M2 expansion đợt 2 (HTTP) | 0 | HTTP thường |
| M2 mercury triage (100 papers / 25) | ~4 | decisions API |
| M2 judge cuối (24–40 papers / 12) | 2–4 | chat |
| M2 expansion judge bổ sung | 0–1 | chat, chỉ khi mỏng |
| M3 metadata batch | 1 | chat |
| M3 cross-validation | 1 | chat |
| M3 deep read top-3 | 3 | chat |
| DAG còn lại (manager/data/evidence/synth/critic×2/idea/writer/reviewer) | ~10 | chat |
| Revise 2 vòng (writer+reviewer) | 0–4 | chat |
| Retry 429/parse (dự phòng) | 0–8 | |
| **Tổng** | **~30–50** | còn buffer tới trần 100 |

## 4. Module chi tiết

### 4.1 M1 — `core/crew_search.py` (mới, pure code, 0 req)

```python
class SearchStrategy:  # base
    def generate_queries(self, question: str, roadmap: dict) -> list[str]: ...

class KeywordStrategy(SearchStrategy):
    # reuse crew.keyword_query(question) + f"{kw} survey review" (giữ y hệt cũ)

class SemanticExpandStrategy(SearchStrategy):
    # SYNONYMS: dict[str, list[str]] ~60 entries, VD:
    # "llm" -> ["large language model", "transformer", "foundation model"]
    # "reranker" -> ["rerank", "re-ranking", "cross-encoder"]
    # "cancer" -> ["tumor", "neoplasm", "oncology"]
    # "inflation" -> ["CPI", "price level"]
    # Sinh tối đa 2 queries bổ sung, mỗi query = 2-3 synonyms nối nhau.

class DomainStrategy(SearchStrategy):
    # detect: r"patient|clinical|disease|drug" -> medical;
    #         r"\bGDP\b|inflation|fiscal|monetary" -> econ;
    #         mặc định -> CS/AI (không gắn hậu tố để khỏi nhiễu).
    # medical: kw + "clinical trial"; econ: kw + "empirical evidence".
    # Trả [] khi không detect được domain (tránh query rác).

class TemporalStrategy(SearchStrategy):
    # [f"{kw} recent advances 2024 2025", f"{kw} foundational systematic review"]

def build_queries(question: str, roadmap: dict, max_queries: int = 6) -> list[str]:
    """Gộp 4 strategies, khử trùng, giữ thứ tự ưu tiên keyword trước."""
```

Ràng buộc:

- Mọi query đi qua `T._ascii_keywords()` cho nguồn kén dấu (S2/Crossref/PubMed/
  EuropePMC/DOAJ) — reuse logic có sẵn, không viết lại.
- `tool_search_papers` giữ nguyên chữ ký `(keywords, per_source, year_from)`.
  Mỗi query gọi 8 nguồn với try/except riêng (đã có).
- `max_queries=6` để số HTTP calls bounded: 6 × 8 = 48 calls tối đa, song song
  được vì requests đồng bộ trong thread hiện tại là đủ (không thêm dependency).

### 4.2 M2 — `core/crew_rerank.py` (mới)

```python
def cluster_papers(papers: list[dict], n_clusters: int = 5) -> dict:
    """TF-IDF(title + abstract, max_features=100) + KMeans.
    Trả {"labels": [int...], "names": [top-3 keywords/cluster],
          "members": {cid: [paper_idx]}}.
    Lỗi (sklearn thiếu / <3 papers) -> {"labels": [], ...} + caller bỏ bonus."""

def coverage_prefilter(papers, keywords, top_n, pin_ids=()) -> list[dict]:
    """Gọi crew.prefilter_candidates rồi cộng cluster_bonus +1.5 cho paper đầu
    tiên của mỗi cluster chưa đại diện. Giữ nguyên key pre_score + thêm
    cluster_id."""

def extract_concepts_v2(roadmap: dict) -> list[str]:
    """= extract_concepts cũ (viết hoa) + noun-phrases thường:
    tách subquestions/literature_focus thành cụm 2-3 từ, bỏ _STOPWORDS,
    giữ cụm xuất hiện >= 1 lần và dài >= 6 ký tự. Dedup case-insensitive."""

def judge_with_roles(brief: list[dict], question: str, max_papers: int,
                     crew) -> list[dict]:
    """1 prompt duy nhất, batch 12:
    system: chấm 0-5 (giữ nguyên rubric JSYS cũ) + gắn role
      foundation|survey|empirical|theoretical|critique.
    Trả JSON {"scored": [{idx, score, why, claim, role}]}.
    Parse qua extract_json + norm_keep (reuse). Role lạ -> "empirical"."""

def stratified_select(scored: list[dict], cand: list[dict], max_papers: int,
                      clusters: dict) -> tuple[list, list]:
    """Gọi scored_keep(..., max_per_source=ceil(max/2)) rồi ép diversity:
    - mỗi role tối đa ceil(max_papers/2) suất (dồn suất thừa cho role thiếu);
    - mỗi cluster có >= 1 suất khi đủ papers;
    - seed (pin) không bao giờ rớt (đã có trong prefilter, double-check ở đây).
    Trả (kept, dropped) cùng schema scored_keep."""
```

Lưu ý tương thích: `scored_keep` và `_apply_source_cap` giữ nguyên chữ ký; thêm
trường `role`/`cluster_id` vào dict paper ( additive, test cũ không vỡ).

### 4.3 M3 — `core/crew_analysis.py` (mới, 5–6 req)

```python
ANALYZER_SYS = (
  "Bạn trích xuất metadata có cấu trúc cho từng paper. CHỈ trả JSON:\n"
  '{"papers": [{"idx": n, "type": "survey|empirical|theoretical", '
  '"contribution": "1 câu", "methods": ["dataset/metric"], '
  '"key_claims": ["<=3"], "limitations": ["..."]}]}\n'
  "Không chắc thì để rỗng, KHÔNG bịa số. " + JSON_RULES)

def extract_metadata_batch(papers: list[dict], crew) -> list[dict]:
    """1 request cho tối đa 8 papers (brief 400 chars như judge).
    Parse hỏng -> [] (caller fallback viết từ abstract)."""

def build_timeline(papers: list[dict]) -> dict:
    """Pure code: group theo năm published -> {"years": {yyyy: [ids]},
    "narrative": "early(<=2019) -> maturity(2020-2023) -> recent(2024+)"}.
    Lưu 01f_timeline.json."""

def cross_validate_claims(metadata: list[dict], crew) -> dict:
    """1 request: {"consensus": [...], "controversial": [...],
    "single_source": [...]}. Parse hỏng -> {"consensus": [], ...}."""

def deep_read_tops(papers, taxonomy_or_roles, crew, top_n=3) -> list[dict]:
    """Reuse crew_taxonomy.deep_read_paper cho top-3 theo khóa sắp
    (-score, -citations). Không viết extractor mới."""
```

`stage2_literature(focus="", metadata=None, timeline=None)` — thêm 2 tham số
optional (default None = hành vi cũ). Khi có metadata: prompt thêm đoạn
`[METADATA]` + `[TIMELINE]` (cắt 6000 chars tổng như digest hiện tại).

Role mới `analyzer`: thêm vào `ROLE_MODELS`/`ROLE_LABEL`/`ROLE_EFFORT`
(`effort none`, slot 1 = dots-3-note, slot 2 = ling-3.1-flash) để qua test
"mọi role ≥2 model".

## 5. Tích hợp DAG

- `crew_graph.node_literature` viết lại thành pipeline M1→M2→M3 (giữ tên hàm,
  chữ ký `(crew, ctx) -> dict` để runner không đổi).
- Thứ tự trong node: `build_queries` → loop `tool_search_papers` (khử trùng qua
  `merge_papers`, cộng seed_papers đứng đầu như cũ) → ghi `01b_pool.json`
  (giữ schema cũ + thêm `queries_expanded`, `per_source`) → `coverage_prefilter`
  → gap v2 → expansion đợt 2 khi `should_expand` (reuse, tối đa 2 queries) →
  `mercury_triage` khi pool > 20 → `judge_with_roles` theo batch →
  `stratified_select` → full-text top papers (reuse) → M3 (metadata, timeline,
  validation, deep read) → ghi artifacts → `stage2_literature(focus, metadata,
  timeline)`.
- `config.CREW_BUDGET_MODES`: balanced thêm `enable_smart_search=True`,
  `paper_per_source=6` (giữ); eco `enable_smart_search=False` (flow cũ 100%);
  premium `enable_smart_search=True` + taxonomy/ensemble/verifier như cũ.
- `budget.py`: thêm role `analyzer` (dots-3-note, ling-3.1-flash), label
  "Trích xuất metadata", effort none.
- `ui_main.py`: không đổi UI (không thêm checkbox). Smart search chạy ngầm theo
  mode đã chọn ở `cbo_budget`.
- Backward-compat: mọi hàm cũ giữ chữ ký; `search_queries()` giữ nguyên (M1 gọi
  thêm, không thay); test cũ chỉ cần bổ sung, không sửa logic cũ (trừ khi test
  đếm requests e2e — cập nhật ngưỡng).

## 6. Artifacts (thư mục run)

Giữ: `01_papers.json`, `01b_pool.json` (+key `queries_expanded`),
`01c_filter_raw.md`, `01d_gap_analysis.md`, `02_literature.md`.
Mới: `01e_clusters.json` (clusters + names), `01f_timeline.json` (years +
narrative), `01g_validation.json` (consensus/controversial/single_source),
`01h_metadata.json` (metadata batch). `GRAPH_ARTIFACTS` thêm 2 dòng đọc được:
("Cụm chủ đề", "01e_clusters.json"), ("Đối chiếu khẳng định",
"01g_validation.json").

## 7. Xử lý lỗi (mọi tầng có fallback, không sập run)

| Tầng hỏng | Fallback |
|---|---|
| sklearn thiếu / papers < 3 | bỏ cluster_bonus, xếp theo pre_score cũ |
| build_queries rỗng | dùng `search_queries()` cũ |
| triage hỏng / pool ≤ 20 | judge thẳng prefilter (đã có) |
| judge batch hỏng | batch đó dùng prefilter top (ghi warn) |
| metadata / validation parse hỏng | `[]` / rỗng, literature viết từ abstract như cũ |
| deep read hỏng từng paper | bỏ paper đó, giữ 2 paper còn lại |
| nguồn HTTP lỗi | try/except riêng từng nguồn (đã có) |

## 8. Test cases (bổ sung vào `tests/test_core.py`, style assert-thuần)

- **T1 — build_queries:** câu CS sinh 5–6 queries, chứa bản expand
  ("foundation model" khi hỏi LLM); câu medical chứa "clinical trial";
  query rỗng → fallback `search_queries()` cũ.
- **T2 — cluster_papers:** 10 papers giả (2 chủ đề rõ) → 2–5 clusters, names
  không rỗng; <3 papers → labels rỗng, không crash.
- **T3 — stratified_select:** 12 scored giả (lệch: 8 cùng role arXiv) → kept 8
  có ≥2 roles, ≥3 clusters, arXiv ≤ 4, seed luôn trong kept.
- **T4 — extract_concepts_v2:** roadmap có "quantization methods" thường →
  concepts chứa nó (bản cũ rớt); coverage trên papers giả tính đúng gaps.
- **T5 — metadata fallback:** stub trả rác → `extract_metadata_batch` = [];
  `stage2_literature(focus, None, None)` vẫn ra markdown như cũ.
- **T6 — e2e mock DAG:** stub `tool_search_papers` trả 12 papers + reuse
  `fake_complete`; assert `summary["status"] == "ok"`,
  `summary["calls"] <= 60`, đủ artifacts mới (`01e/01f/01g/01h`).
- **T7 — eco không hồi quy:** `budget_mode="eco"` → không gọi M1–M3 mới
  (stub đếm), requests bằng đúng baseline cũ.

## 9. Tiêu chí nghiệm thu

1. `python tests/test_core.py` pass toàn bộ (cũ + T1–T7).
2. 1 run survey mock ≤ 60 requests, đủ 4 artifacts mới.
3. Không sửa chữ ký hàm cũ nào; eco mode behavior giữ 100%.
4. Spec này được user duyệt trước khi viết implementation plan.