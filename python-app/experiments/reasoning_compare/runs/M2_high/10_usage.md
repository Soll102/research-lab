# Token & request report

**Question:** Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

Run `run-20261019-210936` · status **ok** · started `20261019-210936` · 4 papers

## Totals

| requests | wall time | tokens | input | output | reasoning | avg/request |
|---:|---:|---:|---:|---:|---:|---:|
| 26 | 8m 31s | 129,393 | 77,060 | 52,333 | 9,616 | 4,977 |

Reasoning is **18.4% of output** — it is already counted inside output, so it is not added on top of the totals.

## By model

| model | calls | tokens | share |
|---|---:|---:|---:|
| `minimax/minimax-m3.1-flash:free` | 26 | 129,393 | 100.0% |

## By stage

| stage | calls | tokens | seconds |
|---|---:|---:|---:|
| `verifier` | 11 | 41,596 | 74.4 |
| `bao-cao` | 16 | 30,659 | 138.8 |
| `phan-bien` | 4 | 10,366 | 15.5 |
| `critic` | 2 | 9,941 | 39.2 |
| `tong-hop-cao` | 1 | 8,180 | 33.2 |
| `tim-paper` | 4 | 7,997 | 165.4 |
| `chung-cu` | 3 | 6,879 | 15.9 |
| `tong-hop` | 1 | 4,630 | 26.4 |
| `y-tuong` | 1 | 3,475 | 25.6 |
| `du-lieu` | 1 | 2,880 | 16.7 |
| `quan-ly` | 1 | 2,790 | 21.5 |
| `tang` | 8 | 0 | 0.0 |

_All figures come from this run's own `run.json`; nothing is shared with other runs or with the AI chat page._
