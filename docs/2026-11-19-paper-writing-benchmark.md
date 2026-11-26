# Targeted literature discovery, manuscript writing and LabsPaperBench

Implemented on 19 November 2026 against the current working tree. Existing local changes and historical experiment artifacts were retained.

## Resulting behavior

Evidence-first Labs uses a search plan before literature collection in Eco, Balanced and Premium modes. The plan connects the question and supplied notes to method themes, background and named dependencies. Query retrieval is concurrent and bounded. Candidate metadata is returned by source adapters, not invented by an LLM. Selection requires explicit relevance, excludes metadata-only records and preserves thematic coverage without provider quotas. A cutoff can be supplied by Python callers and survives resume.

`01a_literature_plan.json`, `01b_pool.json` and `01i_citation_map.json` retain the plan, candidates, exclusions and selected-source scope. Metadata returned by an API, frozen benchmark sources and user-supplied inputs have distinct identity labels. These labels are not independent scientific verification.

The manuscript outline now includes a research story. Each writing part receives a mechanism/comparability brief and source scope. Related work is organized by approaches; incompatible evaluations cannot establish a universal ranking. The abstract is written after the body and assembled first. Scoped revisions receive the same editorial policy and citation map. Updated writing/revision fingerprints preserve old archives without reusing them under a new contract. Honest limitations remain required.

## Benchmark design

[LabsPaperBench](../python-app/benchmarks/labs/README.md) has ten cases and eight authentic frozen arXiv abstracts. Four topics have matched sparse/detailed notes; negative cases test missing evidence and unsupported superiority. Gold mandatory references and probes are withheld from the writer and independent judge.

Tracks isolate writing, frozen-corpus discovery and the production DAG. A single-pass ablation uses the same model, inputs and finalizer. Manifest/config/source hashes allow reproducibility. Failed cases stay in coverage. Missing judge results stay null. Judge findings use addressable literal manuscript/source spans, with one corrective turn; this validates provenance of the assessment, not its semantic correctness.

The comparison tool checks matched settings and creates counterbalanced A/B manuscripts, question/material context and an unfilled human rubric. Existing human decisions cannot be overwritten. Raw prompts and live run outputs are excluded from Git under `python-app/benchmarks/labs/results/`.

## Observed live smoke tests

All rows below use the **attention-sparse** case and `nvidia/nemotron-3.5-super-vl:free`. This is one development case, not a full-suite performance result.

| Track / variant | Outcome | Words | Production requests | Must-cite recall |
|---|---|---:|---:|---:|
| Writing / Labs | Draft written | 4,063 | 8 | 1.00 |
| Writing / single pass | Draft written | 1,236 | 1 | 1.00 |
| Discovery / Labs | Literature synthesis completed | 815 | 3 | 1.00 |
| Pipeline / Labs | Failed at verifier | 0 | 7 | 0.00 for the missing article |

The writing target was 3,000 words. The first implementation remains sensitive to model length adherence. The longer draft is not automatically better. Both written drafts had no out-of-range individual/grouped citation indices, no named-reference issues, no language issues and no exact duplicate paragraphs in the benchmark diagnostics.

The fixed-model pipeline could not obtain a usable subsequent verifier response under its run-local selection/circuit state. Its error, checkpoint and partial evidence artifacts were retained. The benchmark fixes model choice for comparability; ordinary Labs runs use role-based fallback. A failed pipeline does not count as a completed article.

Initial independent reviews failed literal quotation validation and were retained without a score. The evaluator was then changed to select exact span references. Later valid reviews by `nvidia/nemotron-3-ultra-550b-a55b:free` scored both drafts 100/100. Such equal, inflated-looking grades provide no evidence of a quality gain. They demonstrate that a valid source binding does not calibrate a model's editorial judgment. Human A/B review and additional matched cases are still needed.

Actual local result folders:

```text
python-app/benchmarks/labs/results/
  20261119-labs-writing/
  20261119-single-pass-writing/
  20261119-labs-discovery/
  20261119-labs-pipeline/
  20261119-comparison-final/review/
```

## Software validation

The full regression suite passed **530 tests and 18 subtests** in 104.97 seconds. After the final comparison/error-reporting adjustments, **29 focused discovery/writing/benchmark tests** passed. Coverage includes cutoff precision, resume, source-map rebinding, stop propagation, explicit relevance, abstract order, grouped citations, failed-case accounting, invalid judge scores/quotes/references and protected human decisions. Compilation, whitespace checks and local README links passed.

The README banner was rendered and visually checked. Typography is outlined from the bundled Lato font so the SVG does not depend on reader-installed fonts; Lato is distributed under the [OFL](../python-app/assets/fonts/Lato-OFL.txt).

## Scope and remaining work

This change builds a working development benchmark and improves the production discovery/writing flow. It does not certify publication readiness, independent experiment validity or superiority over PaperOrchestra. The frozen corpus contains abstracts, not complete papers. Live provider coverage, unpublished materials, full-text interpretation, calibrated judges and broader human evaluation remain separate measurements. The existing general LaTeX exporter is unchanged.
