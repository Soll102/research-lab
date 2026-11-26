# PaperWritingBench — AI Labs writing-quality evaluation

This integrates the **official 200-paper PaperWritingBench dataset**, not the
small synthetic LabsResearchBench fixtures. The primary outcome is independent,
blinded **human writing preference**. Software tests, citation identities, section
presence and word count do not become writing-quality scores.

## Dataset and split

- Official release: [yiwen-song/PaperWritingBench](https://huggingface.co/datasets/yiwen-song/PaperWritingBench).
- Pinned revision: `fbcfcafd042184ca954954b08dfcb92bd7942b51`.
- Archive: 1,143,836,074 bytes; SHA-256
  `02c1a7d2e23996e37761d004ddf5cea03c7a51a490f32d617334a329aee2da7d`.
- Metadata/card Git blobs are checked too. Inputs come from 100 CVPR 2025 and
  100 ICLR 2025 papers; their ideas/logs are **LLM-reconstructed**, not original
  notebooks or independently validated experimental measurements.
- The fixed default development pilot selects **10 papers per venue** by a
  deterministic hash ranking. The remaining **180 papers** form a separate
  held-out split. Choose the split before generation; do not tune on held-out
  outputs. This public-paper split cannot rule out pretraining contamination.

Import selects only `idea_sparse.md`, `idea_dense.md`, and `experimental_log.md`.
ZIP traversal, links, duplicates, oversized inputs and changed bytes are refused.
Original PDFs, figures and upstream citation-judge annotations stay out of writer
and blinded reviewer inputs. The card declares Apache-2.0; this integration does
not independently verify/relicense the original paper PDFs or figures.

## Offline preparation

From the repository root:

```powershell
# Explicit dataset download (~1.14 GB); no model/provider credential access.
python python-app/benchmarks/paper_writing/benchmark.py fetch --cache python-app/benchmarks/paper_writing/cache

# Freeze the 20-paper development pilot. Use fresh output paths.
python python-app/benchmarks/paper_writing/benchmark.py prepare --cache python-app/benchmarks/paper_writing/cache --output python-app/benchmarks/paper_writing/results/pilot-inputs
python python-app/benchmarks/paper_writing/benchmark.py validate python-app/benchmarks/paper_writing/results/pilot-inputs

# Freeze the other 180 papers with the same default seed/pilot size.
python python-app/benchmarks/paper_writing/benchmark.py prepare --cache python-app/benchmarks/paper_writing/cache --split heldout --output python-app/benchmarks/paper_writing/results/heldout-inputs
```

Frozen metadata, card, raw materials and selection manifest remain inspectable.
Fetch interruption retains partial downloads rather than overwriting them; select
a fresh cache path for a new download. Existing study/report paths are immutable.

## Live generation — separately authorized

`run` refuses to access credentials or create outputs without **`--live`**.
Prepare a frozen source bank for every selected case. Its JSON shape is:

```json
{
  "cvpr2025-<selected-id>": [
    {
      "id": "supporting-source-id",
      "title": "Actual retrieved title",
      "authors": ["Actual author"],
      "url": "https://primary-source.example/paper",
      "published": "2024-01-01",
      "abstract": "Exact retrieved abstract text, not a generated summary.",
      "snapshot_scope": "official_abstract"
    }
  ]
}
```

The example is a **schema illustration**, not real source evidence. Use actual
retrieved records, not placeholders. `licensed_fulltext`/`licensed_fulltext_excerpt`
require `extended` text and a declared `license`. Bank keys must exactly match the
selected cases; use repeated `--case ID` to run a subset. A curator must exclude
the original target paper, including alternative identifiers. Literal target IDs
and evaluator fields are refused, but bibliographic aliases/content are not
semantically authenticated by the importer.

Providing the bank explicitly permits those texts to enter the selected provider.
No automatic discovery, gold-source projection, original-paper attachment or
fallback author is used. Freeze the same bank for both writing variants.

```powershell
# These commands consume live model quota; do not run as offline verification.
python python-app/benchmarks/paper_writing/benchmark.py run --live --study python-app/benchmarks/paper_writing/results/pilot-inputs --sources my-frozen-sources.json --variant labs --output python-app/benchmarks/paper_writing/results/labs-pilot
python python-app/benchmarks/paper_writing/benchmark.py run --live --study python-app/benchmarks/paper_writing/results/pilot-inputs --sources my-frozen-sources.json --variant single-pass --output python-app/benchmarks/paper_writing/results/single-pilot
```

Defaults: 3,000-word target, 100,000 tokens, 80 requests, 90 seconds/model step,
900 seconds/case, temperature 0.7, configured free Super VL model. An explicitly
selected larger allowance is recorded, never silently substituted. Each case has
its own persistent production ledger. Retry/new output is a new attempt; this
integration does not reset a saved budget via resume.
Generation failures remain in receipts and cause a nonzero CLI exit. A successful
`draft_written` outcome still does not establish manuscript completeness or quality.

The adapter invokes the real **`Crew.stage8_report()`** with attached idea/log
files, article-quality checks, source evidence and experiments disabled. The
single-pass variant explicitly disables deep writing after Crew construction.

**Current native-app limitation:** these unstructured logs do not acquire approved
numeric-registry status. Results retain `ran=False`, with no invented measurements.
The real writer may therefore omit empirical results or issue no-measurement
warnings. This is an app limitation for this task, not something the benchmark
hides by claiming an experiment ran. Human review should reflect the omission.
This adapter is not reproduction of the original PaperOrchestra configuration.

## Blinded human review

```powershell
python python-app/benchmarks/paper_writing/benchmark.py packet path/to/labs-pilot path/to/single-pilot --output path/to/paired-review
```

Ready pairs require two written Markdown drafts with a title and the required
section headings. These checks only establish packet eligibility, not good prose.
Failed/pending/incomplete cases remain in the selected coverage denominator.
Actual model identities, configuration, code/dependencies and input banks are
compared; mismatches stay descriptive rather than certified matching.

Packets use opaque pair IDs and venue-balanced A/B order. Give independent
reviewers only **`review/` plus `packet.json`**. Keep `private/`, run directories,
journals and variant mappings away from them. Content/style can still reveal the
approach; reviewers should not look up the original papers or use external judges.

Writing dimensions: clarity, logical flow, argumentation, literature synthesis,
evidence presentation and concision. Grounding is assessed **separately** against
the supplied log/source text, or explicitly marked unassessed. Rendered PDF layout,
original experiment validity, novelty and publication acceptance are not inferred.

Use at least two independent qualified reviewers per paper where feasible, retain
disagreement and adjudicate major factual disputes. Named CLI submissions do not
authenticate expertise or guarantee independence. Do not submit AI preferences as
human reviews.

Create a human assessment JSON with an overall `decision` (`A`, `tie`, `B`), an
`axes` object containing all six rubric names, `grounding`, and `notes`. Each axis
needs `decision`, `reason`, `excerpt_a`, and `excerpt_b` (20–400 exact draft
characters). Unassessed grounding contains only `decision: "unassessed"` and a
reason. Assessed grounding additionally needs both draft excerpts, `evidence_ref`
(`idea`, `experimental_log`, or a supplied source ID) and a literal `evidence_quote`.

```powershell
python python-app/benchmarks/paper_writing/benchmark.py review path/to/paired-review --pair PAIR_ID --assessment human-assessment.json --journal path/to/private-journal --reviewer "Named reviewer" --decided-at "2026-11-24T12:00:00Z"
python python-app/benchmarks/paper_writing/benchmark.py report path/to/paired-review --journal path/to/private-journal --output path/to/new-human-report
```

Review history is append-only/hash-bound. Revised votes replace the same named
reviewer's current vote, not multiply reviewer counts. Missing reviews, unsupported
grounding and stale packet bindings never turn into zero scores or inferred wins.

For larger studies, batch `packet` with repeated `--case ID` (maximum 128 ready
pairs/64 MiB). Aggregate compatible batches/repeats using repeated
`report --additional-packet PATH` with the same operator journal. Overlapping
production pairs, duplicate packets and mixed generation/split/density/config
protocols are refused. Repeated drafts and reviewer votes do not increase the
number of independent papers.

Reports retain completion/coverage, reviewer disagreement, per-axis preferences,
separate grounding, and production token/time accounting. The primary preference
uses equal paper weights, with ties worth one half. Descriptive 95% intervals use
a venue-stratified paper-cluster bootstrap on **reviewed papers only**; insufficient
within-venue replication yields no interval. No interval corrects selection bias,
memorization or non-independent reviewers. No automatic winner/readiness label is
issued. Monetary cost stays unknown without actual receipts.

## Verification and interpretation

```powershell
python -m pytest python-app/tests/test_paper_writing_benchmark.py -q
python -m pytest python-app/tests -q
```

Tests use synthetic archives and fake HTTP with real Crew/budget/review interfaces;
they verify contracts, not writing quality. Offline preparation of real inputs is
also not a completed quality evaluation: manuscripts and human votes remain absent.
Hashes check consistency, not signatures; they cannot authenticate wholly rewritten
bundles or reviewer identities. Paper-level intervals do not model every shared
topic/author dependency, and are not evidence of population-wide reliability.

[The PaperOrchestra study](https://arxiv.org/html/2604.05018v1#S5.SS4) reports weak
human–autorater correlation for literature review (Spearman 0.07–0.23). Its judge
scores do not validate our free-model judge, and its published system results do
not transfer to AI Labs. Human review is the primary writing-quality evidence here.
