# Token & request report

**Question:** Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

Run `run-20261018-182334` · status **ok** · started `20261018-182334` · 4 papers

## Totals

| requests | wall time | tokens | input | output | reasoning | avg/request |
|---:|---:|---:|---:|---:|---:|---:|
| 21 | 16m 48s | 114,930 | 39,291 | 75,639 | 29,874 | 5,473 |

Reasoning is **39.5% of output** — it is already counted inside output, so it is not added on top of the totals.

## By model

| model | calls | tokens | share |
|---|---:|---:|---:|
| `nvidia/nemotron-3.5-super-vl:free` | 14 | 75,428 | 65.6% |
| `dots-studio/dots-3-note-preview:free` | 7 | 39,502 | 34.4% |

## By stage

| stage | calls | tokens | seconds |
|---|---:|---:|---:|
| `verifier` | 3 | 37,647 | 282.9 |
| `bao-cao` | 18 | 17,763 | 286.2 |
| `phan-bien` | 4 | 17,739 | 108.3 |
| `critic` | 2 | 16,579 | 140.4 |
| `tim-paper` | 5 | 6,424 | 106.4 |
| `de-xuat` | 1 | 5,393 | 44.4 |
| `tong-hop-cao` | 1 | 3,687 | 16.6 |
| `chung-cu` | 3 | 3,587 | 7.9 |
| `tong-hop` | 1 | 2,170 | 19.4 |
| `du-lieu` | 1 | 1,511 | 12.9 |
| `quan-ly` | 3 | 1,256 | 14.5 |
| `y-tuong` | 1 | 1,174 | 7.6 |
| `tang` | 8 | 0 | 0.0 |

_All figures come from this run's own `run.json`; nothing is shared with other runs or with the AI chat page._
