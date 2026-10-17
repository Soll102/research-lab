"""Statistical summary of experiment metrics (AutoResearchClaw stage 14 equivalent).

The experiment prints `KEY: value` lines and a `RESULT_JSON:` line. This module
normalizes those into `{name: {mean, std, n}}`, computes a 95% confidence
interval, renders a markdown table, and draws a comparison chart with error bars.

No LLM calls. matplotlib is optional: if it is missing (or rendering fails), the
table is still produced and `chart` stays None.
"""
from __future__ import annotations

import math
from pathlib import Path

Z95 = 1.96  # normal approximation; documented in the table caption


def _num(v):
    """Best-effort float from a scalar/string; None when not numeric."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else None
    if isinstance(v, str):
        s = v.strip().rstrip("%")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def normalize_metric(v) -> dict | None:
    """One metric value -> {mean, std, n}. Accepts scalar, list of runs, or a stats dict."""
    if isinstance(v, dict):
        mean = _num(v.get("mean", v.get("value")))
        if mean is None:
            return None
        std = _num(v.get("std", v.get("stdev"))) or 0.0
        n = int(_num(v.get("n", v.get("count"))) or 1)
        return {"mean": mean, "std": max(0.0, std), "n": max(1, n)}
    if isinstance(v, (list, tuple)):
        vals = [x for x in (_num(i) for i in v) if x is not None]
        if not vals:
            return None
        n = len(vals)
        mean = sum(vals) / n
        if n > 1:
            var = sum((x - mean) ** 2 for x in vals) / (n - 1)
            return {"mean": mean, "std": math.sqrt(var), "n": n}
        return {"mean": mean, "std": 0.0, "n": 1}
    x = _num(v)
    return None if x is None else {"mean": x, "std": 0.0, "n": 1}


def parse_metrics(results: dict) -> dict[str, dict]:
    """Normalize `results["metrics"]` (which may itself be nested)."""
    raw = (results or {}).get("metrics") or {}
    if isinstance(raw, dict) and isinstance(raw.get("metrics"), dict):
        raw = raw["metrics"]
    out: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if str(k).upper() == "ERROR":
            continue
        norm = normalize_metric(v)
        if norm:
            out[str(k)] = norm
    return out


def ci95(mean: float, std: float, n: int) -> tuple[float, float]:
    if n <= 1 or std <= 0:
        return mean, mean
    half = Z95 * std / math.sqrt(n)
    return mean - half, mean + half


def summarize(metrics: dict[str, dict]) -> list[dict]:
    rows = []
    for name, m in metrics.items():
        lo, hi = ci95(m["mean"], m["std"], m["n"])
        rows.append({"name": name, "mean": m["mean"], "std": m["std"],
                     "n": m["n"], "lo": lo, "hi": hi})
    return rows


def _fmt(x: float) -> str:
    if abs(x) >= 100:
        return f"{x:,.1f}"
    return f"{x:.3f}".rstrip("0").rstrip(".")


def to_markdown_table(rows: list[dict]) -> str:
    if not rows:
        return ""
    lines = ["| Metric | Mean | 95% CI | Std | n |", "|---|---|---|---|---|"]
    for r in rows:
        ci = (f"{_fmt(r['mean'])}" if r["n"] <= 1 or r["std"] <= 0
              else f"{_fmt(r['lo'])} – {_fmt(r['hi'])}")
        lines.append(f"| `{r['name']}` | {_fmt(r['mean'])} | {ci} | "
                     f"{_fmt(r['std'])} | {r['n']} |")
    return "\n".join(lines)


def chart(rows: list[dict], out_path) -> str | None:
    """Bar chart with error bars. Returns the path written, or None."""
    if not rows:
        return None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None
    try:
        names = [r["name"] for r in rows][:12]
        means = [r["mean"] for r in rows][:12]
        errs = [r["std"] for r in rows][:12]
        fig, ax = plt.subplots(figsize=(max(4.0, 1.1 * len(names)), 3.2), dpi=140)
        xs = range(len(names))
        ax.bar(list(xs), means, yerr=errs, capsize=4, color="#378ADD",
               edgecolor="#185FA5", linewidth=0.6)
        ax.set_xticks(list(xs))
        ax.set_xticklabels(names, rotation=25 if len(names) > 4 else 0,
                           ha="right" if len(names) > 4 else "center", fontsize=8)
        ax.set_ylabel("value")
        ax.set_title("Measured metrics (error bars = std)", fontsize=9)
        ax.grid(axis="y", alpha=0.25, linewidth=0.5)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        fig.tight_layout()
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(p)
        plt.close(fig)
        return str(p)
    except Exception:
        return None


def build(results: dict, out_dir) -> dict:
    """Compute the stats bundle and write `stats.png` + `05b_stats.md`."""
    rows = summarize(parse_metrics(results))
    table = to_markdown_table(rows)
    chart_path = chart(rows, Path(out_dir) / "stats.png") if rows else None
    if table:
        caption = ("_95% CI uses the normal approximation (mean ± 1.96·std/√n); "
                   "n = independent runs reported by the experiment._")
        md = "# Metric summary\n\n" + table + "\n\n" + caption + "\n"
        try:
            (Path(out_dir) / "05b_stats.md").write_text(md, encoding="utf-8")
        except Exception:
            pass
    return {"rows": rows, "table": table, "chart": chart_path}


def unverified_numbers(report: str, rows: list[dict]) -> list[str]:
    """Decimal or percent numbers in the report that do not match any measured metric.

    Conservative on purpose: integers (years, section numbers, counts) are ignored,
    so only `12.5`, `68.1%` style values are checked.
    """
    import re
    if not rows:
        return []
    allowed = set()
    for r in rows:
        for v in (r["mean"], r["std"], r["lo"], r["hi"]):
            for s in (f"{v:.3f}", f"{v:.2f}", f"{v:.1f}", f"{v * 100:.1f}",
                      f"{v * 100:.2f}", f"{v * 100:.0f}"):
                allowed.add(s.rstrip("0").rstrip("."))
                allowed.add(s)
    seen = []
    for m in re.finditer(r"(?<![\w.])(\d+\.\d+)\s*%?", report or ""):
        tok = m.group(1)
        if tok not in allowed and tok.rstrip("0").rstrip(".") not in allowed:
            if tok not in seen:
                seen.append(tok)
    return seen[:8]
