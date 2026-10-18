# Pool comparison — Labs crew

Question (identical for every run):
> Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.
> 

Settings: `task_kind=research`, `budget_mode=eco`, `run_experiments=False`, `deep=False`, `max_papers=8`; code roles identical in every pool. Quality is the run's own peer-review score (an LLM judge inside the pipeline); token/error columns are measured, not judged. Each run's report is also exported to PDF at `runs/<pool>/08_report.pdf`.

| pool | status | calls | tokens | in | out | tok/call | sec | steps fail | words | refs | **reviewer** | nov | meth | clar | honest | dup § | cite focus |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| P1 · dots first (old pool) | ok | 19 | 109,409 | 45,108 | 64,301 | 5,758.4 | 515.1 | 0/46 | 1,325 | 4 | **36** | 8 | 10 | 10 | 8 | 0 | 46% |
| P2 · nemotron first (current pool) | ok | 21 | 114,930 | 39,291 | 75,639 | 5,472.9 | 1,008.4 | 2/51 | 3,339 | 8 | **48** | 9 | 10 | 11 | 18 | 10 | 26% |
| P3 · nemotron only (no dots) | ok | 26 | 134,941 | 61,485 | 73,456 | 5,190.0 | 912.7 | 4/54 | 2,173 | 8 | **61** | 8 | 14 | 15 | 24 | 0 | 29% |
| P4 · dots only (no nemotron) | ok | 17 | 95,369 | 44,451 | 50,918 | 5,609.9 | 449.4 | 0/46 | 1,012 | 10 | **33** | 10 | 10 | 8 | 5 | 0 | 77% |
| P5 · mixed (nemotron analyses, dots writes) | ok | 21 | 113,955 | 48,510 | 65,445 | 5,426.4 | 1,021.0 | 1/46 | 924 | 4 | **60** | 10 | 11 | 15 | 24 | 0 | 30% |

## Models actually used

- **P1 · dots first (old pool)** — `dots-3-note-preview:free` ×19
- **P2 · nemotron first (current pool)** — `nemotron-3.5-super-vl:free` ×14, `dots-3-note-preview:free` ×7
- **P3 · nemotron only (no dots)** — `nemotron-3.5-super-vl:free` ×16, `nemotron-3-ultra-550b-a55b:free` ×10
- **P4 · dots only (no nemotron)** — `dots-3-note-preview:free` ×17
- **P5 · mixed (nemotron analyses, dots writes)** — `nemotron-3.5-super-vl:free` ×15, `dots-3-note-preview:free` ×6

## Failures

- **P2 · nemotron first (current pool)**
  - `quan-ly`: OpenRouter is having issues on their side (502) — try again in a few minutes.
  - `tim-paper`: OpenRouter is having issues on their side (502) — try again in a few minutes.
- **P3 · nemotron only (no dots)**
  - `tim-paper`: OpenRouter is having issues on their side (502) — try again in a few minutes.
  - `critic`: OpenRouter is having issues on their side (502) — try again in a few minutes.
  - `y-tuong`: OpenRouter is having issues on their side (502) — try again in a few minutes.
  - `bao-cao`: AI returned no content.
- **P5 · mixed (nemotron analyses, dots writes)**
  - `verifier`: OpenRouter is having issues on their side (502) — try again in a few minutes.

## Reading

- **Best report** — P3 · nemotron only (no dots) (reviewer 61); worst P4 · dots only (no nemotron) (33).
- **Cheapest / fastest** — P4 · dots only (no nemotron): 95,369 tokens, 449.4s.
- **Most expensive** — P3 · nemotron only (no dots) (134,941 tokens).
- **Honesty** (the anti-hallucination subscore) — best P3 · nemotron only (no dots) (24), worst P4 · dots only (no nemotron) (5).
- **Citation mismatch** — P4 · dots only (no nemotron) points 77% of its in-text citations at one reference; the reviewer flagged it explicitly.
- **Reviewer identity matters as much as writer identity**: dots writing with a nemotron reviewer (P5) scores honesty 24, while dots reviewing its own text (P4) scores 5. The honesty gap is the reviewer catching — or missing — citation drift, not the writer alone.
- **Errors**: every failure was an OpenRouter 502 (provider side) or one empty reply that the fallback chain recovered from; P1/P4 ran in a quiet window and hit none. Treat the error column as provider weather, not a model property.

## How to read this

- **tokens** = prompt + completion across every request; `in`/`out` split.
- **steps fail** = pipeline steps that reported `ok=False` (429s, empty replies, parse failures) — the closest thing to an error rate.
- **reviewer** = the run's own peer-review total (novelty + method + clarity + honesty); the subscores are shown. This is an LLM judge, not a human, but it is the pipeline's built-in quality gate and it caught real defects (duplicated sections, citation mismatches).
- **dup §** = duplicate section headings the writer emitted; **cite focus** = share of in-text citations pointing at the single most-cited reference (high = citation mismatch, e.g. every claim attributed to one paper).
- One run per pool: paper retrieval is live and varies between runs, so differences under ~10% are noise.
