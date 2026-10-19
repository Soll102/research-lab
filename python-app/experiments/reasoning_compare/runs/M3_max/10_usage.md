# Token & request report

**Question:** Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

Run `run-20261019-211807` · status **ok** · started `20261019-211807` · 4 papers

## Totals

| requests | wall time | tokens | input | output | reasoning | avg/request |
|---:|---:|---:|---:|---:|---:|---:|
| 37 | 10m 11s | 188,698 | 122,171 | 66,527 | 12,231 | 5,100 |

Reasoning is **18.4% of output** — it is already counted inside output, so it is not added on top of the totals.

## By model

| model | calls | tokens | share |
|---|---:|---:|---:|
| `minimax/minimax-m3.1-flash:free` | 37 | 188,698 | 100.0% |

## By stage

| stage | calls | tokens | seconds |
|---|---:|---:|---:|
| `verifier` | 21 | 92,071 | 132.4 |
| `bao-cao` | 16 | 29,077 | 129.6 |
| `phan-bien` | 4 | 10,493 | 16.5 |
| `tong-hop-cao` | 1 | 9,640 | 49.2 |
| `chung-cu` | 3 | 9,570 | 20.9 |
| `critic` | 2 | 7,830 | 29.2 |
| `tim-paper` | 4 | 7,611 | 137.6 |
| `tong-hop` | 1 | 6,901 | 47.6 |
| `de-xuat` | 1 | 5,598 | 34.0 |
| `quan-ly` | 1 | 3,871 | 27.0 |
| `y-tuong` | 1 | 3,350 | 24.3 |
| `du-lieu` | 1 | 2,686 | 13.8 |
| `tang` | 8 | 0 | 0.0 |

_All figures come from this run's own `run.json`; nothing is shared with other runs or with the AI chat page._
