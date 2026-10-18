"""Token & request accounting for one Labs run.

Written after `run.json` so the numbers are final — writing the report itself
spends tokens, so anything measured before that point is guaranteed low.

Source of truth is `run.json` (written by `Crew.run`), not the token chart and
not `budget.BUDGET`: the chart and BUDGET are both *day-cumulative across the
whole app*, so chatting with the AI page while a crew run is in flight would
leak into a run-scoped report.

Note on the two totals: `tokens` counts prompt + completion, and
`reasoning_tokens` is a *subset of* the completion half. Never add them
together — that double-counts. They are reported side by side instead.
"""

from __future__ import annotations

__all__ = ["build_usage", "render_md"]


def _n(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _clock(seconds: float) -> str:
    s = int(round(float(seconds or 0)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {sec:02d}s"
    if m:
        return f"{m}m {sec:02d}s"
    return f"{sec}s"


def build_usage(summary: dict) -> dict:
    """Turn a `run.json` summary into a structured usage report.

    Tolerates partial/empty input: a crashed run still has a summary, and the
    report must still be readable ("we spent nothing" is worth knowing).
    """
    summary = summary or {}
    steps = [s for s in (summary.get("steps") or []) if isinstance(s, dict)]
    calls = _n(summary.get("calls"))
    tokens = _n(summary.get("tokens"))

    tok_in = _n(summary.get("tokens_in"))
    tok_out = _n(summary.get("tokens_out"))
    # Older runs predate the input/output split; fall back to the total so the
    # report never claims the arithmetic adds up when it does not.
    split_known = bool(tok_in or tok_out)
    if not split_known:
        tok_out = tokens

    by_model: dict[str, dict] = {}
    by_stage: dict[str, dict] = {}
    model_steps = 0
    for st in steps:
        model = (st.get("model") or "").strip()
        stage = (st.get("stage") or "").strip() or "(unknown)"
        tok = _n(st.get("tokens"))
        model_steps += 1 if model else 0
        for key, bucket in ((model, by_model), (stage, by_stage)):
            if not key and bucket is by_model:
                continue  # a stage without a model is not an LLM call
            row = bucket.setdefault(key, {"key": key, "calls": 0, "tokens": 0,
                                          "seconds": 0.0})
            row["calls"] += 1
            row["tokens"] += tok
            row["seconds"] += float(st.get("seconds") or 0)

    models_meta = summary.get("models") or {}
    def _rank(r):
        return (-r["tokens"], r["key"])
    models = sorted((r for r in by_model.values()), key=_rank)
    stages = sorted((r for r in by_stage.values()), key=_rank)

    reasoning = _n(summary.get("reasoning_tokens"))
    return {
        "run": {
            "id": summary.get("id", ""),
            "question": summary.get("question", ""),
            "ts": summary.get("ts", ""),
            "status": summary.get("status", ""),
            "error": summary.get("error", ""),
            "papers": _n(summary.get("papers")),
        },
        "totals": {
            "calls": calls,
            "tokens": tokens,
            "tokens_in": tok_in,
            "tokens_out": tok_out,
            "reasoning_tokens": reasoning,
            "reasoning_share": (round(100.0 * reasoning / tokens, 1)
                                if tokens else 0.0),
            "avg_per_call": int(round(tokens / calls)) if calls else 0,
            "seconds": round(float(summary.get("seconds") or 0), 1),
        },
        "input_output_split_recorded": split_known,
        "by_model": models,
        "by_stage": stages,
        "retries": {
            "model_steps": model_steps,
            "requests": calls,
            "retried": max(0, model_steps - calls),
        },
        "models_declared": models_meta if isinstance(models_meta, dict) else {},
    }


def _pct(part: int, whole: int) -> str:
    if not whole:
        return "0.0"
    return f"{100.0 * part / whole:.1f}"


def render_md(u: dict) -> str:
    u = u or {}
    run, tot = u.get("run") or {}, u.get("totals") or {}
    models = u.get("by_model") or []
    stages = u.get("by_stage") or []
    ret = u.get("retries") or {}

    L: list[str] = ["# Token & request report", ""]
    if run.get("question"):
        L += [f"**Question:** {run['question']}", ""]
    meta = [f"Run `{run.get('id') or '(unknown)'}`"]
    if run.get("status"):
        meta.append(f"status **{run['status']}**")
    if run.get("ts"):
        meta.append(f"started `{run['ts']}`")
    if run.get("papers") is not None:
        meta.append(f"{run['papers']} papers")
    L += [" · ".join(meta), ""]
    if run.get("error"):
        L += [f"> **Error:** `{run['error']}`", ""]

    L += ["## Totals", "",
          "| requests | wall time | tokens | input | output | reasoning | avg/request |",
          "|---:|---:|---:|---:|---:|---:|---:|",
          f"| {tot.get('calls', 0)} | {_clock(tot.get('seconds', 0))} "
          f"| {tot.get('tokens', 0):,} | {tot.get('tokens_in', 0):,} "
          f"| {tot.get('tokens_out', 0):,} | {tot.get('reasoning_tokens', 0):,} "
          f"| {tot.get('avg_per_call', 0):,} |", ""]
    L += [f"Reasoning is **{_pct(tot.get('reasoning_tokens', 0), tot.get('tokens_out', 0))}% "
          "of output** — it is already counted inside output, so it is not added "
          "on top of the totals.", ""]
    if not u.get("input_output_split_recorded"):
        L += ["> This run predates input/output accounting; the whole total is "
              "shown as output.", ""]

    if models:
        L += ["## By model", "",
              "| model | calls | tokens | share |", "|---|---:|---:|---:|"]
        for r in models:
            L.append(f"| `{r['key']}` | {r['calls']} | {r['tokens']:,} "
                     f"| {_pct(r['tokens'], tot.get('tokens', 0))}% |")
        L.append("")

    if stages:
        L += ["## By stage", "",
              "| stage | calls | tokens | seconds |", "|---|---:|---:|---:|"]
        for r in stages:
            L.append(f"| `{r['key']}` | {r['calls']} | {r['tokens']:,} "
                     f"| {r['seconds']:.1f} |")
        L.append("")

    if ret.get("retried"):
        L += [f"> {ret['model_steps']} model steps ran against {ret['requests']} "
              f"requests — **{ret['retried']} call(s) were retried** after an empty or "
              "truncated reply. The extra attempts are already inside the token "
              "total above (they are not counted twice); on `:free` models they "
              "cost rate-limit quota, not money.", ""]
    L += ["_All figures come from this run's own `run.json`; nothing is shared "
          "with other runs or with the AI chat page._", ""]
    return "\n".join(L)