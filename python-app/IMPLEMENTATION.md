# Implementation log — 3 phases of Crew upgrades (research & paper writing)

Date: 2026-10-07 (updated 2026-10-17) · Scope: `python-app/core/` — the Crew DAG
(manager → literature → data → experiment → evidence → writer → reviewer), the
OpenRouter free-model pool, 8 paper sources.

Goal: the written report should be a finished paper with real sources and no
fabricated numbers or citations.

---

## 1. Overview: 7 ideas → 3 phases

| # | Idea | Phase | New file | Status |
|---|------|-------|----------|--------|
| 6 | Tiered models (Eco/Balanced/Premium) | 1 | — (edits `config.py`, `budget.py`, `crew.py`, `workers.py`, `ui_main.py`) | done |
| 4 | Semantic gap detection | 1 | `core/crew_gap.py` | done |
| 1 | Citation verifier (multi-hop) | 2 | `core/crew_verifier.py` + `verify` node | done |
| 7 | Self-consistency voting (ensemble) | 2 | `core/crew_ensemble.py` | done |
| 2 | Two-stage literature (taxonomy + deep reader) | 3 | `core/crew_taxonomy.py` | done |
| 3 | Evidence-based experiment (inventory + labeling) | 3 | `core/crew_inventory.py` | done |
| 5 | Structured reasoning chain (JSON + reflection) | 3 | `core/crew_reasoning.py` | done |

Cross-cutting rule: **every new feature has a safe fallback** (error → skip,
continue with the old pipeline) and is **gated by `budget_mode`** — eco/balanced
keep the old behavior; only premium spends extra requests.

---

## 2. Phase 1 — Quick wins

### 2.1 Idea 6: Tiered models (`config.py`, `budget.py`)

- `CREW_BUDGET_MODES` in `core/config.py`:
  ```python
  eco:      max_rounds=1, paper_per_source=4, all enable_*=False
  balanced: max_rounds=2, paper_per_source=6, enable_gap_detection=True (default)
  premium:  max_rounds=3, paper_per_source=8, deep_papers=True, everything on
  ```
- `budget.py`: 5 new roles in `ROLE_MODELS`/`ROLE_LABEL`/`ROLE_EFFORT`:
  `taxonomy`, `deep_reader`, `verifier`, `reflection`, `judge` (each ≥2 models — enforced by tests).
- `crew.py`: `Crew.__init__` takes `budget_mode="balanced"`; `stage1_papers`
  reads `paper_per_source` from the mode (the old deep checkbox still wins, to
  preserve old behavior); `run()` writes `budget_mode` into the summary.
- `workers.py`: `CrewWorker` accepts + forwards `budget_mode`.
- `ui_main.py`: `cbo_budget` combo (Eco/Balanced/Premium, setting
  `crew_budget_mode`), passed to `CrewWorker`.

### 2.2 Idea 4: Semantic gap detection (`core/crew_gap.py`, new)

- 4 pure-code functions (0 LLM requests):
  - `extract_concepts(roadmap)` — capitalized terms (RAG, GPT-4…) from
    title/subquestions/literature_focus/experiment_spec (matches the real
    roadmap schema, not the draft's `aspects`).
  - `coverage_analysis(concepts, papers)` — fuzzy match each concept in
    title+abstract+why+claim; returns `covered/gaps/coverage_rate`.
  - `gap_queries(gaps, question)` — up to 2 targeted queries.
  - `should_expand(...)` — gate deciding whether the supplementary round runs.

---

## 3. Phase 2 — Core quality

### 3.1 Idea 1: Citation verifier (`core/crew_verifier.py` + `verify` node)

- Multi-hop check: claim → paper → verbatim quote from the abstract; the quote
  must literally appear in the retrieved abstract (`quote_found`), otherwise
  the claim is `uncertain` and the writer must hedge.
- The `verify` node always exists in the DAG but returns `verify=None` in
  eco/balanced, so the old graph behavior is unchanged there.

### 3.2 Idea 7: Self-consistency voting (`core/crew_ensemble.py`)

- For the manager + reviewer: N samples, majority vote on JSON fields.
- `Crew.ask` has no `force_model`, so the ensemble temporarily swaps slot 0 of
  `ROLE_MODELS[role]` and restores it in `finally`.

---

## 4. Phase 3 — Advanced

### 4.1 Idea 2: Two-stage literature (`core/crew_taxonomy.py`)

- Taxonomy (LLM) classifies kept papers into core/supporting/survey…
- Deep reader extracts claims/methods/results per top paper.
- **CORE must not be empty**: prompt rule + `ensure_core()` auto-fill of the
  top-3 by score (pure code) as a safety net.

### 4.2 Idea 3: Evidence-based experiment (`core/crew_inventory.py`)

- `scan_resources(papers)` finds datasets/APIs/benchmarks mentioned in papers
  (0 requests) and injects constraints into the experiment spec.
- `label_results(code, results)` marks `is_real` / `data_kind` so the writer
  and `harden_report` know which numbers are measured vs simulated.

### 4.3 Idea 5: Structured reasoning (`core/crew_reasoning.py`)

- Reasoning graph (connections with confidence), reflection pass flags weak
  connections; output `synthesis_reasoning.json` + `synthesis_reflection.json`.

---

## 5. Bugs hit + unexpected results (all handled)

| # | Bug / surprise | Fix |
|---|----------------|-----|
| 1 | Test collection failed: every role in `ROLE_MODELS` must have ≥2 models, but inventory is pure code (`[]`) | Removed `inventory` from `ROLE_MODELS`/`ROLE_LABEL` |
| 2 | Test failed: `len(NODES) == 10` but 11 (verify node added) | Updated test to 11 + comment that verify self-skips in eco/balanced |
| 3 | Test failed: `layers[3] == ["synthesizer"]` — now `["verify"]` | Updated test: layer 3 = verify, synthesizer → 4, critic/idea → 5, writer → 6, reviewer → 7 |
| 4 | Draft `extract_concepts` read `roadmap["aspects"]`; real schema uses `subquestions`/`literature_focus` | Rewrote against the real schema in `crew_graph.DEFAULT_ROADMAP` |
| 5 | `Crew.ask` has no `force_model` for the ensemble | Temporarily swap slot 0 of `ROLE_MODELS[role]`, restore in `finally` |
| 6 | Smoke test printed emoji ⚠️ → `UnicodeEncodeError cp1252` on Windows console | Console-only issue, not a bug — `stdout.reconfigure(utf-8)` |
| 7 | Surprise (good): full mock DAG still 13 requests at balanced — gap detection did not trigger because coverage was sufficient, proving the `should_expand` gate works | No change; only premium adds requests |

Final verification: `py_compile` on 12 core files — **COMPILE_OK**; test suite
clean; research 13 req / forecast 12 req / paper = research; pure-code smoke
tests (gap/inventory/ensemble/verifier/reasoning) — **ALL_SMOKE_OK**.

---

## 6. Request estimates per mode (real runs, retries excluded)

| Mode | Base | +Gap | +Verify | +Tax/Deep | +Ensemble | +Reason | Total |
|------|------|------|---------|-----------|-----------|---------|-------|
| Eco | ~50 | — | — | — | — | — | **~50** |
| Balanced | ~80 | +0-1 | — | — | — | — | **~80** |
| Premium | ~80 | +1 | +2-3 | +4 | +4 (mgr+rev) | +2 | **~95-110** |

---

## 7. Files changed / added

New (7): `crew_gap.py`, `crew_verifier.py`, `crew_ensemble.py`,
`crew_taxonomy.py`, `crew_inventory.py`, `crew_reasoning.py`, this file.

Edited (6): `config.py` (`CREW_BUDGET_MODES`), `budget.py` (5 new roles),
`crew.py` (budget_mode + per-source + summary), `crew_graph.py` (verify node,
ensemble, taxonomy, inventory, reasoning, `run_graph(max_revise)`, artifacts),
`workers.py` (passthrough), `ui_main.py` (Eco/Balanced/Premium dropdown),
`tests/test_core.py` (node count 10→11, layers).

---

## 8. First real premium run (2026-10-08)

### 8.1 Measured numbers

- 47 requests, ~4.6k tokens/request on average, 6m10s.
- Cheaper than estimated (~100): the initial estimate summed the worst case of
  every branch; the gates (`should_expand`, skip when sufficient) cut a lot.

### 8.2 Issues found during the run

1. **Taxonomy CORE empty**: the classifier put no paper in core although
   GPTQ/AWQ clearly are core. Fallback top-score kept deep reads running.
   Fix: prompt rule + `ensure_core()` auto-fill.
2. **ling-3.1-flash 429s everywhere** (manager, critic, idea, reviewer) —
   apodex/dots carried the run; if all three fail the run dies. Current
   mechanism (fallback + skip 403/404) is enough; monitor.

### 8.3 Manual review of the first report

- **Literature (`02_literature.md`)**: good structure (question → 4 approach
  families → comparison → gaps → open questions); numbers quoted correctly
  from deep reads. Minus: paper [4] has no abstract yet was cited twice — the
  verifier flagged 1/2 of those claims (NOT_MENTIONED).
- **Reasoning JSON**: 4 connections with distinguishable confidence (0.75-0.8
  strong, 0.4-0.5 weak) → reflection flagged the 2 weak ones correctly. Gaps
  match the report's Limitations → consistent pipeline.
- **Reviewer (29/100)**: specific must_fix, correct diagnosis (demands a real
  experiment, verification of [4]/[1], filling in Results). Revise × 3 rounds
  did not converge because "run a real experiment" is unsatisfiable in
  read-only mode — the designed early-stop (compare must_fix signatures) would
  catch identical requests, but here each round differed, so all 3 ran.
  Acceptable.
- **Verdict**: the report is honest, no fabricated numbers — the goal is met.
  The low score comes from missing experiments + thin literature, not
  hallucination.

### 8.4 Bugs found during review (fixed, suite still green)

1. **Inventory race (severe)**: `node_experiment` runs in parallel with
   `node_literature` at layer 1 → `scan_resources` scanned when
   `crew.papers == []` → `03c_resources.json` always empty. Fix: finalize in
   `node_evidence` (deps include experiment + literature) — rescan, relabel,
   overwrite both artifacts. Verified on run 2: `datasets=2, has_real_data=true`.
2. **Taxonomy CORE empty**: two-layer fix — prompt says "must not be empty" +
   `ensure_core()` auto-fill top-3 by score. Verified on run 2: core=2 without
   auto-fill → the prompt worked (the net stays for bad cases).
3. **`01_papers.json` stale**: gap expansion appended to `crew.papers` AFTER
   `stage1_papers` wrote the file → file had 4/8 papers (summary + report said
   8). Fix: rewrite `01_papers.json` in `node_literature` before
   `stage2_literature`.
4. **Dirty headings**: model copied prompt descriptions + junk HTML tags into
   headings (`## 6. Discussion (…có/không]</b> endors</b>…)`). Fix:
   `clean_headings()` (pure code) called before `harden_report` — strips HTML
   tags + trailing `(...)` on heading lines, never touches the body.
5. **Not a bug**: query "sánh kỹ thuật…" lost "So" due to `limit=7` + latin
   preference (by design — arXiv indexes English); results still hit
   GPTQ/AWQ.

## 9. Test case 2 — RAG retrieval (literature-rich topic, 2026-10-08)

- 12 candidates → 6 relevant papers kept (previously 2, one off-topic).
- Run: 201 s / 7 requests (previously 336 s).

## 10. Test case 3 — RAG + allow_run=True (2026-10-08)

- BUG #5: backend not ready still cost a self-fix request + wrong `ran=True`.
  Fixed: check backend readiness before running.

## 11. New task kind: survey — literature survey WITHOUT code/sandbox

- `survey` drops the experiment + data nodes, uses its own section frame
  (no Experiments/Results), and the reviewer does not deduct for missing
  numbers. Verified: 6 requests, Accept.

## 12. Survey demo (balanced, 2026-10-08)

- BUG #6 (fixed): fabricated citations survived the revise loop — after
  revise, `[n]` beyond the catalogue now triggers a red banner + warning.

## 13. Remaining work

1. Optional: draw a knowledge graph from `synthesis_reasoning.json` in the UI.
2. Optional: cheaper eco model pool (eco currently only cuts requests).
3. Prepare the WSL sandbox on the test machine and re-run case 3 to verify the
   "real numbers → Accept" path end to end.
4. **2026-10-17**: app translated to English; QC & polish chain (Phase A of
   the roadmap) and LaTeX export (Phase D) implemented; "Experiments"
   checkbox added; real paper run + PDF verified.
