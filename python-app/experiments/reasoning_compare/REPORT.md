# MiniMax M3.1 Flash — reasoning effort vs a non-reasoning model

Same question, same settings (`eco`, `research`, `run_experiments=False`, `max_papers=8`), code roles identical. One run per arm: read differences as directional, not statistically settled.

| arm | calls | tokens | reasoning | reason/call | steps fail | words | **reviewer** | nov | meth | clar | honesty | cite focus |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| M0 · MiniMax · effort **none** | 24 | 141,904 | 9,488 | 395 | 1/51 | 4,298 | **77** | 17 | 21 | 15 | 24 | 29% |
| M1 · MiniMax · effort low | 29 | 162,779 | 11,002 | 379 | 0/57 | 5,343 | **43** | 10 | 16 | 9 | 8 | 32% |
| M2 · MiniMax · effort high | 26 | 129,393 | 9,616 | 370 | 0/53 | 5,133 | **51** | 15 | 18 | 10 | 8 | 28% |
| M3 · MiniMax · effort **max** | 37 | 188,698 | 12,231 | 331 | 0/64 | 5,057 | **51** | 14 | 17 | 10 | 10 | 26% |
| S0 · super-vl · no reasoning (baseline) | 31 | 108,658 | 0 | 0 | 3/57 | 1,220 | **0** | — | — | — | — | 27% |

## Reading

- **`effort` barely changes how much the model thinks.** Reasoning tokens per call are flat across none/low/high/max (395 / 379 / 370 / 331). The model reasons on its own even at `none` (a direct probe showed ~490 reasoning tokens for a one-line question). Raising the knob mostly raises *cost*.
- **`max` is the worst deal:** 37 calls / 188,698 tokens — 33% more tokens than `none` — for the same reviewer score (51) and honesty 10 vs 24.
- **`none` produced the best report of the whole series** (reviewer 77, honesty 24, method 21/25) and was the cheapest MiniMax arm (24 calls, 141,904 tokens).
- **Reasoning model vs non-reasoning model:** the super-vl arm wrote 1,220 words vs 4,298–5,343 for MiniMax, and its reviewer call failed to parse (score 0). Two of its three step failures were provider 502s, so part of the gap is bad luck — but the length and structure gap is consistent with the earlier pool experiment (super-vl reports were 1,000–2,200 words).
- **Citations stayed healthy everywhere** (cite focus 26–32%: no single-paper dump), so the honesty differences come from claim/source support, not citation spread.

## What this means for the app

Keep `ROLE_EFFORT` as shipped (`none` for most roles, `low` for planner/critic/reviewer) — do **not** add a `max` option to the UI. For MiniMax specifically, forcing `none` everywhere is defensible: it reasons anyway, and the extra effort parameter costs tokens without measurable quality. Re-run with n≥3 per arm before changing the shipped defaults, since one run per arm cannot separate effort from run-to-run variance.
