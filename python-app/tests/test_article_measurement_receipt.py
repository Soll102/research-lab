"""Actual released-data regression; never execute or edit the experiment."""
import importlib.util
from pathlib import Path
import sys

import pytest

APP=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(APP))
NOTES=APP/"experiments/replication_study/review_notes"
sys.path.insert(0,str(NOTES))
spec=importlib.util.spec_from_file_location("article_measurement_check",NOTES/"verify_article_measurements.py")
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
RUN=APP/"experiments/replication_study/study-20261106-mtbench/runs/run-20261107-112457-paper-replication"


@pytest.mark.parametrize("corruption",["none","coherent_wrong_counts","swapped_group","missing_cell","bad_fraction","bad_inverse","bad_verbal"])
def test_article_table_is_checked_against_released_data(corruption):
    from core import crew_results as RESULTS
    import json
    results=json.loads((RUN/"05_results.json").read_text(encoding="utf8"))
    text="## 5. Results\n\n"+RESULTS.render(results)
    if corruption=="coherent_wrong_counts":
        text=text.replace("388 / 479 | 81.00","388 / 480 | 80.83",1)
    elif corruption=="swapped_group":
        text=text.replace("| GPT4/human | 1 | S1 |","| Human/human | 1 | S1 |",1)
    elif corruption=="missing_cell":
        text="\n".join(l for l in text.splitlines() if not l.startswith("| Human/human | 2 | S2 |"))
    elif corruption=="bad_fraction":
        text+="\n\nAgreement is 886/1343 (66.97%)."
    elif corruption=="bad_inverse":
        text+="\n\nAgreement is 66.97% (886/1343)."
    elif corruption=="bad_verbal":
        text+="\n\nThere were 886 agreeing comparisons out of 1,343 eligible (66.97%)."
    checked=module.check(RUN,text)
    assert checked["underlying_reconstruction_passed"]
    assert checked["all_checks_pass"] == (corruption=="none")
    assert bool(checked["failures"]) == (corruption!="none")
