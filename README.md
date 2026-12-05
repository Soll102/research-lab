<div align="center">

![AI Labs — Your personal research workspace](docs/assets/ai-labs-banner.svg)

**Discover useful work. Ask better questions. Build a traceable research draft.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-378ADD?style=flat-square&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![PySide6](https://img.shields.io/badge/Desktop-PySide6-229C74?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![OpenRouter](https://img.shields.io/badge/Models-OpenRouter-5266DB?style=flat-square)](https://openrouter.ai/)
[![LabsPaperBench](https://img.shields.io/badge/Benchmark-LabsPaperBench-936DE0?style=flat-square)](python-app/benchmarks/labs/README.md)

[Quick start](#quick-start) · [Research workflow](#research-workflow) · [Benchmark](#benchmark) · [Technical guide](python-app/README.md)

</div>

AI Labs is a personal desktop app for research discovery, AI conversations and evidence-first article drafting. Read technology news, explore GitHub projects, collect papers, and turn a focused question into a draft with its sources, review findings and reproducible artifacts beside it.

The app uses PySide6 and OpenRouter. Labs uses a semi-autonomous research workflow by default: you approve research direction, selected sources, the method and the final draft; agents work automatically between those reviews.

## What you can do

| Workspace | What it provides |
|---|---|
| **News** | HackerNews and Dev.to, search, bookmarks and multi-item AI processing |
| **Trending** | GitHub daily, weekly and monthly trending, language filters and repository search |
| **Papers** | arXiv, Hugging Face Daily Papers, Semantic Scholar and OpenAlex discovery with PDF links |
| **AI** | Multiple conversations, block streaming, follow-up context, Stop and Markdown export |
| **Saved** | Bookmarked news and papers |
| **Labs** | Scientific articles, research reports, literature surveys and forecasts |
| **Workspace files** | Local notes, frozen inputs, experiment outputs, drafts and resumable runs |

Labs can autonomously search the public web, read websites and PDFs, follow links,
collect structured data and search academic indexes. It adapts its next action to
evidence gaps, with saved source snapshots and resumable tool receipts. Turn on
**Agent-directed web discovery** in Labs Setup (enabled by default). It operates
between the human review points. The eight paper
adapters remain available: arXiv, Semantic Scholar, OpenAlex, Hugging Face,
Crossref, PubMed, Europe PMC and DOAJ. See the
[autonomous workflow and limits](python-app/README.md#targeted-discovery-and-manuscript-writing).

## Quick start

Use **Python 3.11 or newer**. Windows is the primary development and packaging platform; the source app uses cross-platform Qt.

```powershell
git clone https://github.com/Soll102/AI-Labs.git
cd AI-Labs
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r python-app/requirements.txt
python python-app/app.py
```

Add an OpenRouter key in **Settings**, or create `python-app/.env`:

```dotenv
OPENROUTER_API_KEY=your_openrouter_api_key
```

The app selects from its configured free-model catalog. Availability, quotas and context limits depend on the provider. A GitHub token is optional for higher API limits. Never commit credentials. Settings saved in the app take precedence over `.env` and environment variables.

## Research workflow

The full workflow is a dependency-enforced **13-node research DAG**. Task type and experiment permissions determine which branches run.

```text
Manager → Literature + Data → Evidence → Verification → Synthesis
                                                           ↓
                                                   Design → Method review
                                                           ├── Experiment → Analysis
                                                           └── Future hypotheses
                                                                        ↓
                                                              Writer → Reviewer
                                                                        ↺ bounded revisions
```

**Semi-autonomous research** is enabled in Labs Setup by default. The workflow
waits for your approval after Manager (before discovery), literature screening,
method review (before code generation or writing), and final article review.
Review the full plan, source records and findings in **Artifacts**, or the draft
in **Report**, while approval is pending. Choose **Approve & continue** or
**Stop here**; completed work and human decisions are saved.

### Literature discovery that serves the article

Inspired by [PaperOrchestra](https://github.com/google-research/paper-orchestra), Evidence-first Labs starts with a targeted search plan: method themes, background context and explicitly named dependencies from the question and attached materials.

Complementary queries run concurrently through source APIs. Candidates are deduplicated and screened for source text and an optional publication cutoff. Explicit relevance decisions select useful work across themes; source-provider quotas do not discard useful foundations, and off-topic papers do not fill a minimum count. A citation map records identities, relevance and abstract/full-text scope.

LLMs propose queries and relevance judgments. Bibliographic records come from retrieved metadata or explicitly labeled user inputs. Source identity is distinct from scientific claim support.

### Writing around an argument

The writer builds a research story and section contracts. Each section receives a comparison brief covering mechanisms, evaluation settings, controls, tradeoffs and limitations, plus source-linked evidence and recorded measurements when available.

Related work groups competing approaches. Comparisons respect differences in datasets and metrics. The **abstract is written after the body**, then placed first in the assembled article. Writing parts have checkpoints; revisions target requested sections.

Labs retains honest limitations and distinguishes published results, local measurements and proposed experiments. Generated article prose is **English**, including when the question is entered in another language. Quote matching establishes provenance; scientific interpretation remains a fallible review task.

## Your first Labs run

1. Choose Scientific Paper, Research, Literature Survey or Future Forecast.
2. Choose or create a workspace; attach notes or datasets with **Files → Use in run**.
3. Enter a specific question and keep **Evidence-first articles** enabled.
4. Start with **Experiments disabled** for literature synthesis. Prepare WSL or Docker before enabling local execution.
5. Select Eco, Balanced or Premium. Use Long run for configurable length, durable writing parts and resume.
6. Review each human checkpoint, then inspect the final report alongside the source map, claim audit and readiness findings. Internal review records actionable findings without assigning quality scores.

Example question:

> Compare exact and approximate attention approaches for efficient Transformers. Explain mechanisms, memory behavior and evaluation conditions. Distinguish published findings from proposed local experiments, and avoid a universal speed ranking across incompatible hardware.

Unanswered reviews pause after 15 minutes. Use **Runs → Resume** to review the pending decision without repeating completed research. Saved review requirements remain active even when Setup is changed. Turn off **Semi-autonomous research** to make new runs autonomous. See the [workflow guide](python-app/README.md#semi-autonomous-research) and [workspace guide](python-app/README.md#workspace-and-long-runs).

## Inspectable artifacts

```text
your-workspace/
├── notes/                         research notes
├── data/                          input datasets
├── experiments/<run-id>/         isolated execution attempts
└── runs/<run-id>/
    ├── inputs/                   frozen snapshots and hashes
    ├── 00_research_plan.json     initial direction proposed by the manager
    ├── human_decisions.json      approvals/rejections bound to reviewed content
    ├── 01a_literature_plan.json   themes, dependencies and queries
    ├── 01_papers.json            selected sources
    ├── 01i_citation_map.json      citation identities and text scope
    ├── evidence_ledger.json      source-linked claims and quotes
    ├── 08a_manuscript_plan.json  thesis and comparison axes
    ├── 08a_outline.json          section goals and citations
    ├── 08_draft.md               draft saved during writing
    ├── 08_report.md              assembled article
    ├── 08d_article_audit.json    assigned-claim audit
    ├── readiness.json            unresolved review findings
    ├── run_diagnostics.json      measured diagnostics; no composite quality score
    └── context/checkpoint.json   resumable state
```

Output tabs separate Progress, Report and Artifacts. Export options include Markdown, PDF, BibTeX, RIS and LaTeX. CVPR 2027 and ICLR 2026 export complete projects with pinned official styles, bibliography, tables and figures. Update venue-specific submission details before submitting a draft.

## Benchmark

**[LabsPaperBench](python-app/benchmarks/labs/README.md)** provides frozen inputs, explicit failure coverage and a matched single-pass baseline. Version 1 contains **10 cases and 8 official abstract snapshots**: sparse/detailed pairs for attention, retrieval, parameter-efficient adaptation and quantization, plus missing-evidence and unsupported-superiority cases.

Tracks isolate **writing**, **discovery**, or the **production pipeline**. Diagnostics include citation precision, must-cite recall, source selection, language and duplication. Optional independent judging assesses grounding, synthesis, comparability, clarity, coverage and limitations. A/B packets support counterbalanced human review. Missing reviews remain missing; the tool does not infer a win rate.

Open **Labs → Benchmark** to run the full frozen suite or a selected case, choose
Labs or its single-pass baseline, and inspect saved results without model requests.
The panel verifies manuscripts, registries, dataset hashes and execution receipts,
then recomputes diagnostics. Failed and pending cases remain in the selected
denominator; unknown usage stays unknown. Internal reviewer grades and the former
weighted 0–100 rubric have been removed. Model judge scores are estimates;
blinded human review provides separate evidence about writing quality.

```powershell
# No model request: validate frozen benchmark inputs
python python-app/benchmarks/labs/benchmark.py validate

# Recompute and inspect saved diagnostics; no model requests
python python-app/benchmarks/labs/benchmark.py inspect path/to/saved-benchmark

# Live writing test: consumes provider quota
python python-app/benchmarks/labs/benchmark.py run --case attention-sparse --track writing --variant labs --output python-app/benchmarks/labs/results/my-run
```

The [benchmark guide](python-app/benchmarks/labs/README.md) covers baselines, judging, full-suite runs and interpretation. This small development benchmark measures regressions; it is not an acceptance predictor.

For research-paper **writing quality**, the separate
[PaperWritingBench integration](python-app/benchmarks/paper_writing/README.md)
uses the official 200-paper dataset, a frozen 20-paper development split and
180 held-out papers. It supports actual native writing, blinded human review,
separate grounding judgments and paper-cluster uncertainty reporting. Offline
validation does not infer quality scores; live generation and human evaluation
are separate steps.

## Development and packaging

Code is in `python-app/`: `core/` contains the app and research workflow, `benchmarks/labs/` the benchmark CLI and frozen dataset, `tests/` the offline regressions, and `assets/` the bundled fonts and artwork.

```powershell
python -m pip install pytest pytest-subtests
python -m pytest python-app/tests -q

# Optional static analysis (undefined names, unused imports and syntax errors)
python -m pip install ruff
python -m ruff check python-app

# Windows executable; use -FastStart for a directory bundle
cd python-app
.\build_exe.ps1
```

The default executable is `python-app/dist/AI Labs.exe`. The build helper bundles theme/assets, checks build failures and verifies the executable exists. Run the printed `--selftest` command to check packaged startup. Live benchmark runs are separate from offline regression tests.

## Practical limits

- **Completion is not publication readiness.** Inspect `readiness.json`; even `reviewed_draft` still needs independent scientific and editorial assessment.
- **Correct measurements do not guarantee good prose.** Numerical recalculation, source integrity and editorial review are separate checks.
- **Abstracts have limited scope.** Models may still infer unsupported details or miss contradictory evidence.
- **Long runs have finite budgets.** Retries, quota waits and claim audits consume requests. Exact length and complete recall are not guaranteed.
- **Attached text reaches the selected model provider.** Snapshots and prompts remain local plaintext; attach material you intend to send.
- **Execution needs prepared isolation.** WSL/Docker setup, resource limits and remaining isolation constraints are covered in the technical guide.

## Guides and references

| Document | Purpose |
|---|---|
| [Technical guide](python-app/README.md) | Workspace, resume, quota, sandbox and exports |
| [LabsPaperBench](python-app/benchmarks/labs/README.md) | Dataset, tracks, matched experiments and rubric |
| [Implementation and smoke results](docs/2026-11-19-paper-writing-benchmark.md) | Changes, checks and observed limitations |
| [Complete validation pilot](docs/2026-11-19-labs-validation-v2.md) | Ten matched cases, calibration, recovery and conference export |
| [Benchmark and research-lab audit](docs/2026-11-19-research-lab-audit.md) | Artifact integrity, pilot limitations and pipeline gaps |
| [Ideas + logs → conference draft](docs/superpowers/specs/2026-11-19-ideas-logs-to-paper.md) | Proposed materials-first framework and acceptance criteria |
| [Research workflow audit](docs/2026-11-05-research-pipeline-v2.md) | Role ownership and research contracts |
| [Writing/evidence changes](docs/2026-11-07-writing-evidence-quality.md) | Measured facts and validation history |
| [PaperOrchestra](https://github.com/google-research/paper-orchestra) · [paper](https://arxiv.org/abs/2604.05018) | Inspiration for targeted discovery and manuscript synthesis |

Renamed from NewsReports on 17 October 2026. Existing local data is adopted automatically; historical internal names remain in compatibility code and old artifacts.

<details>
<summary>Detailed desktop feature reference</summary>

### Desktop features

- **Left sidebar**: News / Trending / Papers / AI / Saved / Labs / Settings (replaces the old top tabs)
- **News**: cards with colored source badges (HN amber / Dev.to green), multi-select for AI processing, debounced search, bookmark with ☆
- **Real trending**: reads `github.com/trending` directly (Day / Week / Month + language filter), shows **"+N stars today/this week/this month"**; network errors fall back to the Search API; repo search box (Enter to search by keyword + language filter, ✕ to return to trending)
- **Research papers**: 4 free keyless sources — **arXiv** (newest), **HuggingFace Daily Papers** (hot today), **Semantic Scholar** & **OpenAlex** (most cited); search by topic + year range; open PDF straight from the card; select papers for AI summarization / idea generation
- **AI chat (multiple conversations)**: left column lists chats — create / rename / export .md / delete / search (diacritic-insensitive); answers appear **block by block, each block once** (no per-character typing) with a **Stop** button; markdown rendered by a custom parser so no stray characters leak; follow-up questions carry the full conversation context; model + length selectors on the page; multi-line input (Enter sends, Shift+Enter newline); "Selected" chips with inline ✕
- **Labs (crew engine)**: 4 task kinds — **Scientific Paper**, **Research**, **Literature Survey**, **Future Forecast**; 13-node research DAG (Manager → Literature/Data → Evidence → Verify → Synthesis → Final Design → Method Review → optional Experiment → Analysis → Writer → Reviewer, with bounded revisions); **Experiments checkbox** (off by default = literature-only paper, no sandbox needed; on = real sandboxed code execution); **3 budget modes** (Eco / Balanced / Premium); **Deep mode** (pool ~150 + triage); 8 paper sources with 2-round rerank; **Semi-autonomous research** (default on; approve/stop at research direction, literature, method and final draft); **QC & Polish** (deterministic scans + Crossref reference check + controlled polish); **BibTeX / RIS / LaTeX** export; in-app **3-tab output** (Progress / Report / Artifacts); PDF export; thinking display; anti-fabrication gates
- **Workspace + long runs**: select a local folder from Labs; browse/edit text files and attach frozen inputs to a run. Reports, experiments, drafts and context stay in that folder. Long run supports configurable article length, source-addressed context retrieval, atomic checkpoints and **Resume**. Resizable panels, collapsible setup and **Focus results** leave more room for reading/writing. See [the long-run guide](python-app/README.md#workspace-and-long-runs).
- **Evidence-first articles**: targeted source discovery, a citation map, source-linked claim ledger, thematic argument outlines, scoped revisions and a final audit of detected cited/quantitative claims. Available by default in Labs; execution stays opt-in. [Article-quality guide](python-app/README.md#evidence-first-articles).
- **English-only Labs papers**: questions can be entered in any language, but article prose, titles, headings and polishing are English. Section contracts, exact claim/quote references and bounded model requests protect the validation workflow. [English policy and validation guide](python-app/README.md#english-only-labs-articles).
- **Saved**: dedicated page collecting bookmarked news and papers
- **Custom app icon** for the exe (Slate theme)

## Run

```powershell
cd python-app
python -m pip install -r requirements.txt
python app.py
```

## Build exe

```powershell
cd python-app
.\build_exe.ps1
```

Exe: `python-app/dist/AI Labs.exe`. The helper bundles the Slate theme, fonts and application assets. The usage HUD uses native Qt; matplotlib supports experiment chart export.

Research workflow v2: [Vietnamese audit, role contracts and pipeline guide](docs/2026-11-05-research-pipeline-v2.md). Runs preserve a research protocol, search records, execution provenance and explicit draft readiness.

</details>

Research materials, isolated conference authoring, the optional adapted writing
engine and the native Research quality workbench are documented in
[the Python app guide](python-app/README.md). The separate
[LabsResearchBench guide](python-app/benchmarks/research/README.md) describes
offline synthetic fixtures, explicit live authorization and failure-aware review
reports. [Implementation progress](docs/superpowers/plans/2026-11-21-implementation-progress.md)
records each phase and its verification limits.
# OpenRouter Free — experimental development branch

This checkout is the `openrouter-free` distribution for testing new Labs features.
It uses validated OpenRouter free models, existing quotas and role assignments.
The shareable custom-provider distribution is on the `custom-api-provider` branch,
with a separate checkout at `D:\Projects\AI_labs-custom-api` on this machine.
