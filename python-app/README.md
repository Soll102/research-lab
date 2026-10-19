# AI Labs — PySide6 edition (lightweight, single user)

Desktop app: tech news collection + GitHub trending + OpenRouter AI chat + an automated research/paper pipeline.

```
python-app/
  app.py            <- run this file
  core/
    ui_main.py      <- UI (sidebar + 7 pages)
    services.py     <- API calls: news, trending, papers, OpenRouter
    md.py           <- markdown -> safe HTML for AI answers
    chat.py         <- BlockStream: streaming text -> display blocks
    budget.py       <- request quota (20/min, 1000/day UTC) + model catalog
    crew.py         <- engine: ask/budget/fallback/anti-fabrication + reusable stages
    crew_graph.py   <- 11-node DAG + revise loop
    crew_tools.py   <- tools for the Data Agent (papers/news/trending, no quota cost)
    crew_qc.py      <- deterministic QC scans (0 requests)
    crew_polish.py  <- QC -> polish loop + BibTeX/RIS/LaTeX export
    sandbox.py      <- 3-tier code sandbox (WSL / Docker / subprocess) + AST scan
    storage.py      <- store.json: cache, bookmarks, conversations, quota, runs
    workers.py      <- QThreads for network tasks / crew / polish
    theme.qss       <- Slate theme
  app.ico           <- radar icon (used when packaging the exe)
  .env              <- your keys (do not commit)
  .env.example      <- config template
  requirements.txt
  build_exe.ps1     <- packaging helper
```

## Run

```powershell
cd python-app
python -m pip install -r requirements.txt
python app.py
```

## Features

- **News** (HackerNews + Dev.to): colored source badges, 300 ms debounced search, multi-select, bookmark (☆)
- **Trending**: scrapes `github.com/trending` directly -> 1:1 with the website, with "+N stars" for the period; falls back to the Search API on network errors; repo search box (Enter, filtered by the selected language, ✕ to return to trending)
- **Research papers**: 4 free keyless sources — arXiv (newest), HuggingFace Daily Papers (hot today), Semantic Scholar & OpenAlex (most cited); search by topic + year filter; open PDF from the card; select papers for AI processing
- **Saved**: collection of bookmarked news + papers
- Theme: Slate (neutral charcoal + `#378ADD` accent) — to change colors edit `core/theme.qss` + `SOURCE_COLORS` in `core/ui_main.py`

## AI page

**1. No per-character typing — block-by-block output.**
The network still streams (so you know the AI is alive and can press **Stop**), but display goes through `core/chat.py:BlockStream` — it only releases **completed** blocks (heading / bullet / paragraph / quote / code), each block **added once**, never rewritten. A line with an open `**` waits for the next chunk; after 0.55 s of silence it closes the block so you get feedback. While waiting, a "AI is thinking…" line replaces fake typing.

**2. No more markdown character bugs.**
`core/md.py` builds HTML itself (no external library) on two principles: *render only balanced markers* and *drop stray markers instead of leaking them*. So `**dang` shows as "dang" instead of swallowing the rest of the text; floating `**` / ``` never appear; HTML is always escaped before insertion. The **Copy** button yields cleaned plain text (keeping markers inside code). Prompts also demand standard Markdown, no stray markers, no tables.

**3. History as multiple conversations (ChatGPT-style).**
Left column of the AI page: **+ New Chat**, a search box (diacritic-insensitive, searches message contents too), the conversation list; the `⋯` menu per row has **Rename / Export to .md / Delete**. The open conversation is restored on restart; legacy history (single `ai_history` stream) migrates once into a "Legacy History" conversation.

Also: real multi-turn context (follow-ups carry the actual previous turns), **Stop** button, "stopped / truncated by length" notes with **Retry** / **Continue** buttons, multi-line input (Enter sends · Shift+Enter newline), **length** combo (Fast/Medium/Deep -> `max_tokens`, prevents free models from rambling), model combo on the page, welcome screen with 4 one-click suggestions.

**Hand-off to Labs:** every AI answer has a **→ Labs** button — it carries the question, the last few conversation turns and the selected items (news/repo/paper) to the Labs page as research context. The question is prefilled (never overwrites what you typed), selected papers go straight into the candidate pool and still pass through scoring. Context is saved as `00_chat_context.md` so reopening a run shows where it came from.

## Labs page — automated research & scientific writing on a DAG

Enter a research question -> the crew runs the 11-node graph (`core/crew_graph.py`):

```
Manager (splits the question, builds a JSON roadmap)
 ├─ Literature (papers + review) ─┐
 ├─ Data (news + trending) ───────┤ parallel
 └─ Experiment (writes + runs code) ┘
        │
   Evidence (claim <-> verbatim quote, code-verified)
        │
   Verify (citation verifier, premium only)
        │
   Synthesizer (patterns, gaps, ranked open questions)
        ├─ Critic + Idea (parallel)
        │
   Writer (report) -> Reviewer (Accept / Revise, <=2 rounds)
```

Every LLM call goes through `Crew.ask()` (budget, model fallback, retries, cooldown). Machine-read artifacts have **safe defaults when parsing fails** — broken roadmap -> default roadmap, broken reviewer -> Accept with a warning; a bad JSON line never kills the run. The revise loop is capped at 2 rounds (free models rarely converge; each round costs 2 requests) and **stops early when the reviewer repeats the same request** — a real case: the reviewer demanded "run a real experiment" twice while in read-only mode (an unsatisfiable request), so continuing only burned requests. Raw manager output is kept in `00b_manager_raw.md` for diagnosing parse failures (a real case: model returned perfect JSON with one extra `}` — `extract_json` now scans balanced braces).

All results live in `%LOCALAPPDATA%\AILabs\crew\run-YYYYmmdd-HHMMSS\`
(`roadmap.json`, `01_papers.json`, `02_literature.md`, `02b_data.md`, `03_proposal.md`, `04_experiment.py`, `05_results.json`, `06_analysis.md`, `evidence.json`, `synthesis.md`, `07_review.md`, `ideas.md`, `08_report.md`, `peer_review.json`, `run.json`).

**Task kinds** (combo on the Labs page): `research` keeps the full 11-node DAG with code; `paper` writes along a scientific-paper frame (Abstract → Introduction → Literature Overview → Methodology → Results and Discussion → Limitations → Conclusion → References); `survey` writes a pure survey/analysis (no code, no data node); `forecast` drops the code branch and writes a 5–10 year forecast (Current State → Scenarios → Timeline → Risks & Opportunities → Recommendations → Scope → Sources), every figure marked as an estimate with a banner at the top. Report language follows the question (English question → English paper).

**Experiments checkbox** (default OFF): OFF drops the experiment node entirely — a literature-analysis paper, ~3 requests cheaper, **no sandbox needed**. ON runs the node: AI writes code → AST scan → execute in the sandbox (WSL/Docker/subprocess) → metrics parsed from `KEY: value` / `RESULT_JSON:` lines → `figure.png` copied back to the run folder.

**8 sources + 2-round rerank** (`core/crew_tools.py`, `Crew.stage1_papers`): arXiv, Semantic Scholar, OpenAlex, HF, Crossref, PubMed, Europe PMC, DOAJ (each source isolated; Vietnamese-unfriendly sources use latin keyword variants). Round A (0 requests): cheap code scoring (title keyword match ×3 + recency + venue + log citations), keeps user seeds, caps at `max_papers × 2`. Round B (LLM judge, batches of 12/request): 0–5 score + reason, merged with `scored_keep` + per-source cap (no source may exceed half).

**Free model pool** (`core/budget.py`): 10 models at 0/0 price, **ranked by the Artificial Analysis intelligence index**. Slot 1 everywhere is `minimax/minimax-m3.1-flash:free` (AA **42.4**, released 2026-10-19, 1M ctx / 512k out, supports `reasoning_effort`) — 16 points above the next free model. Then `nvidia/nemotron-3.5-super-vl:free` (26.5, 1M ctx / 131k out, vision), `dots-3-note` (unscored, 460k output), `nvidia/nemotron-3-ultra-550b-a55b:free` (22.9). `cohere/north-mini-code:free` (9.9) stays as the code-tuned fallback behind MiniMax. The app can still scan `GET /api/v1/models` from Settings (only `:free` ids at price 0); dead models removed after live checks: `z-ai/glm-5.2:free` (10/2026), `inclusionai/ling-3.0-flash-sante:free`, `apodex/apodex-1.1-mini:free` (404), `google/gemma-4-*` (repeated 429).

**Show AI thinking** (checkbox on Labs, default OFF): turn on BEFORE running to see a detail card per step (which model, what it thought, what it returned — 3000 chars, full text in artifacts). Turning it on mid-run only shows later steps, and it costs extra tokens per request.

**PDF export** (button next to "Export Report .md"): Markdown → HTML (the `markdown` lib is bundled) → printed via PySide6 QPrinter, nothing extra to install. Layout follows an arXiv preprint: **Times New Roman 10.5pt**, 1.45 line height, 25 mm margins, justified body, centred title, abstract between two rules with a centred heading and 7% indents, bordered tables. The pipeline's operator banners ("REPORT HAS NO EXPERIMENTAL METRICS.", "THIN EVIDENCE BASE.") are stripped from the PDF and stay only in the .md — a printed paper should not carry them. **Headless safety net**: Qt's `offscreen` QPA (used by the demo script and tests) ships with **zero system fonts**, which would otherwise cause every glyph to render as a filled rectangle — the "black box" PDF. `core.ui_main._ensure_pdf_fonts` scans a cross-platform TTF list (Arial/Segoe/Calibri on Windows, DejaVu/Liberation on Linux, Arial/Helvetica on macOS), loads whatever it finds via `QFontDatabase.addApplicationFont`, and sets it as the default font before printing. No-op on a real desktop, so existing setups are unchanged.

**Quick model test** (Settings): type any model id → sends 1 test request, reports ALIVE/dead + ms. Chat models use `probe_model`; decision models (400 decisions) fall back to `probe_decisions` (endpoint `/api/alpha/decisions`). Measured: `respan/span-01-lite:free` and `inception/mercury-decide:free` are ALIVE at cost 0 (alpha endpoint, not in public `/models`).

**Foreign-character guard** (real case: model wrote `làm剧剧本 chệch hướng`): `harden_report` scans CJK (U+3400–U+9FFF + Compat), replaces with `[lỗi font]`, the reviewer sees the flag and must return Revise + rewrite (max 2 rounds); if markers remain after revise, the report keeps a red banner instead of staying silent.

**Self-expanding when thin** (`Crew.stage1_papers`): if fewer than 1/3 of the pool survive, one supplementary round runs (`systematic review` / `recent advances`, 4 per source), prefilter + separate judge for the new items (global indices so papers match), merged at final selection; results in `01b_pool.json` (`expand_queries` key).

**Deep mode** (checkbox on Labs, default OFF): 18 per source (pool ~150 after dedupe) + triage with `inception/mercury-decide:free` before the judge round. Triage: one 0–5 score per paper, batched 25 questions/request (~1.5 s), keeps score ≥ 1.0 (mercury scale is compressed), top 40 to the judge. Costs ~4–6 extra requests/run. If triage fails, the judge runs straight on the prefilter (never crashes the run).

**Code-level citation gate, 0 requests** (`coverage_gaps`): a citation `[n]` beyond the catalogue is fabricated → the reviewer automatically gets a must_fix; a paper never cited → the reviewer must ask (cite it or say why it is kept).

**Quota management** (`core/budget.py`) — the most carefully built part:

- Waits instead of hitting 429: **18 requests/minute** (2 below OpenRouter's 20 ceiling).
- **UTC-day cap**: 1000 requests; the crew may only use `1000 − 60` (the rest is reserved for normal chat, so you never run out mid-question). Quota **resets at 0:00 UTC = 7:00 Vietnam time**.
- Counts **persist in store.json** by UTC day; reopening the app does not reset them; a failed write shows red instead of being swallowed.
- **Refresh quota** button reads the real number from `GET /api/v1/key` and takes the **larger** value (the key may have been used elsewhere).
- Breakdown by model / stage / role shown at the top of the page.

**Models** (`budget.FREE_MODELS` / `budget.ROLE_MODELS`) — ranked by **measurement**, not intuition: 9 `:free` models, every role has ≥2 fallbacks because free models often return `429 temporarily rate-limited upstream`. The ranking rule (2026-10-18): slot 1 = highest AA intelligence index among `:free` models; **slot 2 = dots-3-note in every chain that also offers nemotron-3-ultra** (user decision: 460k output + 7/7 stability beat ultra's 22.9 in this app); the rest follow by score.

| AA score | model | why it is where it is |
|---|---|---|
| **42.4** | `minimax/minimax-m3.1-flash:free` | **highest free score** (2026-10-19); 1M ctx / 512k out; reasons even at effort=none; slot 1 everywhere |
| 26.5 | `nvidia/nemotron-3.5-super-vl:free` | 1M ctx / 131k out; slot 2 of every chain |
| — | `dots-studio/dots-3-note-preview:free` | **no AA score** (704 AA rows, 0 matches; no OpenRouter benchmark row). Vendor's IMO 42/42 came from an internal branch + harness, not this checkpoint; community tests report broken coding and infinite output loops. **Slot 2 by user decision** — above nemotron-3-ultra — for its 460k output and 7/7 stability. |
| 22.9 | `nvidia/nemotron-3-ultra-550b-a55b:free` | 550B-A55B MoE, 1M ctx; slot 3 |
| 12.9 | `nvidia/nemotron-3.5-lightning:free` | 1M ctx; live probe 2026-10-18: alive but 25.7s cold (super-vl 1.4s) → fallback, not the fast path |
| 9.9 | `cohere/north-mini-code:free` | code-specialized, 4/4 real code turns — slot 1 for coder/runner |
| 8.4 | `liquid/lfm-2.5-2.6b:free` | only 8,192 output tokens — short work only |
| — | `xingchen-agi/xing4.0-29b-a4b:free` | 235k output — long-writing fallback |
| — | `poolside/laguna-s-2.1`, `laguna-xs-2.1` | code backups |

- **Excluded**: `stealth/space-bunny-alpha`, `thinkingmachines/inkling:free` + `inkling-small` (AA 25.7 — the 2nd highest free score — but OpenRouter returns 403 for every ordinary call: "only available on agentic harnesses"), `nvidia/nemotron-3.5-content-safety` (classifier), `z-ai/glm-5.2:free` (dead 2026-10-07), `google/gemma-4-*` (429).

**Literature quality** — measurement shows this is the most fragile area: a real run once kept 2/14 candidates, including an off-topic medical paper, then wrote a 20k-character report as if the evidence were sufficient. Fixed:

- Search all 4 Papers-page sources (`crew_tools.tool_search_papers`), each with its own role: **arXiv** (newest by topic) + **Semantic Scholar** (filter by citations) + **OpenAlex** (good with long natural questions; abstracts rebuilt from `abstract_inverted_index`) + **HF Papers search** (keyword search with community upvotes). Each source fails independently; dedupe by arXiv id (version suffix stripped), DOI and normalized title.
- arXiv is **spaced ≥2 s** between calls + 1 retry (per arXiv's request).
- Queries are **extracted from the question** (`crew.keyword_query`): drops stopwords/boilerplate, keeps technical terms and numbers. `Research the evolution from GPT-1 to GPT-5 and open-source LLMs.` → `evolution GPT-1 GPT-5 open-source llms`.
- Removed the "keep at least 1 paper" constraint — it forced off-topic papers; the fallback (newest + most cited) handles it better.
- The filter moved to `dots-3-note-preview` (not the weakest model) — it is the quality gate of the whole run.
- **0–5 scoring instead of binary keep/drop** (`crew.scored_keep`): keep score ≥3, fill up to the floor of 3 with the highest-scored leftovers (marked `below_bar`), never exceed `max_papers`. Raw model output in `01c_filter_raw.md`.
- **Thin-base warning**: fewer than 1/3 of candidates kept → warning at the top of the report, written to `08b_warnings.txt`. Raw candidate pool (with per-paper source) in `01b_pool.json`.

Result after the fix, same topic: **12 candidates → 6 relevant papers kept** (instead of 2, one off-topic), run **201 s / 7 requests** (previously 336 s).

**Runnable experiments** — a run died on `import pandas` because setup lacked pandas. Three locks: (1) `sandbox.WSL_PKGS` includes numpy/scipy/sklearn/pandas/matplotlib and the setup button installs exactly that list; (2) the scanner blocks imports not installed (torch/gymnasium/transformers...); (3) the coder prompt + critic checklist are constrained to the allowlist. Code crashes trigger the **self-healing loop** (`core/crew_repair.py`, AutoResearchClaw-style stage 13): run → classify the failure → ask the coder model to patch → AST re-scan → rerun, up to **3 attempts**. Each attempt is logged in `05_results.json` (`attempts`, `repaired`, `repair_history`) and every patch is saved as `04b_fix_N.py`; the final fixed code replaces `04_experiment.py` and is mirrored to `04b_fixed.md`. Deliberately **not retried**: `blocked` code (AST scan refusal), `missing_module` (the sandbox has no network, so pip cannot fix it — the package name is reported instead), and `timeout` (a timeout usually means an algorithmic problem; rerunning costs the full timeout again).

**Token budget** — not a fixed number, because the same "critic" role has very different prompts:

- `want = role threshold + estimated prompt tokens`, capped by each model's `max_out`.
- `budget.TokenMemory` remembers actual tokens per (model, role) pair, adds a 15% margin → next run avoids losing a request + half a minute to a truncation retry. Stored in `store.json`.
- One retry ×1.8 on `finish_reason=length` is kept; truncated twice → return the result with a `⚠ truncated` note instead of looping forever.

**Max mode** (checkbox on Labs, default OFF): every role runs `reasoning.effort=high` with maximum budget (default 32k tokens/step, capped by each model's `max_out`) and returns reasoning so you can **measure** how much the model thinks. On `:free` models tokens are free — only requests are capped — so the real constraint is **time** (524k tokens at ~40 tok/s is hours), hence a per-step minute cap.

Measured (same topic, only the mode differs):

| | normal | max |
|---|---|---|
| time | 202 s | 568 s (2.8×) |
| requests | 7 | 7 (same) |
| tokens | 57,705 | 112,211 (1.9×) |
| literature review | 14.6 kB | 21.9 kB |
| final report | 6.4 kB | 13.3 kB |
| **critic self-score** | **14/20** | **13/20** |

So **doubling the computation did not improve quality** (critic score slightly lower, fewer papers kept) — only more time and longer text. Enable it to see what "max" does, not for daily runs. Note: n=1 per mode, so read it as a trend, not a statistical conclusion.

**Scientific report standard** — a 9-section template (Abstract / Introduction / Related Work / Methodology / Experiments / Results / Discussion / Limitations / Conclusion + References) is **defined once** (`crew.REPORT_SECTIONS`): the writer prompt and `harden_report` matcher use the same source, so renaming/numbering sections never breaks the anti-fabrication rule (a real bug: prompt said "## 4. Results" while the template said "## 5"). Experiment code must draw `figure.png` when comparing numbers (copied back from the jail, embedded in the report); the reviewer scores 0–100, **below 70 gets a "below publication standard" banner** at the top. Each run also writes `REPRODUCE.md` (question, run command, environment, numbers) so anyone holding the run folder can reproduce it.

The first real run produced a report with a table `nDCG@10 68.1 → 72.3, p<0.01` while the experiment **had not run**, plus a fabricated reference (`arXiv:2310.12345`). The second run exposed more: the model hid fake numbers in a `### 4.2 ... Results` subsection (the `##` matcher missed `###`) and wrote "the results confirmed the hypothesis" in Discussion/Conclusion while stdout had only one ERROR line. So when there are no real numbers:
- replace both the **Abstract** and the **Results** section, **every `###...results` subsection**, and the whole **Discussion** section (no numbers → no discussion of findings);
- keep the **Conclusion** frame + the "next steps" part, replace the rest;
- **References** → replaced with the actually retrieved papers (real URLs).

**Running AI-written code: OFF by default.** Enabling requires ticking the Experiments checkbox. The code runs in a 3-tier sandbox (`core/sandbox.py`), auto-selected per machine:

| tier | isolation | when used |
|---|---|---|
| `wsl` | separate Linux user + venv + **network cut** (`unshare -n`) + dropped privileges (`setpriv`) + timeout | WSL available; needs one-time setup (user `crewjail` + venv + numpy/scipy/scikit-learn/pandas/matplotlib + **per-package verification**) |
| `docker` | `--network none --read-only`, 1 GB RAM, 2 CPUs | used automatically when `docker info` works |
| `subprocess` | `-I` process, own cwd, minimal env, timeout | always available; **weakest — does not block network/system files** |

Whatever the tier, code first passes an **AST scan** (`sandbox.scan_code`): blocks network imports (`socket/urllib/requests/http…`), process spawning (`subprocess/os.system`), absolute paths or `..`, dynamic `__import__`/`eval` — and blocks **imports not installed in the sandbox** (e.g. `torch`, `gymnasium`). Violations are blocked, not run. The coder prompt and critic checklist are constrained to the same allowlist.

**Known limits, stated plainly:** the WSL tier cannot block *reading* world-readable host files (e.g. `/mnt/c/...`) — netns only cuts the network. The AST scan blocking absolute paths/`..` is the compensating layer for exactly that hole; enough for normal experiment code, not for real malware.

## Deep reports (2026-10-19)

A single writer call caps out around 5k words and truncates mid-section (every experiment run showed a cut "Methodology"). Tick **Deep report (~9k words)** on the Labs page and the writer switches to a three-stage flow (`core/crew_deep.py`):

1. **Outline** (1 request) — title, thesis, per-section goal, word budget, and which papers `[n]` each section must cite. If the model returns junk, a static frame with the same budgets is used.
2. **One call per section** (8 requests) — each section gets its own prompt: its goal, the paper list, excerpts of its cited papers, the plan and the evidence. Target 900–2,200 words per section, `want_tokens` scaled to the target. Truncation is now local to one section instead of silently cutting the report.
3. **Assembly** (0 requests) — sections joined in order; `5. Results` and `References` are written by code (metrics only if the experiment actually ran; references from the retrieved list). `harden_report` still runs, so no fabricated numbers survive.

Context safety: `fit_context` used to cut the **tail** of an oversized prompt — which is where the paper list sits, so the model could cite papers it could not see. It now keeps head **and** tail with an explicit "middle cut" marker. The reviewer window is 120k chars (a 9k-word report is ~60–70k) so References are visible during review.

Cost: ~11 extra requests, ~2× tokens. It needs a model with a large output limit — MiniMax M3.1 Flash has 512k; `lfm-2.5` (8k) cannot do it.

## Skills (`python-app/skills/`)

The writer and reviewer prompts load reusable guidance from `python-app/skills/` — the same `SKILL.md` folder layout as the public GitHub "agent skills" repos, so a folder can be copied in as-is (no conversion step):

```
skills/paper-writing/SKILL.md     <- structure, abstract shape, paragraph rhythm
skills/deslop-writing/SKILL.md    <- AI-writing tells (adapted, MIT)
skills/citation-hygiene/SKILL.md  <- citation existence/support checks (adapted, MIT)
skills/my-tips.md                 <- a flat file also works
```

`core/skills.py` discovers them, caps each block (3,000 chars per skill, 9,000 total) and injects them **per prompt**: the writer gets `paper-writing` + `deslop-writing`, the reviewer gets `citation-hygiene` — dumping every skill into both prompts dilutes each and burns context. The crew's hard rules (no fabricated data, citations only from the retrieved list, one language) always win; `crew_skills = false` disables the block without deleting files. Only local files are read — nothing is downloaded at run time. Review a skill before adding it: it is text that reaches an LLM.

**Surveyed GitHub skills (2026-10-18), and why only two were installed:**

| repo | stars | what it is | fit |
|---|---|---|---|
| `stephenturner/skill-deslop` | 419 | remove AI-writing tells from prose | **installed** as `deslop-writing` (MIT) |
| `Boom5426/Nature-Paper-Skills` | 595 | citation verifier, claim→source checks, anti-defensive writing | **installed** `citation-hygiene` from its `citation-verifier` (MIT); the 26 KB `anti-defensive-writing` exceeds the cap |
| `zLanqing/codex-claude-academic-skills` | 5,034 | literature review + paper writing + scientific toolkit | partial — Chinese-first default and tool deps (`parallel-cli`, gget) conflict with an English, tool-free prompt |
| `Weizhena/Deep-Research-skills` | 2,377 | deep-research orchestration with human-in-the-loop | conflicts with the crew's own DAG |
| `199-biotechnologies/claude-deep-research-skill` | 1,190 | 8-phase research pipeline with source credibility | needs web-search tools the crew does not have |
| `917Dhj/DeepPaperNote` | 1,217 | deep-read one paper into notes | candidate for the `deep_reader` role later |
| `anthropics/skills` | 181,899 | official docx/pdf/pptx/design skills | not research prose; the app has its own PDF path |
| `obra/superpowers` | 301,454 | software-development methodology framework | not research writing |

The writer's Abstract is **one prose paragraph** (150–220 words, no bullets) in both the prompt and the post-hoc hardening path — the old bullet template ("- Question: …", "- Experiments HAVE NO METRICS") printed as a checklist in the PDF.

## Benchmarks page (2026-10-18)

Two providers that do **not** overlap (`core/bench_data.py`, measured 2026-10-18):

| provider | endpoint | what only it knows |
|---|---|---|
| **Artificial Analysis** | `/api/v2/data/llms/models` (free key, Settings) | models **nobody sells yet**: 268 of 694 scored rows have an intelligence index but *no pricing* — the "announced, not released" set |
| **OpenRouter** | `/api/v1/datasets/rankings-daily` (existing key) | real traffic and real `:free` usage; `/benchmarks` returns **zero** `:free` rows, so the page is built from the daily rankings instead |

**One tab per provider** (same style as the Labs page's Progress/Report/Artifacts) — side-by-side panels squeezed 694 rows + a chart into half a window each: unreadable.

**The chart covers every model, loaded in chunks.** Each tab is one scroll flow: bar-chart images appended 40 bars at a time as you scroll near the bottom (infinite chart). A single figure with ~700 bars would be a ~22,000px pixmap — slow to render, heavy to hold, and Qt clips it anyway. Every chunk shares one x-range (the global max), so bars stay comparable across chunks. The label height is pinned to the rendered pixmap and the figure width follows the visible panel (debounced redraw after show/resize): with only a minimum height the layout squeezed the chart to 240px and cropped the bars. Models AA never scored cannot be bars — they are listed as compact "not evaluated" text rows after the last chunk (never a fake 0).

- **AA tab** — every scored model (~700), best first, charted end to end.
- **OpenRouter tab** — only `:free` models: the app's own free models first (scored by AA), then every other free model the daily rankings saw, with real weekly traffic in the tooltip. The paid `/benchmarks` leaderboard is deliberately not shown: the app only runs free models.

The old **New models** tab (AA "announced" cards + HN search articles) was removed on request; its data helpers went with it. Window default is 1920×1080 and starts maximized.

**Rendering rule (learned the hard way):** the page fetches in a worker thread but **paints on the GUI thread**. When `show_rows()` ran inside the worker, the labels were built off-thread, the scroll body's layout never activated — every row collapsed onto the first and the scrollbar stayed at 0, so the list could not be scrolled no matter how many models it held.

Attribution is carried through: AA requires it, OpenRouter's data is CC BY 4.0.

## HITL gates (2026-10-17)

Tick **Pause at gates** on the Labs page (default OFF) to review before the pipeline spends more requests:

| Gate | Fires after | You see |
|---|---|---|
| Literature screening | the 8-source search + rerank | papers kept, sources, years, warnings, requests spent so far |
| Plan & synthesis | critic + idea (before the writer) | roadmap title, synthesis size, critic verdict and must_fix |
| Quality gate | reviewer + revise loop | score, verdict, warnings |

**Approve & continue** resumes; **Stop here** ends the run with status `rejected` — artifacts produced so far
(`01_papers.json`, literature, synthesis, …) are kept, and the writer never runs. Unattended runs
auto-approve after 15 minutes. Implementation: `crew_graph._run_gate` → `CrewWorker._gate_cb`
(threading handshake) → `MainWindow._on_gate`.

## Statistics & charts (2026-10-17)

When the experiment runs, `core/crew_stats.py` turns its printed metrics into a statistical summary
(no LLM calls):

- accepts scalars, lists of runs, or `{"mean","std","n"}` dicts — e.g. `ACC: 0.81` or
  `RESULT_JSON: {"metrics": {"ACC": {"mean": 0.81, "std": 0.02, "n": 5}}}`
- computes **mean ± 95% CI** (normal approximation, `1.96·std/√n`), writes `05b_stats.md`
- draws `stats.png` — a bar chart with error bars (matplotlib is optional; without it the table still works)
- the Results section is replaced with that table + the figure, so prose can no longer invent numbers
- **unverified-number guard**: decimal/percent values in the draft that do not match any measured
  metric are listed in the Results section and reported as a warning

## Citation audit (2026-10-17)

`core/crew_citations.py` verifies every reference through four layers, strongest first:

| Layer | Check |
|---|---|
| 1 | arXiv id exists (`services.arxiv_lookup`) + title similarity |
| 2 | DOI resolves via Crossref |
| 3 | Title matches Semantic Scholar (>=0.85 similarity) |
| 4 | Paper carries a real URL from one of the 8 search sources |

Unverified **and uncited** references are removed from the References section; cited-but-unverified ones
stay (removing them would break `[n]` numbering) and are listed as a warning. Outputs:
`08_citation_audit.md` / `.json`.

## Conference LaTeX templates (2026-10-17)

The `LaTeX` combo next to **QC & Polish** picks the preamble: **plain / NeurIPS / ICLR / ICML**.
Only standard packages are used so the file always compiles; add the official venue `.sty` for exact styling.
A word-count guard flags papers outside 2,500-9,000 words, and an anti-slop scan reports repeated
boilerplate phrases and near-duplicate sentences (`09_slop.txt`).

## Cross-run learning (2026-10-17)

`core/crew_lessons.py` distils warnings, errors and failed steps from every run into
`%LOCALAPPDATA%\AILabs\lessons.json` (deduped, counted, capped at 50). The top 5 are injected into
the manager prompt and the top 3 into the critic prompt of later runs - so the same mistake is not
repeated. Zero requests; a failed run still teaches the next one.

## Benchmark harness (2026-10-17)

`experiments/bench/` ships 10 topics and a scoring rubric (`core/crew_bench.py`, 0-100:
completed 15 · reviewer 30 · citation coverage 15 · verification 15 · QC 10 · metrics 10 · length 5).

```bash
python experiments/bench/run_bench.py --mock            # offline plumbing check
python experiments/bench/run_bench.py --live --limit 2  # real runs (costs requests)
```

Results land in `experiments/bench/results/` as JSON + a markdown table.

## QC & Polish (2026-10-17)

Button on the Labs page, runs on an existing run folder:

1. **Deterministic scans** (`core/crew_qc.py`, 0 requests): number precision, unit spelling, terminology consistency, claim drift, citation range, spelling, markdown formatting, reference mismatch.
2. **Crossref reference check**: only cited papers with a DOI are looked up; 429/timeout → "unverified" (never "match").
3. **Controlled polish**: the model fixes only flagged blocks between `@@@BLOCK n` markers; a malformed reply keeps the previous version; `harden_report` re-runs after every round; a polish round that introduces an out-of-range citation is reverted.
4. **Stop rules**: max 5 rounds, stop when findings repeat, stop when issues do not decrease ≥30%.
5. **Exports**: `09_bibliography.bib`, `09_bibliography.ris`, `09_paper.tex` (compilable LaTeX article with `\cite` + figure), `08_qc.json`, `08_refcheck.md`, `08_refreshed` report in `08_report_polished.md`.

`08_report.md` is **never overwritten** — the original stays for comparison.

## Regression tests

```powershell
cd python-app
python tests/test_core.py
```

169 tests run offscreen (network + storage fully stubbed, never touches the real store.json). Groups: markdown (stray markers/escape/code), block streaming, chat (no partial blocks, stop, errors, retry), history (create/rename/export/delete/search/restore/migrate), **quota** (daily cap, per-minute cap, chat reserve, server reconciliation, failed store write must report, per-model context/output limits), **crew** (full 4-stage run, JSON/code extraction, type-mismatched JSON normalization, fabricated number/citation blocking, stop, quota exhaustion, model failover), **QC & polish** (BibTeX/RIS/LaTeX, 0-request clean path, original never overwritten), **HITL gates** (order, reject keeps artifacts, UI panel), **self-healing** (failure classification, patch+rerun, no retry on missing packages), **statistics** (metric shapes, 95% CI, table, chart, unverified-number guard), **citation audit** (4 layers, strip uncited), **templates/anti-slop**, **lessons** (dedup/injection), **benchmark scoring**, edge-case data, SSE, stream scrolling.
Live-network version: `RUN_LIVE=1 python tests/test_core.py`.

## AI configuration

**Settings** in the left sidebar → paste your key from https://openrouter.ai/keys → Save.
Default model: `cohere/north-mini-code:free` (switch quickly with the combo on the AI page).

## Packaging the .exe

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --icon app.ico --add-data "core/theme.qss;core" --name "AI Labs" app.py
```

`--add-data` is mandatory: without it the exe lacks `theme.qss` → white window.

Local data: `%LOCALAPPDATA%\AILabs\store.json`.

**Cache note**: `store.json` is shared by every AI Labs build on the machine. This build uses its own cache prefixes (`news_`, `trend_v4_`, `papers_v2_`) and every read is type-coerced — if you build another variant, use your own cache prefix to avoid schema conflicts.

**Chat history**: stored in `chats` in `store.json` — up to 60 conversations × 80 turns, each turn capped at 120,000 characters (`MAX_CHATS` / `MAX_CHAT_MSGS` / `MAX_MSG_CHARS` in `core/storage.py`). Deleting `store.json` wipes chat history, cache and bookmarks.
