# AutoResearchClaw vs NewsReports Labs — can we build a workflow like it?

> Reviewed: 2026-10-17 · Source: github.com/aiming-lab/AutoResearchClaw (README + source tree, v0.5.0)
> Question: can the Labs pipeline adopt an AutoResearchClaw-style workflow?

## 1. What AutoResearchClaw actually is

A 23-stage / 8-phase autonomous research pipeline: **one topic in → conference-ready paper out**.

| Phase | Stages | What happens |
|---|---|---|
| A. Scoping | 1 TOPIC_INIT, 2 PROBLEM_DECOMPOSE | Topic → structured problem tree |
| B. Literature | 3 SEARCH_STRATEGY, 4 LITERATURE_COLLECT, **5 LITERATURE_SCREEN [gate]**, 6 KNOWLEDGE_EXTRACT | Real APIs (OpenAlex → Semantic Scholar → arXiv), dedupe, knowledge cards |
| C. Synthesis | 7 SYNTHESIS, 8 HYPOTHESIS_GEN (multi-agent debate) | Clusters, gaps, testable hypotheses |
| D. Design | **9 EXPERIMENT_DESIGN [gate]**, 10 CODE_GENERATION, 11 RESOURCE_PLANNING | Hardware-aware (CUDA/MPS/CPU) runnable code |
| E. Execution | 12 EXPERIMENT_RUN, 13 ITERATIVE_REFINE (**self-healing**) | AST-validated sandbox, NaN/Inf fast-fail, LLM repair loop |
| F. Analysis | 14 RESULT_ANALYSIS (multi-agent), 15 RESEARCH_DECISION (**PROCEED / REFINE / PIVOT**) | Stats + autonomous decision with rationale |
| G. Writing | 16 OUTLINE, 17 DRAFT (5–6.5k words), 18 PEER_REVIEW (evidence check), 19 REVISION | Section-by-section, length guard, anti-slop |
| H. Finalization | **20 QUALITY_GATE [gate]**, 21 ARCHIVE, 22 EXPORT (LaTeX), 23 CITATION_VERIFY | NeurIPS/ICLR/ICML templates, 4-layer citation check |

Cross-cutting systems that make it work:
- **HITL**: 3 gates (5, 9, 20) with rollback + 6 intervention modes + per-stage policies
- **Anti-fabrication**: VerifiedRegistry (ground-truth metrics), 4-layer citation verification (arXiv → Crossref/DataCite → S2 title match → LLM relevance), auto-sanitize
- **Self-healing**: failed experiment → diagnose → patch code → rerun (up to 10 rounds)
- **Cost guardrails**: budget thresholds 50/80/100%, auto-pause
- **Reproducibility**: SHA256 per artifact, immutable manifests, versioned snapshots
- **Cross-run learning** (MetaClaw): failures → lessons → skills injected into all stages (+18.3% robustness)
- **Scale**: ~300 Python files, 2,699 tests, 55-topic ARC-Bench, domain agents (HEP/biology/chemistry)

## 2. Side-by-side: what we already have

| Capability | AutoResearchClaw | NewsReports Labs today | Verdict |
|---|---|---|---|
| Orchestration | 23 sequential stages + REFINE/PIVOT loops | 11-node DAG (parallel layers) + revise ≤2 | **Ours is structurally better** (parallelism); theirs has more stage granularity + decision loop |
| Literature | 3 sources + knowledge cards | **8 sources** + 2-round rerank + deep reads | **We are ahead** |
| Anti-fabrication | VerifiedRegistry + 4-layer citation check | harden_report + coverage_gaps + CJK guard + Crossref lookup (2 layers) | **They are ahead** on citations |
| Experiments | Sandbox + NaN/Inf fast-fail + self-heal ≤10 rounds + hardware-aware | 3-tier sandbox + AST scan, **single run** | **They are ahead** (repair loop) |
| Analysis | Multi-agent + statistical analysis | 1 LLM analysis pass | **They are ahead** (stats/charts) |
| Decision loop | PROCEED / REFINE / PIVOT | fixed 2 revise rounds | **Missing** |
| Writing | Conference templates + 5–6.5k words + anti-slop | 9-section template, plain LaTeX | **Partial** |
| Peer review | Multi-agent + evidence consistency | 1 reviewer (0–100) | **Partial** |
| HITL gates | 3 gates + 6 modes + rollback | none | **Missing — biggest gap** |
| Cost control | Budget thresholds + auto-pause | 18 req/min + 1000/day + per-run cap | **Comparable** |
| Reproducibility | SHA256 + manifests + snapshots | REPRODUCE.md + artifact folder | **Partial** |
| Cross-run learning | lessons → skills → prompts | none | **Missing** |
| Benchmarks | ARC-Bench 55 topics | none | **Missing** |

**Score: ~60–65% of the primitives already exist.** The missing 35% is orchestration and guards — not new science.

## 3. Verdict: yes, feasible — with one honest caveat

The workflow shape is absolutely reproducible in our codebase. What differs is the **model budget**:
AutoResearchClaw assumes strong paid models (it spends 23 stages × multi-agent calls). We run on
`:free` models at 18 req/min. So we should copy the **shape**, not the **volume**: fewer, gated,
higher-leverage stages; hard budget caps on every loop.

## 3.5 Status log

| Date | Phase | Result |
|---|---|---|
| 2026-10-17 | **Phase 1 — HITL gates** | **DONE.** 3 gates (literature / plan / quality), `Pause at gates` checkbox (default OFF), approval panel with Approve / Stop, status `rejected` keeps artifacts, 15-min auto-approve. 161/161 tests pass. |
| 2026-10-17 | **Phase 2 — Self-healing experiments** | **DONE.** `core/crew_repair.py`: run → classify → patch → AST re-scan → rerun, ≤3 attempts; no retry on blocked / missing package / timeout; `04b_fix_N.py` + `04b_fixed.md` saved; results carry `attempts`/`repaired`/`repair_history`. 164/164 tests pass. |
| 2026-10-17 | **Phase 3 — Statistics & charts** | **DONE.** `core/crew_stats.py`: normalizes scalar/list/`{mean,std,n}` metrics, computes 95% CI, writes `05b_stats.md` + `stats.png` (error bars), Results section replaced with the table + figure, unverified-number guard flags decimals not in the metrics. 165/165 tests pass. |
| 2026-10-17 | **Phase 4 — Citation verification** | **DONE.** `core/crew_citations.py`: arXiv → DOI → title → source layers; unverified & uncited references stripped, cited ones kept with a warning; `08_citation_audit.md/.json`. 166/166 tests. |
| 2026-10-17 | **Phase 5 — Conference templates** | **DONE.** `to_latex(template=plain|neurips|iclr|icml)` + UI combo; word-count guard (2,500–9,000) + anti-slop scan (`09_slop.txt`). 167/167 tests. |
| 2026-10-17 | **Phase 6 — Cross-run learning** | **DONE.** `core/crew_lessons.py`: lessons extracted from warnings/errors/failed steps, deduped+counted in `lessons.json`, top-k injected into manager/critic prompts. 168/168 tests. |
| 2026-10-17 | **Phase 7 — Benchmark harness** | **DONE.** `core/crew_bench.py` (0–100 rubric) + `experiments/bench/` with 10 topics and a mock/live runner writing JSON + markdown. 169/169 tests. |
| 2026-10-17 | **Bugfix — PDF "black box"** | **DONE.** Root cause: Qt `offscreen` QPA (used by the demo script + tests) ships with **zero system fonts**, so `QTextDocument` rasterizes every glyph as a filled rectangle — the user sees a solid black/grey block per line, with zero extractable text. Fix: `core.ui_main._ensure_pdf_fonts()` scans a cross-platform TTF list (Windows: `arial/segoeui/calibri/tahoma/verdana`; macOS: `Arial/Helvetica`; Linux: `DejaVuSans/LiberationSans/FreeSans`), loads whatever it finds via `QFontDatabase.addApplicationFont`, sets the first loaded family as the default font, then re-runs. Idempotent — no-op when the real desktop already has fonts. `report_to_pdf` calls it before printing. Strengthened the existing PDF test to assert the output has extractable text (was only checking the `%PDF-` header, which is why the bug went undetected). 169/169 tests pass. New sample PDF: `storage/workflow-demo-20261017-163158_FIXED.pdf`; before/after comparison: `storage/PDF_BEFORE_AFTER.png`. |

## 4. Implementation plan (mapped to our files)

### Phase 1 — HITL gates (highest ROI) · ~2–3 days · DONE 2026-10-17
The single biggest gap: today a bad direction burns 30+ requests over 17 minutes.
- `crew_graph.py`: `run_graph(crew, gate=callable)` — after the literature layer, after experiment
  design, and before the writer, call `gate(stage, payload)`; `None` = auto-approve (tests unchanged)
- `workers.py`: `CrewWorker` passes a gate callback that blocks on `threading.Event` until the UI decides
- `ui_main.py`: gate panel (papers kept / experiment spec / report preview) with **Approve / Reject**
- `storage.py`: persist gate decisions in `run.json`; reject → status `rejected`, artifacts kept
- Mirrors ARC stages 5, 9, 20

### Phase 2 — Self-healing experiments · ~1–2 days · DONE 2026-10-17
- `crew.py:stage5_run`: loop run → parse failure → `crew_repair.diagnose(code, stdout)` → patch → rerun,
  max 3 attempts, each attempt budget-checked; missing-package errors are not retried (no network in sandbox)
- New `core/crew_repair.py` (diagnosis prompt + patch extraction + AST re-scan)
- Mirrors ARC stage 13

### Phase 3 — Statistical analysis + charts · ~1–2 days · DONE 2026-10-17
- Require experiment code to emit `{"metrics": {"name": {"mean": x, "std": y, "n": k}}}`
- New `core/crew_stats.py`: aggregate seeds/conditions, compute CI, generate comparison chart + markdown table
- `harden_report` only accepts numbers present in this metrics JSON (extends VerifiedRegistry idea)
- Mirrors ARC stage 14

### Phase 4 — 4-layer citation verification · ~1 day · DONE 2026-10-17
- Extend `crew_verifier`/`crew_polish.ref_verify`: arXiv ID check → Crossref/DataCite DOI → title match
  (S2) → LLM relevance score; fabricated refs removed, not just flagged
- Mirrors ARC stage 23

### Phase 5 — Conference LaTeX templates · ~1 day · DONE 2026-10-17
- `crew_polish.to_latex(..., template="neurips|iclr|icml")` — preamble + `\usepackage` sets
- Word-count guard (5,000–6,500) + anti-slop scan (repeated boilerplate, empty claims)
- Mirrors ARC stages 16–22

### Phase 6 — Cross-run learning · ~1 day · DONE 2026-10-17
- New `core/crew_lessons.py`: extract structured lessons from failures/warnings into
  `%LOCALAPPDATA%\NewsReports\lessons.json`; inject the top-k into manager/critic/writer prompts
- Mirrors MetaClaw

### Phase 7 — Benchmark harness · ~2 days · DONE 2026-10-17
- `experiments/bench/` with 10–20 topics + rubric; a script runs them nightly and scores
- Mirrors ARC-Bench (smaller)

**Total ≈ 10–12 focused days.** Recommended order: 1 → 2 → 3 → 4 → 5 → 6 → 7.

## 5. What NOT to copy

| ARC feature | Why skip |
|---|---|
| CLI / OpenClaw / ACP / Discord / Telegram bridges | We are a desktop app; the UI is the interface |
| 23 separate stage modules | Our DAG is cleaner; add stage labels, not files |
| Domain agents (HEP, biology, chemistry, robotics) | Out of scope for a tech-news/CS-focused app |
| 6 HITL modes | Start with 2: full-auto + gates |
| 2,699 tests | Keep our 158 targeted tests + add per-phase regression |
| OpenCode "Beast Mode" codegen | Our coder prompt + sandbox is enough at our scale |

## 6. Risks

1. **Model ceiling** — free models cap paper quality (our real run: 39/100). Gates + repair loops help
   structure, not reasoning depth. Phase 7 (benchmark) will make this measurable.
2. **Gate UX in Qt threads** — the worker must block while the UI stays responsive; needs a
   `threading.Event` handshake and a cancel path (test with `QT_QPA_PLATFORM=offscreen`).
3. **Repair loop budget** — cap at 3 attempts and 10% of the run's request budget.
4. **Rate limits** — Crossref/arXiv checks are throttled; batch them after the run (already the QC pattern).

## 7. Bottom line

Yes — we can build this workflow. We already have the expensive parts (8-source literature, DAG,
sandbox, budget, anti-fabrication, QC/polish, LaTeX). What AutoResearchClaw adds is **discipline**:
gates before spending, repair loops instead of one-shot runs, statistics instead of prose, and
learning across runs. Phase 1 (gates) is the highest-value first step and can ship without touching
the DAG's parallel structure.
