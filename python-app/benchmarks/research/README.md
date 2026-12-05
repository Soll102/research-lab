# LabsResearchBench and the Research quality workbench

This is a development integration suite, not a model leaderboard or an estimate
of publication acceptance. Twelve **synthetic numeric** cases cover six declared
families: latency/memory, accuracy counts, retrieval, negative/failed trials,
repetition/uncertainty, and Vietnamese notes with English output. Repetitions,
detail variants, retries and resumed outcomes are not independent projects.

## Offline reproduction

Run these commands from the repository root using the existing app environment:

```powershell
python -m pytest python-app/tests -q
python python-app/benchmarks/labs/benchmark.py validate
python python-app/benchmarks/research/benchmark.py validate
python python-app/benchmarks/research/benchmark.py run --output output/research-offline --case accuracy-valid --case accuracy-adversarial --track results-validation
```

Validation and the `ingestion` / `results-validation` tracks read local files only.
They do not read a provider key, send model requests, install dependencies, start
Docker or execute supplied code. A correct corruption rejection counts toward
deterministic software fidelity; it never counts as a completed manuscript.
Every invocation creates a fresh attempt below case/repeat folders. Existing
failed attempts stay visible. Reports retain immutable JSON snapshots and current
`REPORT.md` / `summary.json` views. Resumed ledgers are cumulative, so the report
counts their maximum token/request totals once per original attempt while
retaining every previous failed/interrupted outcome in coverage.

`run` exits nonzero when a current attempt fails its fixture checks or a requested
production output is incomplete, after saving the report. Expected offline
corruption detection can pass its fixture checks without producing a manuscript.
Historical failed attempts remain in reports without changing a later invocation's
exit status. Explicit common-engine writer/reflection models cover all Crew roles;
pipeline planning does not inherit rotating desktop model pools.

To include explicit pending slots, use the reporting command without running them:

```powershell
python python-app/benchmarks/research/benchmark.py report --output output/research-offline --case accuracy-valid --track writing --track pipeline --variant labs --variant single-pass --repeat-id 1 --repeat-id 2
```

Both selected and observed slots remain in the denominator. Missing quality,
human decisions, cost and incomplete actual-token receipts are null, not zero.
Production and independent grading ledgers are separate. The reporting command
accepts repeated `--human-review JOURNAL PACKET PAIR_ID` inputs; it rechecks exact
packet/journal bindings, counts the latest vote per named human and pair, and
shows disagreements separately. It never publishes reviewer names in the report.
An equal token cap
does not imply actual consumption within 5%; the shared prior-release matcher
requires complete positive actual totals and no over-budget condition.

## Production tracks and authorization

`writing`, `pipeline`, `recovery` and `conference-export` refuse to start without
the explicit `--live` flag, before key access or job setup. This implementation
was validated using fake HTTP and isolated runtime adapters only. **Do not run
these tracks to reproduce offline tests.** When separately authorized, the CLI
uses the configured OpenRouter key, exact currently catalogued free models and
the real native Crew or adapted engine dispatcher. Defaults are 100,000 production
tokens, 80 requests, 90 seconds per model step and a 900-second project deadline.
There are no implicit repetitions, automatic dependency setup or engine fallback.

Native `labs` / `single-pass` use frozen production inputs and source replies.
Recovery makes and reopens real checkpoints with execution permission disabled.
`resume <attempt-folder> --live` verifies generation, frozen inputs, original
wall-clock deadline, current project/material bytes, approvals, grants and saved
usage before reading a key. It cannot reset a deadline or change engines. Earlier
rows are archived before continuation. Changed inputs require a fresh attempt.

The optional `--judge-model` uses the exact benchmark judge role and a separate
250,000-token/30-request/20-minute ledger, with the selected per-step timeout.
Protocol 5 / rubric 4 audits every assigned claim before scoring all six axes;
incomplete audits remain unjudged. Grading uses the manuscript's actual ordered
source map, frozen source text, approved observations and separate workflow
context. The dashboard revalidates these bindings before exposing a score.
A distinct model is recorded only when actual production model identities are
available. Reports group historical/current scores by rubric, protocol and model
and do not average incompatible groups. These remain fallible judgments; no
calibration or human agreement is inferred. The separate LabsPaperBench
calibration workflow has explicit development controls, not held-out accuracy
estimates, and requires explicit live authorization.

Adapted writing requires a separately prepared local immutable runtime manifest,
explicit execution consent and current sharing grants. The bundled runtime lock
is deliberately **not prepared**. Without it, the result is `unavailable`; it
does not switch to Labs or host TeX. Conference export likewise uses the isolated
authoring contract. Source export remains available independently of compilation.

## Source and evaluator boundaries

`production/<case>/` contains only an explicit project, idea notes and synthetic
measurements. `gold/` contains evaluator-only exact values, expected corruption
codes and the full-text-only limitations probe. The writer projection excludes
those receipts; the evaluator opens gold after the production boundary. No
gold, API keys or reviewer identities are staged into worker inputs.

The eight original abstract source dictionaries and the frozen v1 JSON bytes are
retained unchanged. Two short authentic full-text passages are stored separately:

- `sources/methods_excerpt.txt`: the response-generation methods passage from
  *A Systematic Survey and Critical Review on Evaluating Large Language Models:
  Challenges, Limitations, and Recommendations*, EMNLP 2024, ACL record
  `2024.emnlp-main.764`, physical PDF page 2, section 2.2.
- `sources/limitations_excerpt.txt`: the English-only limitation from
  *Effective Synthetic Data and Test-Time Adaptation for OCR Correction*, EMNLP
  2024, ACL record `2024.emnlp-main.862`, physical PDF page 9.

`corpus.json` and `sources/licenses.json` record actual metadata, publication
month without inventing a publication day, primary URLs, source PDF/metadata
hashes, attribution, excerpt hashes and the checked ACL CC BY 4.0 license proof.
Only line wrapping was normalized. Scope is `licensed_fulltext_excerpt`, not
whole-paper coverage; original abstracts are never relabeled as full text.
Validation checks the frozen evidence offline and does not refetch a license.
The limitations probe is evaluator material, not a claim that a live model has
answered it successfully. A broader expert-curated corpus remains separate work.

## Desktop review and consent

Open **Labs → Research quality** and load a saved run or benchmark attempt. The
panel displays material/measurement/manuscript/venue/human states separately.
It reads bounded allowlisted manifests, not raw prompts/private logs. Stale or
malformed records cannot yield a verified score. A benchmark assessment is shown
only after its document and evidence bank are revalidated. Internal article
reviews are not relabeled as independent judgments. Findings open exact current
observation/source anchors or explicitly show an unresolved location. Enter
activates the selected finding; the source viewer is read-only.

Saved-run comparisons offer descriptive literal source review, verified native
benchmark ablation, or a matched-engine common-PDF study. Actual unknown or
mismatched model/settings/host/review conditions prevent matching. Extracted
PDF text leaves diagrams, reading order and scientific validity unassessed;
literal TeX preserves its macro/visual limitations. Original source files and
engine assignments stay under `private/`, outside blinded review files.

Review packets freeze both document hashes. Named `A`, `tie` or `B` choices are
append-only hash-chained events; revisions preserve older decisions. Use the
unscored draft-note action for partial drafts instead of inventing a scored pair.
The CLI equivalents are `packet`, `review` and `review-note` (`--help` lists
required attribution fields). No decision is inferred from a model score.

Human-review sharing is a separate destination scope: check exact assets, name
the recipient and granting researcher, then export. `export-review` also accepts
an explicit current sharing-store path. All selected packet assets require
current hash/recipient grants, checked again before final commit. Blinded exports
exclude operator journals, engine mappings, original paths and reviewer names;
content and writing style can still reveal identity. Revocation or Stop prevents
final export. Local comparison/inspection runs off the UI thread; Stop is checked
between bounded file/page operations and partial output remains inspectable.

## Verification limits

Offline tests exercise real import, approval, sharing, native dispatch, broker,
ledger, checkpoint, canonical-table, PDF review, export and human journal
interfaces while replacing HTTP/Docker/compilation with controlled fakes. A
synthetic PDF is an integration fixture, not evidence of a real TeX build. Tests
do not establish semantic correctness on arbitrary papers, source collection
validity, novelty, live model quality, upstream quality equivalence or superiority.

An explicitly authorized **21 November 2026 live developer pilot** additionally
ran both engines through real free-model requests, isolated Docker workers,
TeX compilation and rendered-PDF inspection on WSL2. Its findings and retained
failures are documented in `docs/2026-11-21-live-engine-evaluation.md` at the
repository root; evidence is under `output/live-engine-evaluation-20261121/`.
This does not turn the offline suite into a live benchmark or establish
publication quality. Each engine completed two of three initial cases; a later
adapted accuracy confirmation corrected missing title/abstract/citations, while
the native negative-trials retry still timed out. No human vote or verified
matched-engine study is claimed, and the final adapter has not been rerun on all
three cases. Windows desktop Docker transport and EXE execution remain untested.

The pilot explicitly used a 1,000,000-token allowance per case. This is the new
opt-in engine ceiling, **not** the CLI/UI default, which remains 100,000 tokens.
Prepared runtime manifests are machine-local output artifacts; bundled locks
remain unprepared. Complete usage, partial timeout receipts and judge usage are
reported separately; unknown total tokens and monetary cost remain null.

Frozen v1 hashes remain:

- cases: `2b700a8c17fa90e1b07c2e3ef65825dbc8c684087361f0077f1b455cd1f7ec0c`
- corpus: `297b0908877a45002aa37bbbfb4f511a46952261473040bedf666c1a273b12b0`
