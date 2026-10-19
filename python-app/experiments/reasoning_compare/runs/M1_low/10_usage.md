# Token & request report

**Question:** Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

Run `run-20261019-205831` · status **ok** · started `20261019-205831` · 4 papers

## Totals

| requests | wall time | tokens | input | output | reasoning | avg/request |
|---:|---:|---:|---:|---:|---:|---:|
| 29 | 11m 04s | 162,779 | 103,366 | 59,413 | 11,002 | 5,613 |

Reasoning is **18.5% of output** — it is already counted inside output, so it is not added on top of the totals.

## By model

| model | calls | tokens | share |
|---|---:|---:|---:|
| `minimax/minimax-m3.1-flash:free` | 29 | 162,779 | 100.0% |

## By stage

| stage | calls | tokens | seconds |
|---|---:|---:|---:|
| `verifier` | 13 | 64,615 | 76.7 |
| `bao-cao` | 17 | 30,731 | 130.2 |
| `chung-cu` | 3 | 11,219 | 27.9 |
| `phan-bien` | 4 | 10,171 | 17.0 |
| `critic` | 2 | 9,979 | 45.5 |
| `tong-hop-cao` | 1 | 8,152 | 60.9 |
| `tim-paper` | 4 | 7,821 | 225.0 |
| `de-xuat` | 1 | 6,673 | 47.6 |
| `tong-hop` | 1 | 5,558 | 36.4 |
| `y-tuong` | 1 | 3,109 | 23.3 |
| `du-lieu` | 1 | 2,872 | 18.7 |
| `quan-ly` | 1 | 1,879 | 16.1 |
| `tang` | 8 | 0 | 0.0 |

_All figures come from this run's own `run.json`; nothing is shared with other runs or with the AI chat page._
