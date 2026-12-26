"""Deterministic statistical analysis engine for Release v1.0 Step 09 (S09_STATISTICS).

Uses SciPy (`scipy.stats`) for real hypothesis testing, effect sizes, confidence intervals,
and multiple-testing correction so downstream report writing cites verified numbers rather
than LLM-estimated statistics.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from scipy import stats


class GroupSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: str
    n: int = Field(ge=1)
    mean: float
    std: float
    median: float
    iqr: float
    ci95_low: float
    ci95_high: float
    shapiro_p: float | None = None


class HypothesisTestResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_name: str
    comparison: str
    statistic: float
    p_value: float
    p_adjusted: float | None = None
    effect_size: float | None = None
    effect_size_name: str = ""
    significant_at_0_05: bool


class StatisticsReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_col: str
    group_col: str = ""
    total_rows: int = Field(ge=1)
    data_sha256: str = Field(min_length=64, max_length=64)
    groups: list[GroupSummary] = Field(default_factory=list)
    tests: list[HypothesisTestResult] = Field(default_factory=list)
    tables_markdown: str = ""
    summary: str = ""


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return num


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _cohens_d(a: list[float], b: list[float]) -> float | None:
    if len(a) < 2 or len(b) < 2:
        return None
    mean_a = sum(a) / len(a)
    mean_b = sum(b) / len(b)
    var_a = sum((x - mean_a) ** 2 for x in a) / (len(a) - 1)
    var_b = sum((x - mean_b) ** 2 for x in b) / (len(b) - 1)
    pooled = math.sqrt(((len(a) - 1) * var_a + (len(b) - 1) * var_b) / (len(a) + len(b) - 2))
    if pooled == 0.0:
        return 0.0
    return (mean_a - mean_b) / pooled


def _benjamini_hochberg(p_values: list[float]) -> list[float]:
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda item: item[1])
    adjusted = [0.0] * m
    running_min = 1.0
    for rank_rev, (orig_idx, pval) in enumerate(reversed(indexed)):
        rank = m - rank_rev
        adj = min(running_min, pval * m / rank)
        running_min = adj
        adjusted[orig_idx] = min(1.0, max(0.0, adj))
    return adjusted


def _summarize_group(name: str, values: list[float]) -> GroupSummary:
    n = len(values)
    sorted_vals = sorted(values)
    mean = sum(sorted_vals) / n
    if n > 1:
        var = sum((x - mean) ** 2 for x in sorted_vals) / (n - 1)
        std = math.sqrt(var)
        se = std / math.sqrt(n)
        t_crit = float(stats.t.ppf(0.975, df=n - 1))
        ci_low = mean - t_crit * se
        ci_high = mean + t_crit * se
    else:
        std = 0.0
        ci_low = mean
        ci_high = mean

    q25, med, q75 = stats.scoreatpercentile(sorted_vals, [25, 50, 75])
    shapiro_p: float | None = None
    if 3 <= n <= 5000 and std > 0.0:
        _, p_val = stats.shapiro(sorted_vals)
        shapiro_p = _round(float(p_val))

    return GroupSummary(
        group=name,
        n=n,
        mean=_round(mean),
        std=_round(std),
        median=_round(float(med)),
        iqr=_round(float(q75 - q25)),
        ci95_low=_round(ci_low),
        ci95_high=_round(ci_high),
        shapiro_p=shapiro_p,
    )


def _format_markdown(groups: list[GroupSummary], tests: list[HypothesisTestResult], metric_col: str) -> str:
    lines = [
        f"### Descriptive Statistics ({metric_col})",
        "",
        "| Group | n | Mean | SD | Median | IQR | 95% CI |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for g in groups:
        lines.append(
            f"| {g.group} | {g.n} | {g.mean:.4f} | {g.std:.4f} | {g.median:.4f} | {g.iqr:.4f} | "
            f"[{g.ci95_low:.4f}, {g.ci95_high:.4f}] |"
        )
    if tests:
        lines.extend([
            "",
            "### Hypothesis Tests",
            "",
            "| Test | Comparison | Statistic | p-value | FDR p-adj | Effect Size | Significant (α=0.05) |",
            "| --- | --- | ---: | ---: | ---: | --- | --- |",
        ])
        for t in tests:
            padj = f"{t.p_adjusted:.4g}" if t.p_adjusted is not None else "—"
            eff = f"{t.effect_size:.4f} ({t.effect_size_name})" if t.effect_size is not None else "—"
            sig = "Yes" if t.significant_at_0_05 else "No"
            lines.append(
                f"| {t.test_name} | {t.comparison} | {t.statistic:.4f} | {t.p_value:.4g} | {padj} | {eff} | {sig} |"
            )
    return "\n".join(lines)


def analyze_observations(
    rows: list[dict[str, Any]],
    *,
    metric_col: str,
    group_col: str = "",
    x_col: str = "",
) -> StatisticsReport:
    """Run deterministic descriptive + inferential statistics on tabular rows."""
    if not rows:
        raise ValueError("No observations provided for statistical analysis.")

    canonical = json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    data_sha256 = hashlib.sha256(canonical).hexdigest()

    grouped: dict[str, list[float]] = {}
    paired_x: list[float] = []
    paired_y: list[float] = []

    for row in rows:
        y_val = _safe_float(row.get(metric_col))
        if y_val is None:
            continue
        label = str(row.get(group_col, "all")).strip() if group_col else "all"
        grouped.setdefault(label or "all", []).append(y_val)
        if x_col:
            x_val = _safe_float(row.get(x_col))
            if x_val is not None:
                paired_x.append(x_val)
                paired_y.append(y_val)

    if not grouped:
        raise ValueError(f"Column '{metric_col}' contains no valid numeric observations.")

    group_names = sorted(grouped.keys())
    summaries = [_summarize_group(name, grouped[name]) for name in group_names]
    tests: list[HypothesisTestResult] = []

    if len(group_names) == 2:
        g1, g2 = group_names[0], group_names[1]
        v1, v2 = grouped[g1], grouped[g2]
        comp = f"{g1} vs {g2}"
        if len(v1) >= 2 and len(v2) >= 2:
            t_stat, t_p = stats.ttest_ind(v1, v2, equal_var=False)
            if not (math.isnan(t_stat) or math.isnan(t_p)):
                d_val = _cohens_d(v1, v2)
                tests.append(
                    HypothesisTestResult(
                        test_name="Welch t-test",
                        comparison=comp,
                        statistic=_round(float(t_stat)),
                        p_value=_round(float(t_p)),
                        effect_size=_round(d_val) if d_val is not None else None,
                        effect_size_name="Cohen's d" if d_val is not None else "",
                        significant_at_0_05=bool(t_p < 0.05),
                    )
                )
        if len(v1) >= 1 and len(v2) >= 1:
            u_stat, u_p = stats.mannwhitneyu(v1, v2, alternative="two-sided")
            tests.append(
                HypothesisTestResult(
                    test_name="Mann-Whitney U",
                    comparison=comp,
                    statistic=_round(float(u_stat)),
                    p_value=_round(float(u_p)),
                    significant_at_0_05=bool(u_p < 0.05),
                )
            )
    elif len(group_names) >= 3:
        arrays = [grouped[name] for name in group_names]
        comp = " vs ".join(group_names)
        if all(len(a) >= 2 for a in arrays):
            f_stat, f_p = stats.f_oneway(*arrays)
            if not (math.isnan(f_stat) or math.isnan(f_p)):
                tests.append(
                    HypothesisTestResult(
                        test_name="One-way ANOVA",
                        comparison=comp,
                        statistic=_round(float(f_stat)),
                        p_value=_round(float(f_p)),
                        significant_at_0_05=bool(f_p < 0.05),
                    )
                )
        kw_stat, kw_p = stats.kruskal(*arrays)
        if not (math.isnan(kw_stat) or math.isnan(kw_p)):
            tests.append(
                HypothesisTestResult(
                    test_name="Kruskal-Wallis H",
                    comparison=comp,
                    statistic=_round(float(kw_stat)),
                    p_value=_round(float(kw_p)),
                    significant_at_0_05=bool(kw_p < 0.05),
                )
            )

    if len(paired_x) >= 3:
        r_stat, r_p = stats.pearsonr(paired_x, paired_y)
        if not (math.isnan(r_stat) or math.isnan(r_p)):
            tests.append(
                HypothesisTestResult(
                    test_name="Pearson r",
                    comparison=f"{x_col} vs {metric_col}",
                    statistic=_round(float(r_stat)),
                    p_value=_round(float(r_p)),
                    effect_size=_round(float(r_stat)),
                    effect_size_name="r",
                    significant_at_0_05=bool(r_p < 0.05),
                )
            )
        rho_stat, rho_p = stats.spearmanr(paired_x, paired_y)
        if not (math.isnan(rho_stat) or math.isnan(rho_p)):
            tests.append(
                HypothesisTestResult(
                    test_name="Spearman rho",
                    comparison=f"{x_col} vs {metric_col}",
                    statistic=_round(float(rho_stat)),
                    p_value=_round(float(rho_p)),
                    effect_size=_round(float(rho_stat)),
                    effect_size_name="rho",
                    significant_at_0_05=bool(rho_p < 0.05),
                )
            )

    if tests:
        adj = _benjamini_hochberg([t.p_value for t in tests])
        for test_item, p_adj in zip(tests, adj):
            test_item.p_adjusted = _round(p_adj)
            test_item.significant_at_0_05 = bool(p_adj < 0.05)

    tables_md = _format_markdown(summaries, tests, metric_col)
    sig_count = sum(1 for t in tests if t.significant_at_0_05)
    summary = (
        f"Analyzed {sum(g.n for g in summaries)} observations across {len(summaries)} group(s) "
        f"for '{metric_col}'; {len(tests)} inferential test(s) run ({sig_count} significant after FDR)."
    )

    return StatisticsReport(
        metric_col=metric_col,
        group_col=group_col,
        total_rows=sum(g.n for g in summaries),
        data_sha256=data_sha256,
        groups=summaries,
        tests=tests,
        tables_markdown=tables_md,
        summary=summary,
    )


def analyze_csv(
    csv_path: str | Path,
    *,
    metric_col: str,
    group_col: str = "",
    x_col: str = "",
) -> StatisticsReport:
    path = Path(csv_path)
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    return analyze_observations(rows, metric_col=metric_col, group_col=group_col, x_col=x_col)
