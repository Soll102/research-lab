# Research Lab — PySide6 edition (lightweight, single user)

[Product overview](../README.md) · [LabsPaperBench](benchmarks/labs/README.md)

Desktop app: tech news collection + GitHub trending + OpenRouter AI chat + a semi-autonomous research/paper pipeline.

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
    crew_graph.py   <- dependency-enforced 13-node research DAG + revise loop
    crew_literature.py <- targeted search plan, source screening and citation map
    crew_manuscript.py <- research story and section comparison briefs
    crew_protocol.py <- final research protocol, role contracts and draft readiness
    crew_tools.py   <- tools for the Data Agent (papers/news/trending, no quota cost)
    crew_qc.py      <- deterministic QC scans (0 requests)
    crew_polish.py  <- QC -> polish loop + BibTeX/RIS/LaTeX export
    sandbox.py      <- 3-tier code sandbox (WSL / Docker / subprocess) + AST scan
    storage.py      <- store.json: cache, bookmarks, conversations, quota, runs
    workers.py      <- QThreads for network tasks / crew / polish
    theme.qss       <- Slate theme with bundled IBM Plex typography
    ui_icons.py     <- antialiased Lucide SVG icons
    token_hud.py    <- lightweight native usage chart
  app.ico           <- app icon (used when packaging the exe)
  .env              <- your keys (do not commit)
  .env.example      <- config template
  requirements.txt
  build_exe.ps1     <- packaging helper
```

## Find papers for a saved project

Open **Idea → Find papers** or **Research plan → Find papers**. Edit the suggested
keywords and select OpenAlex, Crossref or both. **Approve & search** sends only
the displayed queries. The search uses no model calls and makes up to six GET
requests, with a 90-second processing budget. It ranks up to ten papers by
keyword overlap and stops early when a round fills the list.

**Stop** and **Resume remaining** preserve completed work. Open the same project
and question to see its last search in `.labs-search/`. **Search log** shows
attempted steps. A new search replaces that history after confirmation.

Check the records to keep, then choose **Add to Materials → Save materials**.
The selection uses one reference slot. Validate and review sharing separately.
Records marked **Metadata only** provide bibliographic information.

## Run

### Model access policy

Every chat, research, retry and judge request requires an exact `:free` model ID
in the validated application catalog. Aliases, paid base slugs, suffix rewriting,
unknown IDs, unsupported vision requests and MiniMax models are rejected before
HTTP dispatch. Chat and decisions requests use their fixed HTTPS OpenRouter
endpoints, refuse redirects and include zero price caps for prompt, completion,
request and image routing. Catalog discovery rejects unknown, malformed, negative
or nonzero prices. If the decisions model is outside this catalog, screening
falls back to the normal catalog-governed pipeline.

Python callers may attach `core.run_budget.RunBudget` with
`Crew(..., production_budget=ledger)` for a persistent production token/request
cap. Each POST, including internal retries, reserves a conservative serialized
UTF-8 prompt allowance plus output tokens. Explicit provider usage settles that
allowance; missing usage and cancelled or timed-out requests remain unknown and
retain the allowance. Reasoning is a subset of completion tokens. A restored
checkpoint keeps all consumption and caps. The existing daily provider quota
still applies; ordinary runs without a ledger retain their existing defaults.

```powershell
cd python-app
python -m pip install -r requirements.txt
python app.py
```

`app.py` starts the normal desktop. It includes **Leaderboard** and the native
**Writing evaluation** quality view, but it does not register the Labs benchmark
panel. The development launcher adds that panel while keeping the same native
pages:

```powershell
python benchmarks/desktop.py
```

With the development launcher, open **Labs → Advanced tools → Benchmark**.
Both launchers keep provider access subject to the same application policy.

## Features

### Free model catalog, My pool, and Labs roles

**Settings → Free model catalog** has two lists:

- **Catalog** shows advertised zero-priced OpenRouter text models. **Scan free catalog**
  reads public metadata only. It does not use an API key, send prompts, spend
  inference quota, change your chat selection, or add anything to **My pool**.
  Automatic refresh does the same read, normally every six hours, while the app
  is open. An error retains the last saved catalog and pool.
- **My pool** contains only explicitly selected IDs and valid migrated preferences.
  Select a Catalog row and choose **Add selected**. **Disable** retains a member
  without routing to it. **Remove from pool** removes membership; a past member
  can be added again if still listed. A retired model remains visible here until
  you remove it, but cannot run.

To use a newly added model, keep it enabled and choose **Test compatibility**.
This explicit action sends one fixed test to OpenRouter using the saved key and
may use one request. No workspace content is sent. A compatible enabled model
can be selected with **Use for chat** or assigned to a role under **Labs → Advanced tools → Models and roles**. Role changes apply to subsequent runs.
There is no automatic verification on discovery, no enrollment by a scan, and
no fallback to a paid model. If no runnable models are available, configure
the pool before starting a new OpenRouter task.

### Semi-autonomous research

Labs uses the approved **light-only v1 interface**. Setup offers two jobs:
**Research a topic** (discover and synthesize sources) and **Write from results**
(write from existing results). Attach text files directly; existing-result jobs
use **Materials** to validate observations and their sharing permissions first.
The collapsed **Limits** section contains only the manuscript target and model
request cap, initially 3,000 words and 80 requests. The native pipeline enables
section writing, evidence checks and checkpoints automatically. A new desktop run
also has internal limits of 1,000,000 tokens, 180 seconds per model step and
20 minutes of active workflow time; human review time is excluded.

Agents execute between four required human reviews:

| Review | What you approve | Work that waits |
|---|---|---|
| Research direction | Original question, manager's scope, constraints and request cap | Source discovery |
| Literature screening | Selected sources and their available evidence | Evidence analysis and synthesis |
| Plan & synthesis | Reviewed method, baseline, metrics and success criteria | Code generation, experiments and writing |
| Final draft review | Manuscript, review findings and unresolved limitations | Completing the run |

The pending review panel shows usage, the current request cap and experiment
permission. **Artifacts** contains the full initial plan, selected sources, method
and review findings; **Report** displays the draft at the final review. Use
**Approve & continue** to proceed or **Stop here** to reject that milestone.
Scientific readiness checks still determine whether the output needs more review.

Each decision is recorded in `human_decisions.json` with its stage, timestamp and
a hash of the reviewed content. Required reviews checkpoint progress even when
Long run and web discovery are off. Missing callbacks or unanswered reviews leave
the run awaiting approval; silence never approves a decision. After 15 minutes
the desktop releases the worker; use **Runs → Resume** to review later. Completed
nodes are reused. A changed draft or method requires a new approval.

The desktop no longer exposes a switch to bypass these reviews for new runs.
Resume retains the saved question, mode, budgets, timeouts and review requirements;
new Setup values do not silently change old runs. Code execution still requires
current explicit permission. Agents do not increase budgets automatically.
Independent discovery peers finish before a review opens.

The progress view shows a yellow spinner to the left of the active agent stage,
a fresh green background when that stage finishes, and a red background on error.
Waiting for approval or stopping halts the spinner. Labels accompany all colors;
completed processing and scientific draft readiness remain separate. Windows'
animation preference, `reduce_motion`, and `AI_LABS_REDUCE_MOTION=1` disable motion.

Model roles, benchmarks, adapted writing engines and authoring are under **Tools**.
Experiments start as separate projects from method review or the experiment tools;
choosing a writing job never grants code execution permission.

Python and frozen benchmark callers retain automatic execution unless they pass
`Crew(..., semi_autonomous=True, gate=review_callback)`. The callback receives
`(stage, payload)` and must return an explicit `True` or `False`. Without a
callback, a semi-autonomous run saves an `awaiting_approval` result; resume it with
`crew_state.resume(run_dir, api_key, gate=review_callback)`. An existing callback
without `semi_autonomous=True` retains the three legacy review points.

### Targeted discovery and manuscript writing

**Research a topic** enables agent-directed web discovery. Its controller
observes search results and retrieved text, chooses another tool, and repeats
until it judges coverage sufficient or reaches a collection limit. It can search
the public web, query academic indexes, read arbitrary public URLs and PDFs,
follow references, and collect CSV/TSV/JSON/JSONL/text inputs. Source sites are
discovered dynamically; there is no source-domain allow-list.

The workflow is:

```text
Question → research plan → HUMAN REVIEW → search/read/collect → inspect gaps ↺
        → source screening → HUMAN REVIEW → evidence + verification
        → synthesis + method review → HUMAN REVIEW → optional sandboxed experiment
        → writing → review + bounded revision → HUMAN REVIEW
```

Tools run sequentially. Eco allows 10 actions, 6 page attempts, 4 searches and
180 seconds of discovery; Balanced allows 20/12/8/360; Premium allows
32/20/12/600. These are upper bounds, not collection targets. HTTP requests also
have per-run limits. Model calls use the existing request/token quotas and the
remaining discovery deadline. Unresolved coverage gaps remain in readiness.

The agent uses seven small tools. Tool calls perform no inference themselves:

| Tool | Agent arguments | Result |
|---|---|---|
| `search_web` | `query`; optional `offset`, `limit` | Search links, snippets, reusable refs and a continuation cursor |
| `search_papers` | `query`; optional `sources`, `year_from`, `year_to`, `offset`, `limit` | Titles, refs, dates, text scope and exact abstract excerpts; cached pagination |
| `search_sources` | Optional `query`, `offset`, `limit` | Local lexical search across all stored sources; empty query lists them; no HTTP |
| `read_url` | `ref` or `url`; optional `focus`, `offset`, `max_chars` | Relevant passages or the next text page, with exact character offsets |
| `find_in_page` | `ref` or `url`, literal `query`; optional `offset`, `limit` | Matching passages from cached text; no network |
| `follow_links` | `ref` or `url`; optional `query`, `offset`, `limit` | Filtered, paginated cached links; no target fetch |
| `collect_data` | `ref` or `url` | `collected=true`, frozen file path and bounded profile/preview for complete data files; HTML/PDF returns an explained failure |

Refs such as `u1` avoid repeating long URLs. Reads default to 1,200 characters
and are capped at 3,000. `focus` retrieves passages from anywhere in the stored
text; `next_offset` lets the agent continue reading. Offsets refer to extracted
source text. Complete sources and data stay on disk. Searches and page fetches,
including failed fetches, are cached within the run and reused after Resume.
Different read selectors share the same downloaded page.
Redirected reads keep the original paper ID and ref when enriching an API abstract,
so an HTTP-to-HTTPS redirect does not create a second citation identity.

Tool results are capped at 6,000 UTF-8 bytes; the entire discovery observation
is capped at 18,000 UTF-8 bytes. Context includes source counts, a small source
inventory, relevant unread links and recent tool results. It avoids replaying
complete source bodies and nested action receipts. Truncation is explicit and
excerpts retain their exact offsets. Compression uses deterministic extraction,
without extra summarization calls; token counts still depend on the model.

Other agent adapters can call the same tools directly without invoking the
discovery planner. Reuse one session and the same plan when reopening it:

```python
from core.crew_autonomous import Discovery

tools = Discovery(crew, roadmap={}, plan={"queries": []})
catalog = tools.list_tools()  # JSON function schemas; no network/model request
papers = tools.call_tool({"tool": "search_papers", "query": "urban warming observations",
                          "sources": ["openalex"], "year_from": 2020, "limit": 3})
saved = tools.call_tool({"tool": "search_sources", "query": "counterevidence limitations"})
hits = tools.call_tool({"tool": "search_web", "query": "urban warming observations"})
if hits.get("results"):
    page = tools.call_tool({"tool": "read_url", "ref": hits["results"][0]["ref"],
                            "focus": "measurements limitations"})
    matches = tools.call_tool({"tool": "find_in_page", "ref": page["source"]["ref"],
                               "query": "temperature"}) if page.get("source") else page
```

`call_tool` validates arguments, enforces the same action/page/query budgets and
checkpoints every completed action. It returns structured errors for unsupported
arguments, unknown refs, unavailable pages and exhausted collection limits.
Stop and deadline exceptions still propagate to the caller.

`list_tools()` returns function names, descriptions and JSON parameter schemas.
Invalid adapter calls include a message and the relevant argument/provider names;
they consume no action or search allowance. Planner observations also show feedback
when unsupported fields were ignored. Literal `find_in_page` queries preserve
spaces and line breaks. Local tools still count toward the action limit.

`sources` accepts `arxiv`, `semantic`, `openalex`, `hf`, `crossref`, `pubmed`,
`europepmc` and `doaj`; omitting it searches all eight. Inclusive year filters apply
to results from every provider. Explicit year filters exclude unknown publication
years, with exclusion counts in the receipt. Cards with `chars=0` are metadata
only and stay outside the evidence pool until source text is retrieved.

Repeat the same search/filters with `offset=next_offset` to read another cached
page; pagination does not spend another query or HTTP request. Result-size trimming
retains a cursor for omitted cards. Cache keys distinguish year/provider filters.
All academic API GETs, retries and redirects now use the discovery HTTP/time limits,
alongside page retrieval and web search. Search-provider failures remain visible.
Explicit `site:` and `-site:` scopes are also checked against returned URL hosts
and paths, so a backend that ignores the query cannot return unrelated domains.
This query-specific filter does not restrict other runs or impose a global
source-domain allow-list. Challenge responses and empty scoped results remain
visible for replanning; arbitrary web search availability depends on the backend.

`web_discovery.json` records decisions, tool results, failures, limits and gaps.
`context/autonomous_discovery.json` retains the pending actions and completed
receipts. Source text is frozen under `sources/`, with URLs, timestamps and
SHA-256 hashes. Complete collected data files (at most 2,000,000 bytes per file)
are frozen under `inputs/web/` before method review; they can be used by an
enabled experiment without granting that experiment network access. HTTP origin
does not establish scientific validity or actual use of a dataset.

Stop/Resume retains completed collection actions even without Long run enabled.
Resume verifies the original question/plan and snapshot hashes. Long run still
controls the existing extended writing behavior for API callers. Experiments remain
a separate action. Programmatic callers may still select the academic-only workflow.

The default search backends are DuckDuckGo HTML and Bing RSS. A public SearXNG
instance can be preferred via `AI_LABS_SEARXNG_URL=https://your-search.example`.
All backends retrieve links; search snippets alone never become evidence.
The collector honors robots.txt per path, validates every redirect, pins public
IP addresses and verifies TLS. It does not render JavaScript, sign in, bypass
access challenges, execute downloads, or collect datasets larger than its bound;
such failures are recorded for replanning. Collected excerpts are sent to the
selected model provider as research context.

Python callers opt in explicitly with `Crew(..., autonomous_web=True)`.
Existing programmatic callers and frozen benchmark adapters retain their original
network scope by default.

Evidence-first runs now use an outline-guided literature plan in every budget mode.
The planner proposes English search strings for method themes, background and named
dependencies. The academic-only path uses the existing eight-source API adapter.
Selection requires explicit relevance, excludes metadata-only records and does not
use provider quotas to remove useful foundational papers. User inputs retain a
distinct identity status. Source metadata identity is not scientific claim support.

Academic deep discovery collects up to 18 records per provider/query and screens
a wider pool of at least 60 candidates. Autonomous collection uses the budgets above.

An evidence-first survey without usable published source text now returns a concise
evidence-gap assessment. It preserves the missing-evidence conclusion and records
why the draft is shorter, instead of padding an unsupported literature review.

`01a_literature_plan.json`, `01b_pool.json` and `01i_citation_map.json` retain the
plan, candidates, exclusions, selected references and abstract/full-text scope.
Python callers may pass `research_cutoff="2023-12-31"`; full publication dates are
inclusive, while year-only records in the cutoff year remain unresolved. Resume
preserves this option. The GUI currently has no separate cutoff input.

The article outline includes a research story. Section prompts receive comparison
briefs for mechanisms, evaluation settings, controls, tradeoffs and limitations.
The abstract is drafted after the body and assembled first. The updated writer
contract uses a new draft fingerprint so older writing parts are not silently
reused with a different drafting strategy. Workflow node receipts remain readable.

Verifier batches have source-bound checkpoints, strict response validation and one
timeout retry within the original deadline. Article review derives its required
fixes from anchored section issues. Reviewed revisions are compared by structural
errors, audit completeness, source-support findings and unresolved revision items; degraded candidates
are archived and the previous bound draft is restored.

Selecting **CVPR 2027** or **ICLR** in QC & Polish now exports a complete project
under `runs/<id>/latex/<venue>/<report-hash>/`, including `main.tex`, `references.bib`
and pinned official style files. Bibliography, grouped citations, Markdown tables,
math and supported local figures are handled by `core/crew_latex.py`. Authors remain
anonymous by default. Use Tectonic to compile; compilation requires a successful
process and PDF, and checks the TeX log for unresolved citations and errors.

For reproducible writing/discovery/pipeline evaluation, see the
[benchmark guide](benchmarks/labs/README.md). The benchmark uses frozen official
abstracts, a matched single-pass baseline, optional independent judging and human
A/B packets. It reports failures and missing assessments explicitly.

- **News** (HackerNews + Dev.to): colored source badges, 300 ms debounced search, multi-select, bookmark (☆)
- **Trending**: scrapes `github.com/trending` directly -> 1:1 with the website, with "+N stars" for the period; falls back to the Search API on network errors; repo search box (Enter, filtered by the selected language, ✕ to return to trending)
- **Research papers**: arXiv (newest), HuggingFace Daily Papers (hot today), Semantic Scholar (a bounded relevance result pool, ranked locally by citations), and OpenAlex (most cited); search by topic + year filter, open PDF from the card, and select papers for AI processing. Source availability and authentication requirements depend on the service; failures are handled independently.
- **Saved**: collection of bookmarked news + papers
- Theme: light-only Slate with IBM Plex typography; colors are defined in `core/ui_design.py` and `core/theme.qss`.

### Discovery connection recovery

News, GitHub and paper discovery retry a transient DNS/connection failure once.
Hacker News and Dev.to load independently, so an unavailable source does not hide
the other feed. Refresh errors appear on the page and keep the currently loaded
results. Saved results up to seven days old can be displayed while reconnecting;
failed refreshes do not renew their cache timestamp. Changing a query or source
clears unrelated results, and late responses cannot replace a newer request.

`getaddrinfo failed` / Windows error 11001 means the system could not resolve the
source's hostname. If the page still reports DNS failure after retrying, check the
internet connection or VPN, then press **Refresh** / **Load papers**. These public
feeds do not require an AI model key.

## Workspace and long runs

### Recommended setup

1. Open **Labs → Locate folder** to select an existing workspace, or **Create workspace**
   to create a new one. The current folder is shown above the panels.
2. In **Files**, create/read/edit text files. Put datasets in `data/` and notes in
   `notes/`. Click **Use in run** for each input (up to eight, 2 MB each).
   Attached text is sent to the configured model provider when you click Run;
   do not attach secrets or data you cannot send to that provider.
3. In **Setup**, choose the research job, enter a question, attach inputs and start.
   Checkpointing and section writing are enabled automatically. Expand **Limits**
   to change the word target or request cap.
4. For an experiment, create a separate project in **Experiment → Experiment tools**, validate
   its materials and explicitly allow sandbox execution when starting it.
   The existing AST scan and sandbox backend still apply. Generated research code requires prepared WSL/Docker; subprocess fallback is blocked because it cannot isolate host files or network access. WSL/Docker retain the limitations documented below.
5. Drag panel dividers to allocate space. **Limits** contains the word target and
   request cap. Labs shows one workspace at a time: **Setup**, **Progress**, or **Review**. Open **Workspace files** and **Saved runs** from the sidebar. The toolbar opens **Advanced tools** directly. **Stop** remains in the top bar during a run.
   Panel sizes and focus preference survive reopening the app.

### What is retained

```text
workspace/
  data/                           your input datasets
  notes/                          editable research notes
  exports/                        default location for manual exports
  experiments/<run-id>/attempt-NNN/
    experiment.py                 executed code
    inputs/...                    frozen input files
    result.csv, figure.png, ...    experiment outputs
    artifact_collection.json      WSL/Docker transfer coverage
  runs/<run-id>/
    inputs/...                    exact input bytes + SHA-256 manifest
    00_chat_context.md            complete handed-off conversation in Long run
    08a_outline.json              article plan
    08b_*_part_*.md                completed writing parts
    08_draft.md                   readable draft updated after every part
    08_report.md                  assembled, hardened report
    context/research.json          complete source record used for writing
    context/request-*.json         model prompts and retrieval coverage
    context/article_ledger.md      extractive continuity notes for previous sections
    context/checkpoint.json        durable DAG state and pinned options
    context/drafts/<fingerprint>/  versioned writing parts/checkpoints
    run.json                      final session status, paths, usage
```

Long run retrieves passages by section/task relevance, including passages from
source middles. Every passage has a source field and character offsets; the full
source stays on disk. Earlier writing is represented by an extractive section
ledger rather than only the article's beginning/end. Model selection respects
input plus output capacity: a small fallback is skipped instead of silently
cutting a long-run prompt. The long-run reviewer receives the **whole draft**;
a failed review pauses the run rather than pretending it was accepted.

### Stop and resume

Use **Stop**, then **Runs → select run → Resume**, or reopen the app and select an
interrupted run there. Resume restores its original question, task, research,
input snapshots and completed DAG nodes. Completed nodes in an interrupted parallel layer are reused; unfinished nodes may execute again. Completed writing parts are reused only for the same research,
outline/rules and revision fingerprint. Revised drafts are kept separately.
Changed input snapshots or archived writing parts are rejected rather than
silently overwritten. Older runs without a schema-1 checkpoint are Open-only.

Desktop Resume uses the saved request cap and step timeout, with the current API
key and Stop callback. Saved human review requirements, daily quota and total run
counters remain in force. Execution permission is never restored automatically:
an experiment requires a fresh confirmation before it resumes. Changing article
or research options requires a new run. Python callers can still explicitly set
a session allowance through `crew_state.resume`.

Stop is checked between requests, during quota waits and at approval gates, and
complete model calls enforce cancellation/deadlines while receiving responses.
An already-running experiment may take until its timeout to return.
Unanswered enabled gates pause after 15 minutes; approval remains required on resume.

### Limits, stated explicitly

- No model can promise perfect recall or an exact word count. Durable sources,
  checkpoints and visible retrieval coverage reduce losses; they are not proof
  that every fact was used. Read `08c_length_check.json` and review the article.
- Context is configured in **characters**, not tokens. Token fitting is estimated;
  actual provider limits/errors still apply. Output budgets remain separately bounded.
- Retried model requests and paper-triage requests count toward the cap. New desktop
  jobs default to 80 requests and retain a cumulative one-million-token allowance
  across Resume. Each execution session has a 20-minute processing deadline;
  time spent waiting for human review is excluded. Daily quota may stop a run sooner.
  Python callers can configure `max_run_seconds` and a separate production budget.
- Workspace text edits are limited to 1 MB. Internal atomic pipeline artifacts can
  be larger; resume JSON is capped at 32 MB. State and prompts are local plaintext
  and may contain attached data, but checkpoint options exclude the API key.
- WSL/Docker collection accepts regular supported data files only: at most 2,000
  files, 16 MB per file and 64 MB total (4,000 scanned entries). It skips links,
  executable types and input copies, and records omissions. Transfer failures
  retain the original WSL jail or Docker `out/` files and report their location.
  Repairs and resumed executions get fresh attempt folders, so old outputs do not
  become new measurements.

Offline verification from the repository root:

```powershell
python -m pytest python-app/tests/test_long_run.py python-app/tests/test_labs_ui.py python-app/tests/test_sandbox_files.py -q
python python-app/tests/test_core.py
```

## English-only Labs articles

Labs generates article titles, headings, prose and reviewer comments in **English**,
even when a question is entered in Vietnamese. The original question and source
texts stay in the run's provenance files. Official bibliographic names are preserved;
article prose is not made bilingual. QC & Polish is locked to English output.

The live-test failures led to these safeguards:

- Section prompts no longer include contradictory whole-article instructions.
  Each part is checked for its exact heading, English prose, substantive content
  and repeated paragraphs before it is committed. A malformed part gets one local
  corrective retry. Redundant continuation paragraphs are omitted without changing
  prior accepted text or unique new prose; the raw response and removed blocks are
  saved for auditing. Bibliography is assembled once by code, not by each writer part.
- Scoped revisions get the same bounded corrective retry. Only bibliography
  duplicates are consolidated automatically; ambiguous body sections are not merged
  by guesswork. Existing articles and rejected responses remain available.
- Evidence/review calls select exact `claim_ref` and `quote_ref` spans from supplied
  candidates instead of retyping claims and quotations. The code copies the original
  text and verifies coordinates. Invalid references fail closed; model judgments
  remain fallible. The initial verifier checks at most 12 selected literature claims
  in evidence-first mode and explicitly records that non-exhaustive scope.
- Complete model calls share an absolute monotonic deadline across model attempts,
  internal retries and quota waits. Delivered responses are capped at 8 MiB and
  transport workers at eight. Cancellation interrupts recognized sockets; stuck
  pre-header/DNS/custom transports retain bounded slots rather than spawning
  unlimited replacements. Streaming chat retains its own inactivity-timeout behavior.
- Repeated empty model replies open a run-local circuit breaker after two consecutive
  failures. One half-open trial is allowed after five minutes; success resets it,
  while another empty reply blocks that model for the rest of the session. Pinned
  model priorities are not reordered. Empty-response token usage and bounded,
  credential-redacted diagnostics are retained.

For evidence-first literature-only runs, pre-writing scope checks are **unscored**:
there is no GPU/code experiment to review or repair. A separate final article model
review and claim audit are still mandatory. Experimental runs retain their model
planning review. Slow individual models receive bounded attempt time so they cannot
consume every fallback's allowance.

A failed benchmark suite can be resumed without repeating completed cases,
but only from its existing non-empty output folder:

```powershell
python python-app/benchmarks/labs/benchmark.py run --resume --track pipeline --variant labs --output path/to/existing/benchmark-run
```

Repeat the original case selection, track, variant, writer model and production-budget
options. A fresh output folder is for a new run, not a resume; preflight rejects
changed dataset, generation or production configuration.

The resume harness snapshots the prior attempt before updating the run. It reports
both cumulative calls and new-session calls and never stores the API key in options.

Internal review is split into compact whole-article revision findings and a
separate source-support audit using claim/quote references. The long article and
all quotation candidates use separate bounded requests. The source audit remains
mandatory; the internal reviewer does not assign a quality score.

The revision reviewer uses reasoning-disabled requests where the provider supports them. If a
mandatory-reasoning provider exhausts its answer budget without returning content,
one accounted larger-budget retry is allowed within the same time limit. Completion
token totals include reasoning already; the reasoning subset is not added twice.

Revision findings are cached with the exact report SHA-256. Reusing them never
implies that the source audit passed. When revisions change the report, old findings
and claim spans are archived and the current version becomes `not_assessed` until
re-reviewed. Historical numerical grades are kept only in their original archives.

`08f_validation.json` reports English, structure, repetition, citation range and
selected claim-review checks. A missing claim audit is not a clean audit, and a
model's Accept verdict alone is not sufficient for a validation pass. The live
harness also checks the requested length range and preservation of accepted sections.

```powershell
python -m pytest python-app/tests/test_english_validation.py python-app/tests/test_request_deadlines.py -q
python python-app/benchmarks/labs/benchmark.py validate
```

The live harness creates a new study folder per run under the workspace's
`experiments/` folder and does not overwrite previous drafts. Questions may use any
language; the generated papers are English.

## Evidence-first articles

**Evidence-first articles** is enabled by default for new runs in the Labs UI.
It enables the section writer and adds three quality mechanisms:

1. **Source-linked evidence:** quotations are matched against the exact cited
   paper's abstract/full text, an attached input snapshot, or recorded experiment
   results. The ledger records stable source/claim IDs, SHA-256, character spans,
   model judgments and provenance. Simulated results stay labeled simulated.
   Already-retrieved full text is used; this feature does not magically retrieve
   unavailable papers or authenticate every source.
2. **Argument-based outline:** each section has a stable ID, an argument,
   counterargument, transition and optional evidence claim IDs. Related work is
   organized by themes/competing approaches. Unused papers are retained in the
   research corpus and logged rather than forced into the article's references.
3. **Targeted revision:** the reviewer returns precise section fixes. Only those
   sections are regenerated; completed revision sections are checkpointed and
   reused after interruption. The complete article is still reviewed afterward,
   and report safety checks still control metrics, citations and bibliography.
   Vague/unmapped fixes do not trigger a whole-article rewrite: the current draft
   remains available with its unresolved revision scope recorded.

The desktop offers 3,000, 6,000 and 12,000-word targets, initially 3,000.
Resumable DAG state and per-section checkpoints are automatic. Python callers
retain larger targets and the advanced controls described below. Code execution
remains a separate, explicit permission.

New files, also available from **Artifacts**:

- `evidence_ledger.json` / `.md`: source anchors and selected literature claims.
- `08a_outline.json`: section argument contracts.
- `08d_article_audit.json`: selected final-draft claim checks and their scope.
- `08e_revision_summary.json`: changed sections and unresolved fixes.
- `source_use.json`: cited sources and corpus papers not cited in this draft.
- `context/revisions/<fingerprint>/`: versioned revised sections/checkpoints.

A mechanically matched quote is **provenance, not proof that an interpretation is
correct**. Support/contradiction judgments still come from a fallible model. The
reviewer audits at most 12 selected central/numerical claims, not every sentence;
missing audit output is explicitly `not_assessed`. Read the scope and unresolved
issues before treating an article as publication-ready. The profile uses more
requests because it enables section writing, while revisions can save requests
by preserving accepted sections. Normal session/day caps remain unchanged.

Existing Python callers keep their prior behavior unless they pass
`article_quality=True` to `Crew` / `CrewWorker`. Checkpoints from the old workflow remain Open-only; start a new run to use v2. New checkpoints preserve this flag and scoped revision requests. No API key is added to the evidence or revision records.

Additional offline tests:

```powershell
python -m pytest python-app/tests/test_article_quality.py -q
```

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

Enter a research question -> the crew runs the 13-node graph (`core/crew_graph.py`):

```text
Manager: provisional scope
  -> Literature + Data inventory (independent discovery)
  -> Evidence -> Verifier -> Synthesis
  -> Final Research Design -> Method Review
  -> optional Experiment -> Results Analysis
  -> Writer (also reads future-research ideas after method review)
  -> Reviewer + complete assigned-claim audit -> bounded revision
  -> Reviewed draft / Needs review
```

Every LLM call goes through `Crew.ask()` for budget, fallback and deadlines.
A provisional roadmap may fall back to a default. Final experimental design
requires complete controls, and invalid/rejected method review blocks code.
Invalid article review cannot create Accept. Final audit accounts for every
assigned claim, including missing, duplicate and unknown responses. The
revision loop follows the budget mode's cap and stops repeated findings.
Source quotes and model judgments do not establish scientific validity.
See [the v2 audit and role guide](../docs/2026-11-05-research-pipeline-v2.md).

All new results live in the selected workspace's `runs/run-YYYYmmdd-HHMMSS/`
(or `python-app/storage/runs/` when no workspace is selected). Legacy AppData runs remain readable.
(`roadmap.json`, `01_papers.json`, `02_literature.md`, `02b_data.md`, `03_proposal.md`, `04_experiment.py`, `05_results.json`, `06_analysis.md`, `evidence.json`, `synthesis.md`, `07_review.md`, `ideas.md`, `08_report.md`, `peer_review.json`, `run.json`).

**Task kinds** (backend/API and saved runs): `research` keeps the full 13-node DAG with code; `paper` writes along a scientific-paper frame (Abstract → Introduction → Literature Overview → Methodology → Results and Discussion → Limitations → Conclusion → References); `survey` writes a pure survey/analysis (no code, no data node); `forecast` drops the code branch and writes a 5–10 year forecast (Current State → Scenarios → Timeline → Risks & Opportunities → Recommendations → Scope → Sources), every figure marked as an estimate with a banner at the top. Desktop Setup maps its two job choices to `survey` and `paper`. Report titles, headings and prose are always English, regardless of the question language.

**Experiments**: ordinary desktop writing jobs drop the experiment branch. A separate, explicitly authorized experiment job writes code → AST scan → sandbox execution (WSL/Docker/subprocess) → parsed metrics → saved figures. API callers control this through `run_experiments` and `allow_run`.

**8 sources + 2-round rerank** (`core/crew_tools.py`, `Crew.stage1_papers`): arXiv, Semantic Scholar, OpenAlex, HF, Crossref, PubMed, Europe PMC, DOAJ (each source isolated; Vietnamese-unfriendly sources use latin keyword variants). Round A (0 requests): cheap code scoring (title keyword match ×3 + recency + venue + log citations), keeps user seeds, caps at `max_papers × 2`. Round B (LLM judge, batches of 12/request): 0–5 score + reason, merged with `scored_keep` + per-source cap (no source may exceed half).

**Historical model references:** Bundled model metadata preserves ranking and
benchmark context, not permission to run a model. Current routing is limited to
compatible, enabled members of **My pool** with current eligible metadata. An
access test does not establish research or writing quality. The benchmark
integration uses the paginated AA language-model endpoint.

**Show AI thinking** (`want_reasoning` for Python callers, default OFF): recorded reasoning can appear in per-step detail cards. This control is not part of desktop Setup.

**PDF export** (button next to "Export Report .md"): Markdown → HTML (the `markdown` lib is bundled) → printed via PySide6 QPrinter, nothing extra to install. Layout follows an arXiv preprint: **Times New Roman 10.5pt**, 1.45 line height, 25 mm margins, justified body, centred title, abstract between two rules with a centred heading and 7% indents, bordered tables. The pipeline's operator banners ("REPORT HAS NO EXPERIMENTAL METRICS.", "THIN EVIDENCE BASE.") are stripped from the PDF and stay only in the .md — a printed paper should not carry them. **Headless safety net**: Qt's `offscreen` QPA (used by the demo script and tests) ships with **zero system fonts**, which would otherwise cause every glyph to render as a filled rectangle — the "black box" PDF. `core.ui_main._ensure_pdf_fonts` scans a cross-platform TTF list (Arial/Segoe/Calibri on Windows, DejaVu/Liberation on Linux, Arial/Helvetica on macOS), loads whatever it finds via `QFontDatabase.addApplicationFont`, and sets it as the default font before printing. No-op on a real desktop, so existing setups are unchanged.

**Quick model test** (Settings): type any model id → sends 1 test request, reports ALIVE/dead + ms. Chat models use `probe_model`; decision models (400 decisions) fall back to `probe_decisions` (endpoint `/api/alpha/decisions`). Measured: `respan/span-01-lite:free` and `inception/mercury-decide:free` are ALIVE at cost 0 (alpha endpoint, not in public `/models`).

**Foreign-character guard:** `harden_report` replaces unsupported CJK characters with `[font-error]`. The reviewer requests a revision; if markers remain after two attempts, the report shows a warning instead of hiding the issue.

**Self-expanding when thin** (`Crew.stage1_papers`): if fewer than 1/3 of the pool survive, one supplementary round runs (`systematic review` / `recent advances`, 4 per source), prefilter + separate judge for the new items (global indices so papers match), merged at final selection; results in `01b_pool.json` (`expand_queries` key).

**Deep mode** (`deep=True` for Python callers, default OFF): expands academic discovery and triage before source selection. The desktop uses one bounded discovery policy rather than exposing this switch.

**Code-level citation gate, 0 requests** (`coverage_gaps`): a citation `[n]` beyond the catalogue is fabricated → the reviewer automatically gets a must_fix; a paper never cited → the reviewer must ask (cite it or say why it is kept).

**Quota management** (`core/budget.py`) — the most carefully built part:

- Waits instead of hitting 429: **18 requests/minute** (2 below OpenRouter's 20 ceiling).
- **UTC-day cap**: 1000 requests; the crew may only use `1000 − 60` (the rest is reserved for normal chat, so you never run out mid-question). Quota **resets at 0:00 UTC = 7:00 Vietnam time**.
- Counts **persist in store.json** by UTC day; reopening the app does not reset them; a failed write shows red instead of being swallowed.
- **Refresh quota** button reads the real number from `GET /api/v1/key` and takes the **larger** value (the key may have been used elsewhere).
- Breakdown by model / stage / role shown at the top of the page.

**Models** (`budget.FREE_MODELS` / `budget.ROLE_MODELS`) — 13 bundled `:free` models; each role has multiple fallbacks. `budget.intelligence_ranking()` reports current AA v5 scores separately from operational role priority. Unscored is `None`, not zero. The table below is a historical October record using the older index, not the current ranking; see the December 4 update above. Flint superseded MiniMax on October 23. Historical user preferences (including dots before Ultra) remain in role chains.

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

- Search all 4 Papers-page sources (`crew_tools.tool_search_papers`), each with its own role: **arXiv** (newest by topic) + **Semantic Scholar** (a bounded relevance result pool, ranked locally by citations) + **OpenAlex** (most cited; abstracts rebuilt from `abstract_inverted_index`) + **HF Papers search** (keyword search with community upvotes). Each source fails independently; dedupe by arXiv id (version suffix stripped), DOI and normalized title.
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

**Max mode** (`power=True` for Python callers, default OFF): requests high reasoning effort within model, output, time and token limits. The desktop uses its bounded default policy and does not expose this switch.

Measured (same topic, only the mode differs):

| | normal | max |
|---|---|---|
| time | 202 s | 568 s (2.8×) |
| requests | 7 | 7 (same) |
| tokens | 57,705 | 112,211 (1.9×) |
| literature review | 14.6 kB | 21.9 kB |
| final report | 6.4 kB | 13.3 kB |

This historical single-run comparison shows increased time, token use and output
length. It does not establish a writing-quality difference; that requires a matched
benchmark and independent blinded review.

**Scientific report structure** — section headings are defined in `crew.REPORT_SECTIONS`
and shared by writer prompts and validation. Internal review records revision
findings without numerical scores or publication thresholds. Runs retain
`REPRODUCE.md` with the question, execution instructions, environment and recorded
measurements; reproduction remains subject to the available inputs and environment.

The first real run produced a report with a table `nDCG@10 68.1 → 72.3, p<0.01` while the experiment **had not run**, plus a fabricated reference (`arXiv:2310.12345`). The second run exposed more: the model hid fake numbers in a `### 4.2 ... Results` subsection (the `##` matcher missed `###`) and wrote "the results confirmed the hypothesis" in Discussion/Conclusion while stdout had only one ERROR line. So when there are no real numbers:
- replace both the **Abstract** and the **Results** section, **every `###...results` subsection**, and the whole **Discussion** section (no numbers → no discussion of findings);
- keep the **Conclusion** frame + the "next steps" part, replace the rest;
- **References** → replaced with the actually retrieved papers (real URLs).

**Running AI-written code: OFF for ordinary writing jobs.** A separate experiment project requires explicit permission. Code runs in a 3-tier sandbox (`core/sandbox.py`), auto-selected per machine:

| tier | isolation | when used |
|---|---|---|
| `wsl` | separate Linux user + venv + **network cut** (`unshare -n`) + dropped privileges (`setpriv`) + timeout | WSL available; needs one-time setup (user `crewjail` + venv + numpy/scipy/scikit-learn/pandas/matplotlib + **per-package verification**) |
| `docker` | `--network none --read-only`, 1 GB RAM, 2 CPUs | used automatically when `docker info` works |
| `subprocess` | `-I` process, own cwd, minimal env, timeout | always available; **weakest — does not block network/system files** |

Whatever the tier, code first passes an **AST scan** (`sandbox.scan_code`): blocks network imports (`socket/urllib/requests/http…`), process spawning (`subprocess/os.system`), absolute paths or `..`, dynamic `__import__`/`eval` — and blocks **imports not installed in the sandbox** (e.g. `torch`, `gymnasium`). Violations are blocked, not run. The coder prompt and critic checklist are constrained to the same allowlist.

**Known limits, stated plainly:** the WSL tier cannot block *reading* world-readable host files (e.g. `/mnt/c/...`) — netns only cuts the network. The AST scan blocking absolute paths/`..` is the compensating layer for exactly that hole; enough for normal experiment code, not for real malware.

## Deep reports (2026-10-19)

Desktop Labs automatically uses the section writer (`core/crew_deep.py`). Python callers opt in with `deep_report=True`. Its three-stage flow is:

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

## Benchmarks page (2026-11-05)

The page shows a single **Artificial Analysis** leaderboard. The OpenRouter
benchmark panel has been removed. Add an Artificial Analysis API key in Settings
to refresh the feed; existing cached data remain usable.

- Search model names and creators, filter by provider, and sort by intelligence,
  output speed or model name. Column headers also support sorting.
- Native table rows keep all models scrollable without rendering enormous chart
  images. Model names wrap, including unbroken names. Narrow layouts retain the
  selected metric and move controls into two rows.
- Missing measurements display **—**, while actual zero scores remain zero.
  Intelligence uses the Artificial Analysis Intelligence Index; output speed is
  reported in tokens per second. Tooltips retain model metadata and measurements.
- Loading, missing-key/feed errors and no-match states remain visible. Refresh
  errors preserve previously loaded rows. Data fetches run in the worker; Qt
  widgets update on the GUI thread. Attribution remains on the page.

The Labs research-question field now accepts plain text, wraps with its viewport,
grows to a bounded height and shows a vertical scrollbar for longer questions.
Native light tab baselines have been removed from Setup/Files/Runs and
Progress/Report/Artifacts.

## Human review gates

**Semi-autonomous research** is on by default. See the [workflow guide](#semi-autonomous-research) for saved decisions and Resume behavior.

| Gate | Fires after | You see |
|---|---|---|
| Research direction | manager, before discovery | question, sub-questions, constraints, budget and experiment permission |
| Literature screening | the 8-source search + rerank | papers kept, sources, years, warnings, requests spent so far |
| Plan & synthesis | final method reviewer (before code generation) | roadmap title, synthesis size, critic verdict and must_fix |
| Final draft review | reviewer + revise loop | complete report, unresolved findings, internal verdict, warnings |

**Approve & continue** resumes; **Stop here** ends the run with status `rejected` — artifacts produced so far
(`01_papers.json`, literature, synthesis, …) are kept. Unanswered gates pause after 15 minutes and remain pending on resume. Implementation: `crew_graph._run_gate` → `CrewWorker._gate_cb`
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
`lessons.json` in the active local data directory (deduped, counted, capped at 50). The top 5 are injected into
the manager prompt and the top 3 into the critic prompt of later runs - so the same mistake is not
repeated. Zero requests; a failed run still teaches the next one.

## Benchmark evaluation

The former weighted self-score runner in `experiments/bench/` is retired. Internal
method and article reviewers now return decisions and concrete revision findings;
they do not assign scores or determine readiness through score thresholds.
Revision selection uses evidence, structural checks and unresolved findings.
Every new run saves `run_diagnostics.json` with measured counts and explicit unknowns.

Use **Labs → Advanced tools → Benchmark** for frozen LabsPaperBench cases. Select the complete
10-case suite or an individual case, a writing/discovery/pipeline track and either
the Labs section writer or single-pass baseline. Match model, inputs and budgets
across variants. Each live case consumes provider quota. **Inspect saved benchmark**
verifies frozen artifacts and recomputes per-case diagnostics offline: completion,
citation precision/recall, missing sources, reference/structure/language defects,
duplicate paragraphs, request counts, actual tokens and elapsed time.

From the repository root:

```powershell
python python-app/benchmarks/labs/benchmark.py validate
python python-app/benchmarks/labs/benchmark.py inspect path/to/saved-benchmark
python python-app/benchmarks/labs/benchmark.py compare path/to/labs path/to/baseline --output path/to/new-comparison
```

Use **Tools → Writing evaluation → Compare saved runs** to create a controlled A/B packet,
then record actual human decisions. Optional external model assessments are
fallible estimates. Word count, successful execution and valid reference IDs
never become a scientific-quality score. See the [benchmark guide](benchmarks/labs/README.md)
and [PaperWritingBench human writing evaluation](benchmarks/paper_writing/README.md).

Workflow version 4 requires a fresh run for the new unscored review contract.
Older drafts, benchmark outputs and historical assessments remain available for inspection.

## QC & Polish (2026-10-17)

Button on the Labs page, runs on an existing run folder:

1. **Deterministic scans** (`core/crew_qc.py`, 0 requests): number precision, unit spelling, terminology consistency, claim drift, citation range, spelling, markdown formatting, reference mismatch.
2. **Crossref reference check**: only cited papers with a DOI are looked up; 429/timeout → "unverified" (never "match").
3. **Controlled polish**: the model fixes only flagged blocks between `@@@BLOCK n` markers; a malformed reply keeps the previous version; `harden_report` re-runs after every round; a polish round that introduces an out-of-range citation is reverted.
4. **Stop rules**: max 5 rounds, stop when findings repeat, stop when issues do not decrease ≥30%.
5. **Exports**: `09_bibliography.bib`, `09_bibliography.ris`, `09_paper.tex` (compilable LaTeX article with `\cite` + figure), `08_qc.json`, `08_refcheck.md`, `08_refreshed` report in `08_report_polished.md`.

`08_report.md` is **never overwritten** — the original stays for comparison.

## Regression tests

### Locked offline runner

From `python-app`, install the hash-locked test environment and run each explicit
mode:

```powershell
python -m pip install --disable-pip-version-check --require-hashes -r requirements-win-test.lock.txt
python -m pip check
python -I -B -X utf8 tests/run_offline.py collect
python -I -B -X utf8 tests/run_offline.py test
python -I -B -X utf8 tests/run_offline.py validate-labs
python -I -B -X utf8 tests/run_offline.py validate-research
```

`collect` checks test discovery, `test` runs the offline suite, and the two
`validate-*` modes validate the frozen Labs and research fixtures. The runner uses
a temporary source/profile tree and does not use `.env`, local experiments, or a
provider.

### Typed research materials and existing results

Labs → **Research materials** can create/load an optional `research_project.json`.
Legacy runs keep their existing behavior when **Use this typed research project**
is unchecked. A saved project explicitly selects `literature_synthesis`,
`paper_from_existing_results` or `new_experiment`; selecting a mode never grants
code execution. Existing-results runs always keep execution disabled and `ran=false`.

```json
{"schema":1,"project_id":"latency-study","question":"Compare supplied latency observations",
 "mode":"paper_from_existing_results","materials":[
   {"id":"measurements","role":"measurements","path":"data/trials.jsonl"},
   {"id":"notes","role":"idea","path":"notes/method.md"}]}
```

Each JSONL line is one observation (JSON files instead wrap an `observations` list):

```json
{"id":"latency-1","experiment_id":"exp-1","run_id":"run-1","method":"Baseline",
 "dataset":"supplied-dataset","split":"test","metric":"latency","value":"0.125",
 "unit":"s","direction":"lower","conditions":{"hardware":"Reported CPU",
 "software":"Reported version","model":null,"precision":"fp32","batch_size":1,
 "context_length":null,"seed":7},"trial_status":"succeeded","reason":null,"aggregation":"raw"}
```

The importer adds exact material hashes and JSON-pointer/JSONL-line/CSV-column
bindings. Keep decimal values as strings; exact JSON numeric tokens are also
preserved. CSV requires explicit per-field mappings such as
`{"value":{"column":"latency"},"unit":{"literal":"s"}}`, together with mappings
for the other required observation fields. Expressions are rejected. UTF-8 and
UTF-8 BOM are supported. Limits are 8 materials, 2 MiB each, 1,000 observations;
PNG/JPEG/PDF figures remain bounded binary snapshots. Supplied code is never
executed by validation.

Validate/freeze locally, check the observations to approve and enter a human
reviewer name. Approval binds inventory/registry hashes and all supplied adverse
trials in the selected comparison groups. Failed/excluded trials can have null
values and require reasons. Zero denominators, invalid counts, nonfinite values
and corrupt bindings block approval; missing conditions and unestablished trial
independence remain visible. Imported origin stays **user_reported**.

Sharing is a separate explicit action for each selected artifact and exact
recipient under `provider`, `human_review` or `public_export`. Approving an
observation does not share it. For provider writing, explicitly share the project
question/mode, selected observations and required trial-context artifacts with
recipient `openrouter`. Raw logs may remain local-only. To allow later generated
analysis/context in the DAG, explicitly select **Also permit future generated
context**. No grant or derivation permission is preselected. Generated derivatives
require authorized ancestors; revocations prevent later sends, including mandatory
transport retries. Already transmitted data cannot be recalled.

`research_approval.json` and `research_sharing.json` retain named, timestamped
decisions in the workspace. Each run freezes project/material/registry/approval/
sharing records under `research/`, separately from its provider projection.
Changed snapshots, approval, mode or bindings block resume before further model
requests. Legacy checkpoints do not acquire imported-result approval. To change
project materials or approval, start a new attempt/run; prior snapshots are kept.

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
# From python-app, use the locked dependencies and exact package input checks.
.\build_exe.ps1
```

The build produces `dist/reproducible/Research Lab.exe`. See [Windows build instructions](BUILD_WINDOWS.md) for the locked environment, package checks and manifest.

The application and new executable are named Research Lab. New installations use `%LOCALAPPDATA%\ResearchLab`; an existing populated `AILabs` or `NewsReports` folder is reused in place so settings, quotas and history remain available. Windows credentials retain their legacy namespace so saved keys continue to work.

Local data: `%LOCALAPPDATA%\ResearchLab\store.json` for new installations; existing populated `AILabs` or `NewsReports` folders remain in use.

**Cache note**: `store.json` is shared by every Research Lab build on the machine. This build uses its own cache prefixes (`news_`, `trend_v4_`, `papers_v2_`) and every read is type-coerced — if you build another variant, use your own cache prefix to avoid schema conflicts.

**Chat history**: stored in `chats` in `store.json` — up to 60 conversations × 80 turns, each turn capped at 120,000 characters (`MAX_CHATS` / `MAX_CHAT_MSGS` / `MAX_MSG_CHARS` in `core/storage.py`). Deleting `store.json` wipes chat history, cache and bookmarks.

## Readability and performance (2026-11-05)

The UI uses bundled **Lato** Regular, Semibold and Bold fonts. Main text and
controls use Semibold; headings and active navigation use Bold; supporting labels
use Regular. Body text is 14 px and the research question is 15 px. Lucide SVG
icons render at the device pixel ratio rather than using font glyphs.

On Windows, startup selects Qt's bundled FreeType font renderer with grayscale
antialiasing and vertical hinting. This avoids the colored, jagged edges of
small Lato text in the native Windows renderer. Restart the app after updating
to apply the renderer choice.

Labs now shows the **total daily quota left** in both its header and usage HUD.
After a daily reset the total is 1,000; Labs can spend 940 because 60 are reserved
for chat (shown in the tooltip). The visible Labs page updates local usage every
second, checks OpenRouter on first display and every five minutes, and checks
again when the UTC date changes. Reset is **00:00 UTC / 07:00 Vietnam time**.
Requests made after a server reading decrement the balance immediately; invalid
readings keep the previous counter and report an error.

The token usage chart uses native Qt drawing, so Matplotlib stays off the startup
path and is loaded only for experiment chart exports. Hidden usage panels do not
poll or redraw. Settings reads reuse a file-signature-checked snapshot, while
returned values remain defensive copies. Splitter changes are saved in a batch
after a short debounce and flushed on close. Unchanged reports keep their existing
rendered widgets; the benchmark table measures visible rows instead of the full
leaderboard on every resize. Trending data and chat restoration wait for first use.

To avoid one-file archive extraction when distributing the app, use:

```powershell
cd python-app
.\build_exe.ps1 -FastStart
```

Keep the resulting `dist/reproducible/Research Lab/` folder together and run its `Research Lab.exe`.
The ordinary build still produces a single executable. The new packaging option
has been syntax-checked; an installer/distribution build was not run in this task.

Three fresh-process offline measurements reduced median UI-ready time from
1.110 s to 0.593 s and working memory from 143.64 MB to 88.09 MB. These measurements
exclude network feed/provider latency and use an empty temporary store.
Performance receipts are generated locally and are intentionally not part of the
source distribution. See `python-app/tests/test_ui_performance.py` for the
repeatable offline UI checks.
# Evidence-bound conference authoring

The Labs **Authoring** tab selects a pinned generic, CVPR 2027 review or ICLR
2026 review profile. Pinned style files are checked by hash; conference page
policies remain `rules_unverified` until separately documented and reviewed.
Changing the profile creates a new manuscript/export attempt and invalidates
submission approval, without changing the frozen observation inventory.

Built-in bar/line plots use explicitly selected approved observation IDs and
retain full-precision backing data and sidecar lineage. They run locally without
enabling scientific experiments. They are local-only until an exact artifact
sharing grant is recorded. Narrative captions and numeric prose still need review.

Source export works without Docker. Compilation requires an explicitly prepared,
immutable local image; there is no host-TeX fallback, automatic build, download or
dependency installation. Inspect `tools/research_worker/requirements.lock`, provide
a separately reviewed already-local base digest and exact tool versions, then use
`python tools/research_worker/build_runtime.py --help` for the explicit setup CLI.
The distributed lock is deliberately **not prepared**. Diagnostics do not install.
Jobs have no network, receive only verified source/style/figure inputs and return
bounded, hash-checked outputs; Stop waits for owned-container cleanup.

Fresh compile validations distinguish PDF generation, layout/citation findings,
page rules and unestablished scientific validity. Public ZIPs require current
`public_export` grants for every exact asset and recipient; private review uses
separate `human_review` grants. Raw data, prompts, runtime logs and private
scientific binding records are excluded from publication packages. A named human
may approve the exact final package; any source, asset or profile change invalidates
that approval. Nothing automatically submits a paper.

## Optional adapted PaperOrchestra engine

Labs remains the default. The **Writing engine** tab offers only `labs` and
`paper_orchestra_adapted`. Adapted jobs require an approved existing-results
project, exact provider grants with generated-context reuse consent, two currently
catalogued free vision models, an anonymous pinned venue and separate external
worker execution consent. Selection performs no setup or model request.

The optional worker preserves selected upstream agents/prompts at
`d9bae997e793a015ed38bb1605be9eb58c00284f`; see
`tools/orchestra_worker/NOTICE` and `upstream_manifest.json`. It replaces direct
SDK/grounded-search utilities with a host pipe broker, fixed safe TeX/PDF tools
and mandatory canonical tables. It excludes generated plotting and batch original
manuscripts. All model calls/retries share Crew's provider quota, zero-price routing,
production token/request ledger and deadline. Frozen source replies retain scope;
missing evidence is not fetched by the worker.

The distributed image lock is **not prepared**. An operator may explicitly choose
a reviewed lock/base through Prepare optional runtime, or run
`python tools/orchestra_worker/build_runtime.py --install --lock <prepared.json> --manifest <new-runtime.json>`.
The base must already be local and contain the locked Python/TeX/Pydantic/NumPy/
PyMuPDF/tqdm versions. The builder never pulls an image or installs a package and
sends only allowlisted code/license/lock bytes to Docker. Use `--check --manifest`
for explicit local diagnostics. After changing the Orchestra adapter, upstream
metadata or runtime lock, rerun `python -I -B tools/orchestra_worker/build_runtime.py
--check --manifest path/to/runtime-manifest.json`; an older manifest does not cover
those changes. No upstream dependencies are added to desktop app requirements.
Stop cancels active writing and waits for owned-container cleanup;
failed, unavailable and partial attempts remain inspectable.

Engine TeX stays TeX. A matched-engine comparison uses fresh common-profile PDFs
and the same bounded PDF extractor; literal TeX review records expose unsupported
macros. Native source-text controlled ablations remain separate. Actual model/
sampling/review/host identities must be known and equal before matching can be
certified; equal declared caps alone do not establish actual-token matching.
Unassessed diagrams and scientific validity remain outside text-only review.

## Research quality and material benchmark

Labs now includes **Research quality** beside its existing native tools. Load a
saved run to inspect separate evidence, measurement, manuscript and venue states,
bounded findings, actual usage and missing judgments. Compare saved drafts through
the appropriate descriptive/native-ablation/common-PDF profile; record named
append-only human A/tie/B decisions or unscored notes on partial drafts. Human
review export requires separate current exact-asset/recipient grants. No model
call or runtime setup happens by selecting this panel. Stop cancels bounded local
review work and keeps partial artifacts inspectable.

See `benchmarks/research/README.md` for offline validation, explicit live gates,
12 synthetic material cases, licensed full-text excerpt provenance, immutable
attempt/review history and honest family-level reporting. Missing judgments and
unreported cost remain unknown; passing these fixtures does not certify science
or create a model ranking.
## Writing-quality benchmark

The [PaperWritingBench integration](benchmarks/paper_writing/README.md) adds the
official 200-paper ideas/logs-to-manuscript dataset alongside the existing
regression benchmarks. It pins the archive and source metadata, freezes a
20-paper development pilot plus 180 held-out papers, and uses blinded human
writing preferences as the primary quality outcome. Grounding, completion,
resource use and PDF layout remain separate. `run --live` is explicit; offline
preparation does not access a provider credential or invent model/human scores.

The native adapter uses existing attachment/writer interfaces and does not
manufacture approved measurements from prose logs. See the benchmark guide for
this limitation, fixed source-bank preparation and the independent review steps.
