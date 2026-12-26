from copy import deepcopy
from decimal import Decimal, localcontext
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.study_statistics import summarize
from research_fixtures import observation


def test_only_approved_observations_contribute_and_failures_stay_visible():
    rows = [observation(id="high", value="10"), observation(id="low", value="-2"),
            observation(id="middle", value="0.12"), observation(id="unapproved", value="999"),
            observation(id="timeout", trial_status="failed", value=None, reason="timeout"),
            observation(id="excluded", trial_status="excluded", value="500", reason="warm-up"),
            observation(id="unapproved-failure", trial_status="failed", value=None, reason="timeout")]
    original = deepcopy(rows)
    assert summarize(rows, set()) == []
    summary, = summarize(rows, {"high", "low", "middle", "timeout", "excluded"})
    assert summary["observation_ids"] == ["high", "low", "middle", "timeout", "excluded"]
    assert (summary["count"], summary["failed"], summary["excluded"]) == (3, 1, 1)
    assert (summary["minimum"], summary["median"], summary["maximum"]) == ("-2", "0.12", "10")
    assert summary["conditions"] == rows[0]["conditions"]
    # These records deliberately share a run ID. The count describes rows.
    assert "independent_runs" not in summary
    summary["conditions"]["seed"] = 42
    assert rows == original


def test_all_failed_has_no_numeric_summary():
    row = observation(trial_status="failed", value=None, reason="timeout")
    group, = summarize([row], [row["id"]])
    assert (group["count"], group["failed"], group["excluded"]) == (0, 1, 0)
    assert all(group[key] is None for key in ("minimum", "median", "maximum"))


def test_even_median_is_exact_and_independent_of_decimal_context():
    rows = [observation(id="a", value="0.1000000000000000000000000000000001"),
            observation(id="b", value="0.1", run_id="run-2")]
    with localcontext() as context:
        context.prec = 2
        group, = summarize(rows, ["b", "a"])
        assert context.prec == 2
    assert group["median"] == "0.10000000000000000000000000000000005"
    assert group["observation_ids"] == ["a", "b"]


@pytest.mark.parametrize("different", [
    {"method": "Other"}, {"metric": "throughput"}, {"unit": "ms"}, {"experiment_id": "exp-2"},
    {"direction": "higher"}, {"dataset": "other"}, {"split": "train"}, {"aggregation": "mean"},
    {"conditions": dict(observation()["conditions"], seed=8)},
    {"conditions": dict(observation()["conditions"], batch_size=2)},
    {"conditions": dict(observation()["conditions"], hardware="Other CPU")},
])
def test_different_measurement_contexts_are_not_pooled(different):
    rows = [observation(id="one", value=1), observation(id="two", value=3, **different)]
    first, second = summarize(rows, ["two", "one"])
    assert first["median"] == "1" and second["median"] == "3"


def test_ratio_denominators_and_fixed_regression_targets_separate_groups():
    rows = [observation(id="a", aggregation="count_ratio", unit="percent", numerator=1, denominator=2, value="50"),
            observation(id="b", aggregation="count_ratio", unit="percent", numerator=2, denominator=4, value="50"),
            observation(id="c"), observation(id="d")]
    for row, target in zip(rows[2:], ["first", "second"]):
        row["binding"]["location"]["fixed_regression"] = {"feature": "x", "target": target}
    groups = summarize(rows, ["a", "b", "c", "d"])
    assert [group["denominator"] for group in groups[:2]] == [2, 4]
    assert [group["fixed_regression"]["target"] for group in groups[2:]] == ["first", "second"]


def test_unknown_units_do_not_imply_a_common_scale():
    rows = [observation(id="a", unit=None), observation(id="b", unit=None)]
    assert [group["count"] for group in summarize(rows, ["a", "b"])] == [1, 1]


@pytest.mark.parametrize("bad", [None, "", "nan", "-Infinity", Decimal("sNaN"), True, 0.1,
                                 "nine", "1e10001", "1e-10001", "1" * 257])
def test_reject_invalid_selected_success_values(bad):
    rows = [observation(id="valid"), observation(id="bad", value=bad)]
    assert summarize(rows, ["valid"])[0]["count"] == 1
    with pytest.raises(ValueError):
        summarize(rows, ["valid", "bad"])


@pytest.mark.parametrize("rows,selection", [
    ([observation(id="a")], ["a", "a"]),
    ([observation(id="a"), observation(id="a")], ["a"]),
    ([observation(id="a")], ["missing"]),
    ([observation(id="a")], "a"),
    ([observation(id="a", conditions={"other": 1})], ["a"]),
    ([observation(id="a", trial_status="unknown")], ["a"]),
    ([observation(id=f"x-{i}") for i in range(1001)], ["x-0"]),
])
def test_reject_ambiguous_or_oversized_inputs(rows, selection):
    with pytest.raises(ValueError):
        summarize(rows, selection)
