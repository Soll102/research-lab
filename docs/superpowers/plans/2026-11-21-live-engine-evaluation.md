# Live engine evaluation — 21 November 2026

Requested scope: follow the comparison recommendations in order and evaluate the
current implementation using real runtime/model evidence. Preserve the existing
mixed working tree; no automatic staging, commit, paid model, or private-input
upload. Use the existing exact free-model policy and synthetic/public fixtures.

## Ordered work

1. **Completed — runtime and provider preflight.** Check available isolation,
   Python/TeX dependencies, configured credential presence without disclosing it,
   and a bounded live model budget. Record unavailable components honestly.
2. **Completed — adaptation corrections.** Preserve pinned upstream bytes while
   versioning local changes for limitations, research cutoff, generation settings
   and whole-manuscript output limits. Add focused regression checks.
3. **Completed — real end-to-end smoke.** Prepare an isolated immutable worker when
   feasible; exercise actual model/refinement/TeX/PDF paths and retain failures.
4. **Completed — bounded pilot comparison (descriptive, not matched-certified).** Freeze inputs, models, source scope,
   budgets and output representation. Separate equal-configuration evidence from
   best-available configurations; do not label unmatched runs controlled.
5. **Completed — inspect outputs and report.** Review numeric/source/limitations
   fidelity, completion, real usage/time and layout. Keep model assessments distinct
   from human review; prepare reviewable artifacts without inventing human votes.

## Evidence and phase completion notes

### Phase 1 completed

Windows had no Docker/TeX. Ubuntu WSL2 was already installed. Explicitly installed
Ubuntu docker.io 29.1.3 and dependencies inside that distro; no Windows Desktop
installation or persistent user-group grant was made. Built an actual Python/TeX
base from the observed official Python repository digest, then built both isolated
workers offline. Prepared identities and exact tool/package versions are under
`output/live-engine-evaluation-20261121/runtime/`. This is WSL runtime readiness;
the Windows desktop process does not thereby acquire a native Docker executable.

OpenRouter authenticated preflight returned HTTP 200 and 1,000 remaining free
requests before this evaluation. Eight configured free IDs were in the live
catalog. The first actual Super VL call passed through production transport with
temperature/JSON options and zero-price provider caps: one request, 60 actual
tokens, complete usage receipt. Only a synthetic probe was sent.

### Phase 2 completed

Preserved original upstream bytes. Added the missing pinned `utils/prompt_utils.py`
and its verified SHA-256, exposing a gap in the earlier fake-worker tests. The
worker image now imports the actual entire agent/writer graph at build time.
Versioned local adaptation overrides the anti-limitations instruction, carries
project/date cutoff, rejects date-ambiguous/future discovery candidates, forwards
validated temperature/JSON options through broker/Crew/HTTP, and permits bounded
whole-paper responses beyond the old 8,192-token ceiling. Mutable image tags remain
refused; exact locally built image IDs are now accepted as immutable bases.

Focused regression evidence: 77 tests and 18 subtests passed. An initial failure
was a test fixture changing a cutoff after its inventory had been signed; rebuilt
the fixture in the correct order rather than weakening the production binding.
Evidence: `output/live-engine-evaluation-20261121/focused-tests.xml`.

### Phase 3 completed — real execution exposed additional defects

The first real TeX smoke correctly produced a PDF, but host validation falsely
rejected normal unresolved citations from the initial pass. Validation now requires
the final-pass log and checks that log, retaining the full transcript. The second
real compile passed. The interactive pipe also needed `read1()` rather than a
4096-byte blocking read; a real small-request subprocess test covers this.

Live adapted attempts exposed dropped canonical markers, an unescaped internal
marker in prose and planned-but-unprovided figure references. Added explicit
canonical blocks, one accounted structural repair, narrow literal escaping,
disabled plotting-plan normalization and staged-figure validation. Originals and
failed attempts remain intact. The first completed adapted accuracy case used
16 actual requests / 69,307 tokens / 183.544 seconds, including real reflections,
fresh TeX compilation and a two-page PDF.

The native path exposed support-ID schema ambiguity and a 9,000-word default in
the common engine wrapper. Added precise IDs and validation before binding, a
shared declared 3,000-word target, and explicit generation settings. A 100,000-token
native attempt exhausted its allowance. The CLI/UI default remains 100,000;
opt-in engine ceilings now allow 1,000,000 for multimodal/pilot work, preserving
the conservative media reservation and separate request/time caps.

### Phase 4 completed — retain failures and distinguish configurations

Three synthetic families were explicitly selected: accuracy, failed/adverse trials,
and Vietnamese materials with English output. Writer/reflection model was the
same live-catalogued free Super VL ID; the extended profile used at most 40
requests, 1,000,000 token allowance, 90 seconds/step, 900 seconds/project.

An initial native cohort failed all three cases on short abstracts. The wrapper
was not enabling article-quality mode, and approved-results writing was not
honoring its abstract-after-body contract. Corrected that configuration/order.
The subsequent native cohort completed accuracy and multilingual; negative trials
failed on a model timeout with incomplete actual-token usage. Adapted completed
accuracy and negative trials; multilingual failed. These are observed developer
pilot outcomes, not statistically independent scientific studies. Preparatory
code revisions differ; no matched-engine certificate or human vote is claimed.

### Phase 5 completed — output inspection and explicit confirmation

Real PDF inspection found an adapted placeholder title, absent abstract and empty
citation map despite supplied excerpt sources. Upstream rejected sources lacking
an abstract. The compatibility bridge now explicitly labels full-text excerpts
without presenting them as abstracts, preserves source scope, avoids invented
venues, and stages title/abstract/body/bibliography placeholders for completion.
A fresh confirmation completed with the correction: 16 real requests, 78,984
actual tokens, 177.391 seconds, two PDF pages, 1,016 extracted words, an abstract
and two cited sources, with no overfull warning. Its short length and unbalanced
table placement remain quality findings. A native negative-trials retry failed
again on a model timeout; it is separate from the initial-cohort failure.

Independent grading uses the distinct free Ultra model on the same extracted-PDF
representation with its own ledger. One grader initialization error made zero
requests and is retained; the corrected explicit grading attempt is separate.
Invalid grader output is unassessed, not replaced with a score. PDF render QA uses
the installed Poppler tool and direct page inspection. No human judgment is
invented; human review remains pending.

Direct Poppler-render inspection covered all 15 pages across five completed
PDFs. Native outputs still expose internal provenance/raw JSON and poor wide
tables; multilingual has visible value/unit overlap. The old adapted negative
case clips a generated table, duplicates canonical tables and prints `None`.
These outputs are retained as evaluation evidence, not polished deliverables.

The latest confirmation pair was frozen and verified: one pair, zero human
decisions, `matched_engine_study_verified=false` with host/models/review/settings
mismatches. Three of five complete PDFs have accepted uncalibrated independent
assessments; two invalid grading outputs remain unassessed. No winner is claimed.

All 17 production attempts account for 137 requests; independent grading adds
9 and the probe adds 1. The provider postflight reports 147 used / 853 remaining,
matching the local request ledgers. Known settled usage totals 839,342 tokens;
two timeout receipts leave the true actual-token total unknown. Monetary cost
was not measured and remains null. No labs-prefixed container remained running.

Final software checks: 881 passed, 2 skipped (Windows symlink privileges),
18 subtests passed, 168.15 seconds. `git diff --check` reports no whitespace
errors. The detailed report, assumptions, output findings, reproduction commands
and ordered remaining backlog are in `docs/2026-11-21-live-engine-evaluation.md`.
The bounded evaluation is complete; broader scientific validation, final-version
multicase reruns, layout fixes and Windows desktop/EXE readiness remain open.
