# Replication pipeline repair — 7 November 2026

The MT-Bench attempts from 6 November stopped before execution. The first had a malformed method-review total; the corrected retry stopped on a truncated method revision. Both also exposed source/context defects. The independent reference replication remains separate from Labs output.

## Changes

- Accept `full_text` as an alias for `extended`, preserve supplied source text and requested arXiv versions, and retrieve relevant source passages for literature synthesis. Known off-topic judgments cannot fill source-count or role quotas.
- Verify frozen input hashes and give short protocols/source excerpts priority over repetitive dataset rows. Include the full snapshot manifest and bounded file context in every model role, including coder, writer and evidence. Save context coverage alongside the snapshots.
- Remove blanket held-out-split requirements. Archived-data recalculation with no fitting follows the supplied cohort, canonical model ordering, tie rules, denominators and resampling unit.
- Keep the complete approved method through `spec_text` and code generation. Bind method approval to the frozen input manifest and verify bytes before generating code.
- Compute reviewer totals from finite component scores. Preserve the reported total when it differs. A malformed or inconsistent `OK` requires a fresh consistent review; an adverse verdict or outstanding finding cannot disappear during format repair.
- Increase design/revision output budgets, bound schema repair, save each truncated response, and try another model after an accounted larger-output retry. Partial output never completes a node.
- Recognize nested measurement tables. Explicit `ERROR:` or Python traceback output prevents execution success even with exit code zero or a later `DONE: ok`; retain raw results and diagnostics.
- Validate coder replies as standalone Python and apply the sandbox's static policy before committing an experiment file. Fabricated shell tool-call markup and invalid/forbidden code trigger accounted model fallback; rejected replies are retained in `context/invalid-response-*.md`.
- Preserve supplied descriptive uncertainty controls even when no model is fitted. The designer, method reviewer and reviser explicitly retain resampling count, seed, grouping and dependence requirements.
- Canonicalize method designs to their six declared fields and five controls. Scientific corrections and falsification criteria must be inside those fields; raw replies remain available. The critic performs the current approval decision and scores actual compute cost, so a pending approval cannot become its own prerequisite. Its payload excludes stale approval state and earlier duplicate designs.
- Isolate method review as `pre_code_generation`: review implementability of the current plan, with verification counts and input metadata. Omit generated memory and synthesis prose that can misrepresent earlier work as a current implementation. Missing code or measurements are expected at this stage; actual conformance is checked later.
- Review actual generated code for implementation conformance before execution. Assign every method/control plus frozen paths, computed-output provenance and runtime integrity; require one anchored result per requirement. Repair at most twice and re-review each changed program. Bind approval to the code, method, protocol and input hashes in `04c_code_conformance.json`; retain all review/code attempts.
- Apply Python validation and conformance review to runtime repairs. Rebuild each attempt's input files from the immutable snapshots with fresh hash checks. Failed code cannot contaminate later input copies, and a repair cannot substitute expected targets for measured results.
- Add an explicit retry from design or experiment for current-workflow long runs. Archive superseded checkpoints, code/results and article caches with hashes; retain valid predecessor receipts and rerun the selected node and its dependants. Current execution permission must still be supplied.
- Move to workflow v3. Old checkpoints remain readable but cannot resume with incompatible completed discovery/design nodes. Start a new run with the saved source/input files.

## Verification

Regression files: `test_replication_sources.py`, `test_replication_context.py`, `test_replication_protocol.py`, `test_replication_execution.py`, plus existing pipeline, long-run and UI checks. Tests use isolated storage and mocked transport.

WSL preflight passed with the configured free-model endpoint, isolated execution user and required scientific Python packages. A fresh live retry is recorded under `python-app/experiments/replication_study/study-20261106-mtbench/runs/run-20261107-091401-paper-replication`.

That first v3 attempt reached method approval but the coder returned Bash tool-call markup rather than Python. The sandbox correctly blocked it. Its proposed method also omitted the specified question-level bootstrap. These observations led to the coder validation and explicit uncertainty/retry repairs above. The active retry restarts at design; the failed attempt's artifacts are preserved separately under `context/retries/`.

Harness retry example:

```powershell
python -I python-app/experiments/replication_study/run_lab.py --workspace python-app/experiments/replication_study/study-20261106-mtbench --question-file notes/question.md --seed-paper sources/seed_paper_lab.json --input notes/protocol.md --input sources/paper_excerpt.txt --input data/human_votes.csv --input data/gpt4_votes.csv --max-papers 1 --budget-mode eco --resume-run python-app/experiments/replication_study/study-20261106-mtbench/runs/run-20261107-091401-paper-replication --retry-from design
```

Final full-suite verification after batched, canonical-reference conformance and repair changes: **363 passed, 18 subtests passed** in 120.60 seconds. `compileall` and `git diff --check` also passed. The legacy UI fixture now stops/drains startup workers before assigning selected-news inputs, avoiding a test-only startup race.

The observed live outcome is recorded below after verification. Pipeline completion, successful process exit and internal review do not certify scientific correctness or publication readiness.

## Follow-up: attached reference import failure

The reference-guided run `run-20261107-112457-paper-replication` stopped during code repair because both coder candidates imported `reference_experiment` from the attached source snapshot. Attached Python files are not installed sandbox modules. The static scanner correctly rejected those candidates before execution. Its reviewer had also incorrectly demanded a module import instead of the authorized inline reuse.

The generation, conformance review/repair and runtime repair prompts now share a source-reuse rule: copy authorized reference functions into the standalone experiment, retain attribution, and calculate measurements from the real frozen datasets. Conformance reviewers compare the inlined implementation with the source and distinguish isolated unit controls from fabricated study data. Article writing and workflow-managed file retention remain responsibilities of their respective later stages.

Coder validation failures now supply their exact bounded diagnostic to the next accounted model while retaining the complete original method and input context. The rejected candidate remains in `context/invalid-response-*.md`; the import allowlist and execution scan are unchanged.

Regression validation: **366 passed, 18 subtests passed** in 122.45 seconds, followed by **79 targeted tests passed** after the reviewer prompt adjustment. Compilation and `git diff --check` passed. WSL preflight verified the isolated user and required scientific packages. The live retry starts at `experiment`, retaining nine completed predecessor nodes and archiving superseded outputs under `context/retries/20261107T100754832268Z-19f54d1a/`.

Subsequent attempts exposed false pre-execution findings and missing review fields. The conformance reviewer now distinguishes repeated votes by different experts from duplicate identities, traces actual executable code instead of speculating about unseen records, and receives a larger answer budget with low reasoning effort. A malformed conformance response receives at most one accounted correction with the exact validator diagnostic before model fallback. The preserving validator retains adverse findings through that formatting correction.

Resume can reuse a saved standalone program only when an incomplete first conformance review is bound to the same code, approved method and frozen inputs, and no recorded batch/candidate contains an adverse finding. It still performs a fresh complete review before execution. Changed code/methods, scientific rejection and exhausted repairs do not qualify. The final regression suite for these changes passed **372 tests and 18 subtests** in 117.84 seconds; targeted validation passed **96 tests**.

The raw-data audit independently rechecked 19 source hashes, 5,755 vote-orientation cases and all eight counts/bootstrap intervals; it found zero duplicate expert identities. `python-app/experiments/replication_study/review_notes/verify_labs_run.py` separately checks a completed Labs run against fresh calculations from released JSONL, including execution input hashes, conformance/code binding, exclusions, coverage and shared question-bootstrap intervals. It does not import or execute the generated program.

The continued reference-guided Labs run passed all **16 conformance checks** on its saved code, then ran successfully in the isolated **WSL** backend with exit code **0**. Its eight measured counts matched the paper/notebook targets. Fresh JSONL verification also passed every count, percentage, exclusion, question-coverage and bootstrap-bound comparison, plus source/frozen/execution input hashes and the code-to-approval binding. Evidence is saved in the run's `05_results.json`, `04c_code_conformance.json` and `lab_independent_verification.json`. This is an aided reference-guided result, not an unaided implementation.

The downstream writer exposed a separate continuation defect: it repeated all accepted Related Work paragraphs, so exact-duplicate removal left only a heading. Continuation prompts now include the full accepted portion of the current section. Section validation runs inside the accounted model-fallback loop, giving the next model the contract diagnostic before repeated prose can be committed. Existing accepted writing remains unchanged. Targeted writing, article, conformance and resume tests passed **162 tests**; the legacy deep-writer fixture was updated to honor the validator callback.

The resumed pipeline completed with **`needs_review`**, an empty execution-error field and a saved `08_report.md`. It reused the existing measurements and accepted writing, completed all sections, and performed its bounded article revision/review. The internal article score is **55/100** with **5 of 12 selected claim checks needing attention**; the draft is not publication-ready. These editorial/evidence findings remain visible in the review/readiness artifacts and are separate from the verified eight-cell numerical replication.

Final software validation: **373 tests and 18 subtests passed** in 112.85 seconds. Compilation and `git diff --check` passed. An independent verifier negative check rejected an intentionally altered in-memory numerator while leaving the saved run untouched.
