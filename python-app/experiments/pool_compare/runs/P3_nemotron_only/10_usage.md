# Token & request report

**Question:** Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

Run `run-20261018-184022` · status **ok** · started `20261018-184022` · 4 papers

## Totals

| requests | wall time | tokens | input | output | reasoning | avg/request |
|---:|---:|---:|---:|---:|---:|---:|
| 26 | 15m 13s | 134,941 | 61,485 | 73,456 | 26,577 | 5,190 |

Reasoning is **36.2% of output** — it is already counted inside output, so it is not added on top of the totals.

## By model

| model | calls | tokens | share |
|---|---:|---:|---:|
| `nvidia/nemotron-3.5-super-vl:free` | 16 | 79,382 | 58.8% |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | 10 | 55,559 | 41.2% |

## By stage

| stage | calls | tokens | seconds |
|---|---:|---:|---:|
| `verifier` | 6 | 57,205 | 339.0 |
| `bao-cao` | 18 | 19,536 | 243.7 |
| `phan-bien` | 4 | 13,772 | 87.8 |
| `critic` | 3 | 13,619 | 55.3 |
| `tim-paper` | 5 | 6,771 | 100.7 |
| `chung-cu` | 3 | 6,185 | 19.3 |
| `tong-hop-cao` | 1 | 5,240 | 25.7 |
| `tong-hop` | 1 | 3,869 | 21.2 |
| `de-xuat` | 1 | 3,680 | 28.5 |
| `y-tuong` | 2 | 2,640 | 28.2 |
| `du-lieu` | 1 | 1,426 | 14.4 |
| `quan-ly` | 1 | 998 | 6.2 |
| `tang` | 8 | 0 | 0.0 |

_All figures come from this run's own `run.json`; nothing is shared with other runs or with the AI chat page._
