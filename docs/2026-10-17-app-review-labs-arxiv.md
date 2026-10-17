# App Review — NewsReports / Labs → arXiv-grade Pipeline

> Reviewed: 2026-10-17 · Code: `python-app/` (12,068 LOC in `core/`, 157 tests PASS)
> Method: read all core modules, ran the offline test suite, inspected real run artifacts
> from `%LOCALAPPDATA%\NewsReports\crew\`, cross-checked both plans in `docs/superpowers/plans/`.

---

## 1. Everything the app has right now (inventory)

### 1.1 Seven pages (`core/ui_main.py`, 2,844 LOC)

| # | Page | What it does |
|---|---|---|
| 1 | **Tin tức** (News) | HackerNews (top/new/best/ask) + Dev.to; colored source badges; debounced search; multi-select; bookmark ☆ |
| 2 | **Trending** | Live scrape of `github.com/trending` (day/week/month + language filter); "+N stars" per period; GitHub Search API fallback on network error; repo search box |
| 3 | **Papers** | 4 free sources: arXiv (newest), HuggingFace Daily Papers, Semantic Scholar, OpenAlex (most cited); topic picker + year filter; open PDF from card; select papers for AI |
| 4 | **AI chat** | Multi-conversation (create/rename/delete/export .md/search); block-streamed rendering (no per-char typing); Stop button; model + length combos; → Labs button carries context |
| 5 | **Đã lưu** (Saved) | All bookmarked news + papers |
| 6 | **Cài đặt** | OpenRouter key; model pool rescan; model prober (`probe_model` + `probe_decisions` for decision endpoints) |
| 7 | **Labs (Crew)** | The research engine — see below |

### 1.2 Labs engine (the part you want to become arXiv-grade)

**Pipeline** — 11-node DAG (`core/crew_graph.py`), parallel where independent:

```
Manager (roadmap JSON)
 ├─ Literature (8 paper sources, 2-round rerank) ─┐
 ├─ Data (HN news + GitHub trending) ────────────┤ parallel
 └─ Experiment (writes + runs code) ──────────────┘
        │
   Evidence (claim ↔ quote, code-verified)
        │
   Verify (citation verifier, premium only)
        │
   Synthesizer (patterns, gaps, ranked open questions)
        ├─ Critic + Idea (parallel)
        │
   Writer (report) → Reviewer (Accept/Revise, ≤2 rounds)
```

**Supporting machinery:**
- **4 task kinds**: `research` (full DAG + code), `paper` (paper skeleton), `forecast` (no code, 5–10y scenarios), `survey` (no code, no data node)
- **3 budget modes**: eco / balanced / premium (`config.CREW_BUDGET_MODES`)
- **8 literature sources**: arXiv, Semantic Scholar, OpenAlex, HF Papers, Crossref, PubMed, Europe PMC, DOAJ
- **2-round rerank**: code prefilter (0 requests) → LLM judge (batched, 12 items/request, 0–5 scores, per-source cap)
- **Smart discovery (M1–M3)**: multi-strategy query expansion, TF-IDF+KMeans clustering, timeline/cross-validation analysis
- **Anti-fabrication layers**: `harden_report` (replaces Results/References with real data or strips them), `coverage_gaps` (citations `[n]` beyond catalogue = fabrication → red banner), CJK glitch scrub + model cooldown, evidence agent
- **Quality gates**: reviewer score < 70/100 → "CHƯA ĐẠT CHUẨN XUẤT BẢN" banner; thin literature (<1/3 kept) → warning banner; no real metrics → "no experimental data" banner
- **Sandbox** (off by default): 3 tiers — WSL (network-cut, dropped privileges) / Docker / subprocess; AST scan blocks network/process/absolute-path imports; WSL needs one-time setup button
- **Budget** (`core/budget.py`): 18 req/min, 1000 req/day UTC (crew capped at 940), 10-model `:free` pool with live health tracking, TokenMemory (learns token costs per role)
- **Outputs per run**: 20–37 artifacts (roadmap, papers, literature, proposal, code, results, evidence, synthesis, review, report, REPRODUCE.md) in `%LOCALAPPDATA%\NewsReports\crew\run-*/`; export to .md and PDF

### 1.3 Code modules (`core/`, 25 files)

| File | LOC | Role | Status |
|---|---|---|---|
| `ui_main.py` | 2,844 | All 7 pages | active |
| `crew.py` | 1,848 | Engine: `ask()`, budget/fallback, stage workers (stage1–8), `harden_report`, `coverage_gaps` | active |
| `crew_graph.py` | 1,245 | DAG nodes + revise loop + quality gates | active |
| `services.py` | 1,305 | All APIs: HN, dev.to, GitHub, 8 paper sources, OpenRouter chat/stream/decisions/probe | active |
| `budget.py` | 644 | Quota, free-model pool, TokenMemory | active |
| `sandbox.py` | 445 | 3-tier code sandbox + AST scanner | active |
| `md.py` | 434 | Custom markdown→HTML (no external lib) | active |
| `crew_qc.py` | 366 | 8 deterministic QC scanners | **ORPHANED — tests only, not wired to UI** |
| `crew_rerank.py` | 404 | Cluster + stratified select + judge | active (premium/balanced) |
| `crew_tools.py` | 287 | Data Agent tools (papers/news/trending, 0 quota) | active |
| `crew_verifier.py` | 280 | Citation verification (premium) | active |
| `crew_gap.py` | 245 | Semantic gap detection | active |
| `crew_search.py` | 195 | Query expansion strategies | active |
| `chat.py` | 187 | Block streaming | active |
| `crew_taxonomy.py` | 183 | Deep-read + taxonomy (premium) | active |
| `crew_analysis.py` | 169 | Metadata/timeline/validation | active |
| `crew_ensemble.py` | 150 | Self-consistency voting (premium) | active |
| `crew_reasoning.py` | 140 | Structured reasoning (premium) | active |
| `crew_inventory.py` | 114 | Resource inventory (premium) | active |
| `storage.py` / `workers.py` / `config.py` | 293/105/185 | store.json, QThread workers, paths+modes | active |

**Tests**: 157 PASS, fully offline (stubbed network, Qt offscreen). Note: deps (PySide6/requests/markdown) are installed for the **system** python (`C:\Users\bao71\python.exe`), not the managed one — run tests with that interpreter.

---

## 2. Plan review (docs/superpowers/plans/)

| Plan | Goal | Status |
|---|---|---|
| `2026-10-09-smart-discovery-analysis` | Multi-strategy search + rerank + analysis (M1–M3) | **DONE** — modules exist, integrated into `node_literature`, tests [10g]–[10k] pass |
| `2026-10-15-qc-polish-report` | QC scans + controlled polish + Crossref verify + BibTeX/RIS export | **~25% DONE** — Task 1–2 (`crew_qc.py`) shipped and tested; **Tasks 3–7 never started** |

**The gap**: the QC plan's file structure says `crew_polish.py` (new), `services.crossref_lookup`, `budget` roles `polish`/`polish_reviewer`, `workers.PolishWorker`, and a "Chấm & Sửa (QC)" button in the Crew page. None of these exist. Result: `crew_qc.py` (366 LOC, 8 scanners) is **dead code in the shipped app** — only the test suite imports it.

---

## 3. Ground truth — what real runs actually produce today

Inspected `%LOCALAPPDATA%\NewsReports\crew\run-20261008-100252/` (last complete run, 37 artifacts):

- Report: 14.3 KB, well-structured Vietnamese literature review with 4 cited paper groups
- **4 red banners stacked at the top**: reviewer scored **33/100** (below the 70 publish threshold), CJK font glitch survived revise, experiment produced **no real metrics** (WSL backend not ready — `05_results.json` shows `"is_real": false`), literature thin (4/22 kept)
- Verdict: the pipeline is *honest* — its own gates correctly refuse to call this publishable — but it is a structured draft, not a paper

**Alarming signal**: the 7 most recent run directories (Oct 15 evening ×6, Oct 17 09:18 ×1) contain **0 files** — runs are dying before the first artifact (`00_question.md`) is written. Needs diagnosis (likely model-scan/quota failure at startup since the `glm-5.2` death and key-limit issues).

---

## 4. arXiv gap analysis — what "publishable like arXiv" requires vs what Labs has

| arXiv requirement | Labs today | Verdict |
|---|---|---|
| Well-posed **real problem** + contribution | Manager roadmap only; no explicit problem-statement/contribution framing | **Missing** |
| **Novelty** vs prior work | No duplicate/novelty check against arXiv corpus | **Missing** |
| Related work with **verified** citations | Code checks citation *coverage*; metadata verification (Crossref) planned, never wired | **Half** (finish plan Task 3) |
| **Reproducible** experiments with **real numbers** | Sandbox exists but is off by default, needs manual WSL setup; last real run failed to produce metrics | **Weak** — biggest quality blocker |
| **English** output | Language auto-detected from question (Vietnamese question → Vietnamese paper; arXiv rejects non-English) | **Missing** in paper mode |
| **LaTeX / BibTeX** submission format | .md + PDF only; BibTeX/RIS export planned, never wired | **Missing** (finish plan Tasks 3–7) |
| Peer review | Self-review by free models (works — scored 33/100 correctly) + deterministic gates | **Have it** |
| Figures | `figure.png` pipeline when experiment runs | **Have it** |
| Reproducibility bundle | `REPRODUCE.md` per run | **Have it** |

---

## 5. What can be improved (prioritized)

**P0 — finish what's already planned (cheap, high value):**
1. **Wire the QC plan**: create `crew_polish.py` (Tasks 3–6), add `PolishWorker` + "Chấm & Sửa" button + BibTeX/RIS export buttons (Task 7). This un-deads 366 LOC and gives the app its quality gate UI.
2. **Diagnose the empty runs** — 7 recent runs wrote 0 files; users currently get nothing.
3. **Remove dead model** `z-ai/glm-5.2:free` from `config.COMMON_MODELS` — `budget.py` itself documents it died 2026-10-07, but the settings combo still offers it.

**P1 — arXiv features (the actual goal):**
4. **Problem & Contribution node** in the DAG — force an explicit problem statement, why-it-matters, and 2–3 concrete contributions before the Writer runs.
5. **Novelty scan** — dedup kept papers' titles/abstracts against arXiv search results; if the "problem" is already solved, the Critic must flag it.
6. **Paper mode = English + LaTeX**: in `paper` task kind, force English output and add a LaTeX export (structure already exists in `REPORT_SECTIONS`); BibTeX comes free from Task 3.
7. **Make experiments real by default**: auto-prompt sandbox setup on first `research` run; keep the "no metrics → no Results section" harden (already works); surface backend status prominently.
8. **External review grounding**: current reviewer is the same model family that wrote the report; at minimum route reviewer through a *different* model than writer (partially handled by role pools).

**P2 — housekeeping:**
9. **Sync stale docs**: README says 3 task kinds; code has 4 (`survey` was added in IMPLEMENTATION §11). README's "Cấu hình AI" still names a default model that config no longer uses.
10. **Environment note**: deps only exist for system python; add a one-line note in README or ship a venv recipe.

---

## 6. What can be deleted

| Item | Size | Safe? | Note |
|---|---|---|---|
| `core/crew_qc.py` | 366 LOC | **Don't delete — wire it in** | Orphaned today, but it's the planned QC core; deleting wastes tested work |
| `.archify/` | small | **Yes** | Untracked junk directory (leftover from some tool) |
| `python-app/dist/NewsReports.exe` | 73 MB | **No — user wants to keep** | Gitignored + regenerable, but it's the user's build; keep |
| `python-app/build/` | — | Optional | Gitignored PyInstaller scratch |
| `python-app/storage/crew-report-*.md` | 3 files | Optional | Old Sep-26 test exports; new exports go here by design, just clear the old ones |
| 7 empty run dirs in `%LOCALAPPDATA%\NewsReports\crew\` | 0 bytes | **Yes** | Dead artifacts of the failing recent runs |
| `glm-5.2:free` entry in `config.COMMON_MODELS` | 1 line | **DONE 2026-10-17** | Removed — was documented-dead since 2026-10-07 |

Nothing else is safely deletable: every `crew_*` module is wired into the DAG (verified by import graph — `crew_graph.py` imports all of them), all 7 pages serve distinct user flows, and the sandbox is required for the experiment node. The codebase is remarkably free of dead weight — the only real orphans are the unwired QC layer and the empty-run side effects.

---

## 9. Update 2026-10-17 (same day, after first review)

Findings discovered while implementing (see `2026-10-17-roadmap-arxiv-paper.md` for the plan):

1. **Sandbox was 100% dead in the shipped app** — `ui_main._on_crew_start` hardcoded `allow_run=False`, and `crew.stage5_run` was gutted to *always* skip execution ("Chế độ nghiên cứu khoa học"). The `allow_run` flag was stored but never consulted. The "Chuẩn bị sandbox" / status UI (`_on_sandbox_setup`, `_render_sandbox_status`) were empty `pass` stubs.
2. **`paper` task kind runs the experiment node** — `nodes_for_kind` only skips code for `forecast`/`survey`, so "Bài báo khoa học" still wrote experiment code it never ran (wasted ~3 requests/run).
3. **Fixed today**: removed `glm-5.2:free` from `config.COMMON_MODELS`; added explicit "Thí nghiệm" checkbox on the Labs page (default OFF = literature-only paper, no sandbox needed; ON = real sandbox execution); restored `stage5_run` real execution path (AST-scan via `sandbox.run`, metrics parsing from the `KEY: value` + `RESULT_JSON:` protocol, `figure.png` copy-back); `nodes_for_kind(kind, allow_code=...)` drops the experiment node when off; Labs page redesigned (setup card + 3 output tabs: Tiến trình / Báo cáo / Kết quả, with in-app report preview); sandbox backend status shown live on the Labs page. All 157 tests still pass (3 legacy assertions updated to the new two-flag contract, 4 new regression tests added).

---

## 7. Suggested roadmap to arXiv-grade Labs

| Phase | Work | Effort |
|---|---|---|
| **A. Finish the QC plan** | `crew_polish.py` + Crossref verify + BibTeX/RIS + QC button (Tasks 3–7 of the existing plan) | ~1–2 days, plan already written |
| **B. Problem framing** | Problem/Contribution node + novelty scan vs arXiv + English-only paper mode | ~2–3 days |
| **C. Real experiments** | Sandbox auto-setup friction removal + hard "no metrics → no Results" gate (exists — tighten) | ~1–2 days |
| **D. Submission format** | LaTeX export from `REPORT_SECTIONS` + figure embedding + BibTeX from Phase A | ~1–2 days |

> **Phase C started today** — see `2026-10-17-roadmap-arxiv-paper.md` (the sandbox question
> "do we need sandbox to write paper" is answered there: **no** for analysis papers,
> and the choice is now an explicit Labs checkbox).

After Phase A–D, a `paper`-kind run would produce: a real problem statement, verified citations (Crossref-checked), BibTeX + LaTeX, an English manuscript, and — if the sandbox is set up — real experiment numbers with figures. That is the arXiv-submission-shaped gap, closed.

---

## 8. Summary scorecard

| Dimension | Score | Comment |
|---|---|---|
| Feature completeness (7 pages) | ★★★★☆ | Rich, polished, real data sources |
| Labs pipeline architecture | ★★★★☆ | DAG, parallel nodes, 3 budget modes, strong anti-fabrication |
| Output quality vs arXiv | ★★☆☆☆ | Honest drafts; 33/100 self-review; missing problem framing, novelty, English, LaTeX |
| Code health | ★★★★☆ | 157 tests pass, little dead code — except the orphaned QC layer |
| Plan execution | ★★★☆☆ | Smart-discovery done; QC-polish 25% done and forgotten |
| Operational reliability | ★★☆☆☆ | Recent runs produce 0 files — must fix first |
