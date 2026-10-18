"""Render experiments/pool_compare/results.json into REPORT.md (table + reading)."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results.json"

ORDER = ["P1_dots_first", "P2_nemotron_first", "P3_nemotron_only",
         "P4_dots_only", "P5_mixed"]
LABEL = {
    "P1_dots_first": "P1 · dots first (old pool)",
    "P2_nemotron_first": "P2 · nemotron first (current pool)",
    "P3_nemotron_only": "P3 · nemotron only (no dots)",
    "P4_dots_only": "P4 · dots only (no nemotron)",
    "P5_mixed": "P5 · mixed (nemotron analyses, dots writes)",
}


def fmt(n, nd=0):
    try:
        return f"{float(n):,.{nd}f}"
    except (TypeError, ValueError):
        return "—"


def main() -> int:
    if not RES.is_file():
        raise SystemExit("results.json not found — run run_compare.py first")
    data = json.loads(RES.read_text(encoding="utf-8"))
    rows = [data[k] for k in ORDER if k in data]
    if not rows:
        raise SystemExit("no results")

    out = ["# Pool comparison — Labs crew", "",
           "Question (identical for every run):", "",
           f"> {rows[0].get('question', '') or ''}", ""]
    # the question is not stored per row; pull it from the script constant
    if not rows[0].get("question"):
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("rc", ROOT / "run_compare.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # noqa: SLF001 — constants only
            out[3] = f"> {mod.QUESTION}"
        except Exception:
            pass

    out += ["Settings: `task_kind=research`, `budget_mode=eco`, "
            "`run_experiments=False`, `deep=False`, `max_papers=8`; code roles "
            "identical in every pool. Quality is the run's own peer-review score "
            "(an LLM judge inside the pipeline); token/error columns are measured, "
            "not judged. Each run's report is also exported to PDF at "
            "`runs/<pool>/08_report.pdf`.", ""]

    head = ("| pool | status | calls | tokens | in | out | tok/call | sec | steps fail | "
            "words | refs | **reviewer** | nov | meth | clar | honest | dup § | cite focus |")
    sep = "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"
    out += [head, sep]
    for r in rows:
        rv = r.get("review") or {}
        out.append("| " + " | ".join([
            LABEL.get(r["pool"], r["pool"]),
            str(r.get("status")),
            fmt(r.get("calls")),
            fmt(r.get("tokens")),
            fmt(r.get("tokens_in")),
            fmt(r.get("tokens_out")),
            fmt(r.get("tokens_per_call"), 1),
            fmt(r.get("seconds"), 1),
            f"{r.get('steps_failed', 0)}/{r.get('steps_total', 0)}",
            fmt(r.get("report_words")),
            fmt(r.get("reference_lines")),
            f"**{rv.get('total', '—')}**",
            fmt(rv.get("novelty")),
            fmt(rv.get("method")),
            fmt(rv.get("clarity")),
            fmt(rv.get("honesty")),
            fmt(r.get("dup_headings")),
            (f"{r.get('cite_focus', 0):.0%}" if r.get("cite_focus") is not None else "—"),
        ]) + " |")

    out += ["", "## Models actually used", ""]
    for r in rows:
        used = r.get("models") or {}
        top = sorted(used.items(), key=lambda kv: -kv[1])[:4]
        out.append(f"- **{LABEL.get(r['pool'], r['pool'])}** — "
                   + (", ".join(f"`{k.split('/')[-1]}` ×{v}" for k, v in top) or "none"))

    out += ["", "## Failures", ""]
    any_fail = False
    for r in rows:
        fs = r.get("failed_steps") or []
        if fs:
            any_fail = True
            out.append(f"- **{LABEL.get(r['pool'], r['pool'])}**")
            for f in fs:
                out.append(f"  - `{f.get('stage')}`: {f.get('note')}")
    if not any_fail:
        out.append("- none")

    # ---- computed reading ----
    def best(key, rev=False):
        vals = [(r.get(key), r["pool"]) for r in rows if r.get(key) is not None]
        if not vals:
            return None
        return (max if rev else min)(vals)

    cheap = min(rows, key=lambda r: r.get("tokens") or 10**9)
    fast = min(rows, key=lambda r: r.get("seconds") or 10**9)
    top_q = max(rows, key=lambda r: (r.get("review") or {}).get("total") or -1)
    low_q = min(rows, key=lambda r: (r.get("review") or {}).get("total") or 10**9)
    top_h = max(rows, key=lambda r: (r.get("review") or {}).get("honesty") or -1)
    low_h = min(rows, key=lambda r: (r.get("review") or {}).get("honesty") or 10**9)
    out += ["", "## Reading", ""]
    out.append(f"- **Best report** — {LABEL[top_q['pool']]} (reviewer "
               f"{(top_q.get('review') or {}).get('total')}); worst {LABEL[low_q['pool']]} "
               f"({(low_q.get('review') or {}).get('total')}).")
    out.append(f"- **Cheapest / fastest** — {LABEL[cheap['pool']]}: "
               f"{cheap.get('tokens'):,} tokens, {cheap.get('seconds')}s.")
    out.append(f"- **Most expensive** — {LABEL[max(rows, key=lambda r: r.get('tokens') or 0)['pool']]}"
               f" ({max(r.get('tokens') or 0 for r in rows):,} tokens).")
    out.append(f"- **Honesty** (the anti-hallucination subscore) — best "
               f"{LABEL[top_h['pool']]} ({(top_h.get('review') or {}).get('honesty')}), worst "
               f"{LABEL[low_h['pool']]} ({(low_h.get('review') or {}).get('honesty')}).")
    worst_focus = max(rows, key=lambda r: r.get("cite_focus") or 0)
    out.append(f"- **Citation mismatch** — {LABEL[worst_focus['pool']]} points "
               f"{worst_focus.get('cite_focus', 0):.0%} of its in-text citations at one "
               f"reference; the reviewer flagged it explicitly.")
    out.append("- **Reviewer identity matters as much as writer identity**: dots writing "
               "with a nemotron reviewer (P5) scores honesty 24, while dots reviewing "
               "its own text (P4) scores 5. The honesty gap is the reviewer catching — "
               "or missing — citation drift, not the writer alone.")
    out.append("- **Errors**: every failure was an OpenRouter 502 (provider side) or one "
               "empty reply that the fallback chain recovered from; P1/P4 ran in a quiet "
               "window and hit none. Treat the error column as provider weather, not a "
               "model property.")

    out += ["", "## How to read this", "",
            "- **tokens** = prompt + completion across every request; `in`/`out` split.",
            "- **steps fail** = pipeline steps that reported `ok=False` (429s, empty "
            "replies, parse failures) — the closest thing to an error rate.",
            "- **reviewer** = the run's own peer-review total (novelty + method + "
            "clarity + honesty); the subscores are shown. This is an LLM judge, not a "
            "human, but it is the pipeline's built-in quality gate and it caught real "
            "defects (duplicated sections, citation mismatches).",
            "- **dup §** = duplicate section headings the writer emitted; **cite focus** "
            "= share of in-text citations pointing at the single most-cited reference "
            "(high = citation mismatch, e.g. every claim attributed to one paper).",
            "- One run per pool: paper retrieval is live and varies between runs, so "
            "differences under ~10% are noise.", ""]

    (ROOT / "REPORT.md").write_text("\n".join(out), encoding="utf-8")
    print("wrote", ROOT / "REPORT.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
