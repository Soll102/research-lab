# Roadmap — Labs → arXiv-grade Papers (+ Sandbox Verdict)

> Written: 2026-10-17 · Follows `2026-10-17-app-review-labs-arxiv.md`
> Goal: make Labs produce papers like arXiv — **real problems, real solutions, real citations** —
> and answer: **do we need the sandbox to write a paper?**

---

## 1. The sandbox question: do we need it to write a paper?

**Short answer: No — not for the kind of paper Labs is best positioned to write. The sandbox is optional, and it's now an explicit choice in the UI.**

There are two paper archetypes, and arXiv accepts both:

| Archetype | What it needs | Sandbox needed? | Labs today |
|---|---|---|---|
| **Analysis / survey paper** ("So sánh các phương pháp reranker cho RAG") | Real literature (8 sources ✓), synthesis, honest gaps, verified citations | **No** | Works today — the Oct 8 run proved a 14 KB structured review; the `survey` kind runs the whole DAG with **zero code** and got Accept |
| **Empirical paper** ("Method X beats Y on Z, +12%") | The above **plus real experiments with reproducible numbers** | **Yes** — or external compute | Was fully dead; restored today behind the "Thí nghiệm" checkbox |

What we found in the code (before today's fix):
- `stage5_run` was **hardcoded to skip** execution ("Chế độ nghiên cứu khoa học") — `allow_run` was stored but never read
- The UI **hardcoded `allow_run=False`** — there was no way to run code even if you wanted
- `paper` kind still *wrote* experiment code it never ran — burning ~3 requests per run for nothing
- Sandbox setup/status UI were empty `pass` stubs

**What changed today (implemented, 157/157 tests pass):**
- New **"Thí nghiệm"** checkbox on the Labs page (default **OFF**):
  - **OFF** → DAG drops the experiment node entirely (like `forecast`/`survey`): a literature-analysis paper, ~3 requests cheaper, **no sandbox needed at all**
  - **ON** → experiment node runs: AI writes code → AST scan → executes in the sandbox (WSL/Docker/subprocess) → parses `KEY: value` / `RESULT_JSON:` metrics → copies `figure.png` back to the run folder
- Sandbox backend status now shown live on the Labs page ("Sandbox: docker → wsl → subprocess")
- `glm-5.2:free` removed from the Settings model list (dead since Oct 7)

**Verdict for the roadmap: scope Labs to analysis papers by default. The sandbox is the opt-in path for empirical claims — not a prerequisite for a paper.**

---

## 2. Feasibility: can free models reach arXiv quality?

Honest assessment of each arXiv requirement against the current engine (free-tier models, 940 requests/day):

| Requirement | Feasible with free models? | Why |
|---|---|---|
| Well-posed problem statement | **Yes** | Manager node already produces roadmaps; a dedicated Problem/Contribution node is a prompt-level change |
| Related work + verified citations | **Yes** | 8 literature sources + code-level citation coverage checks already work; Crossref verification is planned (QC plan Task 3) |
| Novelty check vs arXiv | **Yes, cheap** | Title/abstract dedup against arXiv API — 0 LLM requests |
| Real experiments (numpy/sklearn scale) | **Partially** | Sandbox restored today; scope must stay small (TF-IDF/BM25/ranking demos, not GPU training). Real numbers from *literature* (meta-analysis) are the fallback |
| English manuscript | **Yes** | Force English in `paper` mode (prompt-level) |
| LaTeX + BibTeX | **Yes** | `REPORT_SECTIONS` is single-source; BibTeX generation is planned (QC plan Task 3); LaTeX = template fill |
| Peer-review-grade self-critique | **Partially** | Reviewer already scored 33/100 correctly on a bad run — the gate works; quality ceiling is the model, not the pipeline |

**Bottom line: an arXiv-*shaped* paper (structure, citations, reproducibility bundle) is fully feasible. arXiv-*accepted* quality depends on the topic and the experiments — that's a model-and-scope problem, and the honest way to handle it is the quality banner the app already prints.**

---

## 3. Roadmap (updated after today's fixes)

| Phase | Work | Status | Effort |
|---|---|---|---|
| **A. Finish the QC plan** | `crew_polish.py` + Crossref reference verify + BibTeX/RIS export + "Chấm & Sửa" button (Tasks 3–7 of `2026-10-15-qc-polish-report.md`) | TODO | ~1–2 days |
| **B. Problem framing** | Problem/Contribution node in DAG + novelty scan vs arXiv + force English in `paper` mode | TODO | ~2–3 days |
| **C. Real experiments** | ~~restore sandbox execution~~ **DONE today**; remaining: auto-prompt WSL/Docker setup on first "Thí nghiệm" run + tighten "no metrics → no Results" gate | **Half done** | ~1 day left |
| **D. Submission format** | LaTeX export from `REPORT_SECTIONS` + `figure.png` embedding + BibTeX from Phase A | TODO | ~1–2 days |
| **E. Reliability** | Diagnose the 7 recent runs that wrote 0 files (runs dying before the first artifact — likely model-scan/quota at startup) | TODO | ~0.5 day |

### Recommended next steps (in order)
1. **Phase E first** (small, unblocks everything — a run that writes nothing is useless regardless of quality)
2. **Phase A** (the plan is already written and half-built; un-deads `crew_qc.py`)
3. **Phase B** (this is what makes it a *paper* instead of a *report*)
4. **Phase D** (arXiv submission needs LaTeX; .md + PDF won't do)

### What "done" looks like
A user opens Labs, types a research question, picks "Bài báo khoa học" (English auto-forced), leaves "Thí nghiệm" off for an analysis paper — and gets:
- a problem statement + explicit contributions
- ≥8 verified references (Crossref-checked, BibTeX included)
- a structured manuscript (Abstract → … → Conclusion → References)
- `REPRODUCE.md` + LaTeX export, ready for arXiv submission
- honest quality banners when the evidence is thin — never fabricated numbers

If they tick "Thí nghiệm", they additionally get real sandbox-run numbers with figures — provided they prepared WSL/Docker (status shown on the page).
