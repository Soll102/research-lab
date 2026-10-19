# Token & request report

**Question:** Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

Run `run-20261019-204607` · status **ok** · started `20261019-204607` · 4 papers

## Totals

| requests | wall time | tokens | input | output | reasoning | avg/request |
|---:|---:|---:|---:|---:|---:|---:|
| 24 | 12m 23s | 141,904 | 81,452 | 60,452 | 9,488 | 5,913 |

Reasoning is **15.7% of output** — it is already counted inside output, so it is not added on top of the totals.

## By model

| model | calls | tokens | share |
|---|---:|---:|---:|
| `minimax/minimax-m3.1-flash:free` | 25 | 134,615 | 94.9% |

## By stage

| stage | calls | tokens | seconds |
|---|---:|---:|---:|
| `verifier` | 8 | 40,954 | 53.4 |
| `bao-cao` | 16 | 27,863 | 169.6 |
| `phan-bien` | 3 | 10,708 | 22.0 |
| `de-xuat` | 2 | 9,530 | 149.7 |
| `tong-hop-cao` | 1 | 8,914 | 44.6 |
| `critic` | 2 | 8,414 | 41.0 |
| `tim-paper` | 4 | 7,726 | 264.1 |
| `chung-cu` | 3 | 7,478 | 15.7 |
| `tong-hop` | 1 | 5,628 | 32.6 |
| `du-lieu` | 1 | 3,010 | 17.5 |
| `y-tuong` | 1 | 2,570 | 16.9 |
| `quan-ly` | 1 | 1,820 | 15.3 |
| `tang` | 8 | 0 | 0.0 |

> 25 model steps ran against 24 requests — **1 call(s) were retried** after an empty or truncated reply. The extra attempts are already inside the token total above (they are not counted twice); on `:free` models they cost rate-limit quota, not money.

_All figures come from this run's own `run.json`; nothing is shared with other runs or with the AI chat page._
