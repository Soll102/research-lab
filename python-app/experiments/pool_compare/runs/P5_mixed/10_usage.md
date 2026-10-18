# Token & request report

**Question:** Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

Run `run-20261018-190305` · status **ok** · started `20261018-190305` · 4 papers

## Totals

| requests | wall time | tokens | input | output | reasoning | avg/request |
|---:|---:|---:|---:|---:|---:|---:|
| 21 | 17m 01s | 113,955 | 48,510 | 65,445 | 25,514 | 5,426 |

Reasoning is **39.0% of output** — it is already counted inside output, so it is not added on top of the totals.

## By model

| model | calls | tokens | share |
|---|---:|---:|---:|
| `nvidia/nemotron-3.5-super-vl:free` | 15 | 67,762 | 59.5% |
| `dots-studio/dots-3-note-preview:free` | 6 | 46,193 | 40.5% |

## By stage

| stage | calls | tokens | seconds |
|---|---:|---:|---:|
| `verifier` | 5 | 36,385 | 249.8 |
| `critic` | 2 | 17,858 | 259.4 |
| `bao-cao` | 14 | 15,325 | 41.9 |
| `phan-bien` | 4 | 11,080 | 127.0 |
| `de-xuat` | 1 | 8,568 | 85.4 |
| `tim-paper` | 4 | 6,847 | 261.9 |
| `chung-cu` | 3 | 4,906 | 16.1 |
| `tong-hop-cao` | 1 | 4,463 | 14.0 |
| `tong-hop` | 1 | 3,773 | 22.0 |
| `y-tuong` | 1 | 2,317 | 27.2 |
| `du-lieu` | 1 | 1,364 | 4.2 |
| `quan-ly` | 1 | 1,069 | 43.4 |
| `tang` | 8 | 0 | 0.0 |

_All figures come from this run's own `run.json`; nothing is shared with other runs or with the AI chat page._
