"""Descriptive summaries of approved observations from a verified registry."""
from __future__ import annotations

from decimal import Context, localcontext
from statistics import median

from .research_results import CONDITIONS as _CONDITIONS, decimal_value

_MAX_ROWS = 1000
_MAX_DIGITS = 256
_MAX_EXPONENT = 10000
_INTEGER_LIMIT = 10 ** _MAX_DIGITS
_FIELDS = ("experiment_id", "method", "dataset", "split", "metric", "unit", "direction", "aggregation")
_REGRESSION = ("input_sha256", "parameters_sha256", "recipe_sha256", "image_digest",
               "feature", "target", "seed", "test_percent")


def exact_median(values):
    # Align extreme allowed exponents and halve the middle pair without rounding.
    with localcontext(Context(prec=2 * _MAX_EXPONENT + _MAX_DIGITS + 2)):
        return str(median(values)) if values else None


def _attributes(data, names):
    values = tuple(data.get(name) for name in names)
    for value in values:
        if value is None or (isinstance(value, str) and len(value) <= 1000):
            continue
        if type(value) is not int or not 0 <= value < _INTEGER_LIMIT:
            raise ValueError("Invalid observation attributes.")
    return values


def comparison_key(row):
    """Use the same grouping rules for exploratory views and verified summaries."""
    fields = tuple(row.get(name) for name in _FIELDS)
    for name, value in zip(_FIELDS, fields):
        if name == "unit" and value in (None, ""):
            continue
        if not isinstance(value, str) or len(value) > 1000 or not value.strip():
            raise ValueError("Invalid observation " + name + ".")
    if row["direction"] not in ("higher", "lower", "none") or row["aggregation"] not in (
            "raw", "mean", "median", "count_ratio"):
        raise ValueError("Unknown direction or aggregation.")
    conditions = row.get("conditions", {})
    if not isinstance(conditions, dict) or len(conditions) > len(_CONDITIONS) or conditions.keys() - set(_CONDITIONS):
        raise ValueError("Invalid observation conditions.")
    # Two jobs can share a dataset label and seed but target different columns.
    binding = row.get("binding", {})
    location = binding.get("location", {}) if isinstance(binding, dict) else None
    if not isinstance(location, dict):
        raise ValueError("Invalid observation binding.")
    fixed = location.get("fixed_regression")
    if fixed is not None and not isinstance(fixed, dict):
        raise ValueError("Invalid fixed regression metadata.")
    regression = _attributes(fixed, _REGRESSION) if fixed is not None else None
    denominator = None
    if row["aggregation"] == "count_ratio":
        denominator = row.get("denominator")
        if type(denominator) is not int or not 0 < denominator < _INTEGER_LIMIT:
            raise ValueError("Invalid ratio denominator.")
    # Unknown units cannot establish a common scale.
    unscaled_id = row["id"] if not (row.get("unit") or "").strip() else None
    return fields, _attributes(conditions, _CONDITIONS), regression, denominator, unscaled_id


def _id(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 64 or not value.strip():
        raise ValueError("Invalid observation ID.")
    return value


def summarize(observations, approved_ids) -> list[dict]:
    """Count approved records in registry order, without assuming independent runs.

    Callers verify approval against the registry and inventory before selecting
    IDs. Failed and excluded rows remain visible but never supply numeric values.
    """
    if not isinstance(observations, (list, tuple)) or len(observations) > _MAX_ROWS:
        raise ValueError("Invalid observation list or too many observations.")
    if not isinstance(approved_ids, (list, tuple, set, frozenset)) or len(approved_ids) > _MAX_ROWS:
        raise ValueError("Invalid approval selection.")
    approved = {_id(value) for value in approved_ids}
    if len(approved) != len(approved_ids):
        raise ValueError("Duplicate approval ID.")
    if not approved:
        return []

    seen, groups = set(), {}
    for row in observations:
        if not isinstance(row, dict):
            raise ValueError("Invalid observation.")
        sid = _id(row.get("id"))
        if sid in seen:
            raise ValueError("Duplicate observation ID.")
        seen.add(sid)
        if sid not in approved:
            continue
        status = row.get("trial_status")
        if status not in ("succeeded", "failed", "excluded"):
            raise ValueError("Unknown trial status.")
        key = comparison_key(row)
        if key not in groups:
            fields, conditions, regression, denominator, _ = key
            groups[key] = {
                **dict(zip(_FIELDS, fields)), "conditions": dict(zip(_CONDITIONS, conditions)),
                "fixed_regression": dict(zip(_REGRESSION, regression)) if regression else None,
                "denominator": denominator, "observation_ids": [], "failed": 0, "excluded": 0, "values": [],
            }
        group = groups[key]
        group["observation_ids"].append(sid)
        if status == "succeeded":
            group["values"].append(decimal_value(row.get("value")))
        else:
            if row.get("value") is not None:
                decimal_value(row["value"])
            group[status] += 1

    if approved - seen:
        raise ValueError("Unknown observation ID in approval.")
    for group in groups.values():
        values = group.pop("values")
        group.update(count=len(values), minimum=str(min(values)) if values else None,
                     median=exact_median(values), maximum=str(max(values)) if values else None)
    return list(groups.values())
