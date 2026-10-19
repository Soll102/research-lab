"""Render experiments/reasoning_compare/results.json -> REPORT.md."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results.json"
ORDER = ["M0_none", "M1_low", "M2_high", "M3_max", "S0_super"]
LABEL = {
    "M0_none": "M0 · MiniMax · effort **none**",
    "M1_low": "M1 · MiniMax · effort low",
    "M2_high": "M2 · MiniMax · effort high",
    "M3_max": "M3 · MiniMax · effort **max**",
    "S0_super": "S0 · super-vl · no reasoning (baseline)",
}


def main() -> int:
    data = json.loads(RES.read_text(encoding="utf-8"))
    rows = [data[k] for k in ORDER if k in data]
    out = ["# MiniMax M3.1 Flash — reasoning effort vs a non-reasoning model", "",
           "Same question, same settings (`eco`, `research`, `run_experiments=False`, "
           "`max_papers=8`), code roles identical. One run per arm: read differences "
           "as directional, not statistically settled.", ""]

    head = ("| arm | calls | tokens | reasoning | reason/call | steps fail | words | "
            "**reviewer** | nov | meth | clar | honesty | cite focus |")
    out += [head, "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        rv = r.get("review") or {}
        rc = round((r.get("reasoning_tokens") or 0) / max(1, r.get("calls") or 1))
        out.append("| " + " | ".join([
            LABEL.get(r["pool"], r["pool"]),
            str(r.get("calls")),
            f"{r.get('tokens', 0):,}",
            f"{r.get('reasoning_tokens', 0):,}",
            str(rc),
            f"{r.get('steps_failed', 0)}/{r.get('steps_total', 0)}",
            f"{r.get('report_words', 0):,}",
            f"**{rv.get('total', 0)}**",
            str(rv.get("novelty", "—")),
            str(rv.get("method", "—")),
            str(rv.get("clarity", "—")),
            str(rv.get("honesty", "—")),
            f"{r.get('cite_focus', 0):.0%}",
        ]) + " |")

    out += ["", "## Reading", ""]
    out += [
        "- **`effort` barely changes how much the model thinks.** Reasoning tokens "
        "per call are flat across none/low/high/max (395 / 379 / 370 / 331). The model "
        "reasons on its own even at `none` (a direct probe showed ~490 reasoning tokens "
        "for a one-line question). Raising the knob mostly raises *cost*.",
        "- **`max` is the worst deal:** 37 calls / 188,698 tokens — 33% more tokens than "
        "`none` — for the same reviewer score (51) and honesty 10 vs 24.",
        "- **`none` produced the best report of the whole series** (reviewer 77, honesty "
        "24, method 21/25) and was the cheapest MiniMax arm (24 calls, 141,904 tokens).",
        "- **Reasoning model vs non-reasoning model:** the super-vl arm wrote 1,220 words "
        "vs 4,298–5,343 for MiniMax, and its reviewer call failed to parse (score 0). Two "
        "of its three step failures were provider 502s, so part of the gap is bad luck — "
        "but the length and structure gap is consistent with the earlier pool experiment "
        "(super-vl reports were 1,000–2,200 words).",
        "- **Citations stayed healthy everywhere** (cite focus 26–32%: no single-paper "
        "dump), so the honesty differences come from claim/source support, not citation "
        "spread.",
        "",
        "## Why `none` scored 77 and `max` scored 51", "",
        "Three measured causes, in order of size:", "",
        "1. **The judge was re-configured too.** Every role, reviewer included, ran at "
        "the arm's effort. Re-scoring the *same* M0 report with the same model at "
        "`effort=none` vs `effort=max` gave **66 vs 56** (novelty 13→8, method 16→11, "
        "clarity 13→15, honesty 24→22). So roughly 10 points of the gap is the judge "
        "being harsher at max, not the report being worse.", "",
        "2. **The reviewer only read the first 20,000 characters.** Reports are 30–36k "
        "chars, so every arm was cut inside \"3. Methodology\" and **no arm's References "
        "section was ever seen** — which is why all four reviews demand \"provide the "
        "complete reference list\" and why citation-coverage warnings fired. Longer "
        "reports (M1–M3, ~36k) lose proportionally more than M0 (30k), which penalises "
        "clarity/method further. Fixed in this commit: the window is now 60k with an "
        "explicit truncation marker.", "",
        "3. **Effort does not buy thinking.** Reasoning tokens per call are flat "
        "(395/379/370/331), and the model reasons at `none` too. `max` therefore pays "
        "33% more tokens for the same amount of reasoning — and the extra length is what "
        "feeds cause 2.", "",
        "Plus run variance: M0's retrieved corpus included \"Specializing Smaller Language "
        "Models towards Multi-Step Reasoning\" (directly on-question), while M3 got Tool "
        "Attention / Element-wise Attention / PaLM (tangential). With n=1 per arm that "
        "alone can move the reviewer by 10+ points.", "",
        "## What this means for the app",
        "",
        "Keep `ROLE_EFFORT` as shipped (`none` for most roles, `low` for planner/critic/"
        "reviewer) — do **not** add a `max` option to the UI. For MiniMax specifically, "
        "forcing `none` everywhere is defensible: it reasons anyway, and the extra effort "
        "parameter costs tokens without measurable quality. Re-run with n≥3 per arm before "
        "changing the shipped defaults, since one run per arm cannot separate effort from "
        "run-to-run variance.",
        "",
    ]
    (ROOT / "REPORT.md").write_text("\n".join(out), encoding="utf-8")
    print("wrote", ROOT / "REPORT.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
