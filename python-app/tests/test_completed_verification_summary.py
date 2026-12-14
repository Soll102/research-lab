"""Replay the configured run-bound summary requirement, with truthful and negated wording."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

APP=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(APP))
from core import crew_report_contract as C

# These are the two original MT-Bench conclusion rules. Bind them to a fresh
# run rather than trusting or re-signing an archived source review.
@pytest.fixture
def crew(tmp_path):
    quote = (
        "Independent reconstruction from released JSONL verified all eight counts, "
        "percentages, exclusions, question coverage and seeded bootstrap endpoints."
    )
    crew = SimpleNamespace(
        dir=tmp_path, task_kind="research", local_inputs=[],
        papers=[{"id": "replication", "title": "Independent verification", "abstract": quote}],
    )
    (tmp_path / "04_experiment.py").write_text("print(8)\n", encoding="utf8")
    (tmp_path / "05_results.json").write_text('{"verified_cells": 8}', encoding="utf8")
    requirement = {
        "section": "ket_luan",
        "message": (
            "Conclusion must acknowledge the completed independent numerical reconstruction "
            "and distinguish it from future external human scientific review."
        ),
        "pattern_groups": [
            [
                r"(?<!no )(?<!not )\bindependent\s+numerical\s+(?:verification|reconstruction|recalculation)\b"
                r"(?:(?!\b(?:not|never|pending|future|planned|will|would)\b)[^.!?\n]){0,150}"
                r"\b(?:completed|complete|verified|passed)\b",
                r"(?:^|(?<=[.!?\n]))\s*(?:We\s+(?:have\s+)?(?:already\s+)?)?completed\s+independent\s+"
                r"numerical\s+(?:verification|reconstruction|recalculation)\b",
            ],
            [
                r"\bindependent\s+human\s+(?:scientific\s+)?review\b",
                r"\b(?:future|external|third[- ]party|additional)\b[^.!?\n]{0,100}"
                r"\b(?:human|scientific|peer)\s+(?:scientific\s+)?review\b",
            ],
        ],
    }
    fact = {
        "id": "numerical-verification-completed",
        "statement": "Independent numerical reconstruction matched all eight counts.",
        "anchors": [{"source": "paper:1", "sha256": C.digest(quote), "quote": quote}],
        "section_requirements": [requirement],
    }
    contract = {"schema": 1, "bindings": C.bindings(crew), "facts": [fact]}
    (tmp_path / C.FILE).write_text(json.dumps(contract), encoding="utf8")
    return crew


def test_changed_paper_metadata_invalidates_source_review(crew):
    assert C.load(crew)["status"] == "bound_source_review"
    crew.papers[0]["url"] = "https://example.invalid/changed"
    with pytest.raises(ValueError, match="stale"):
        C.load(crew)


@pytest.mark.parametrize("summary,accepted",[
    ("Independent numerical verification of all eight cells is completed. Future work includes independent human scientific review.",True),
    ("Completed independent numerical reconstruction confirms the measured table. Additional external peer review remains useful.",True),
    ("Independent numerical verification is not completed. Independent human scientific review is pending.",False),
    ("No independent numerical verification has been completed. Future human scientific review remains pending.",False),
    ("Independent numerical verification will be completed. Independent human scientific review is pending.",False),
    ("We have not yet completed independent numerical verification. Independent human scientific review remains pending.",False),
    ("Future work should perform an independent second numerical reconstruction before confirming the counts.",False),
])
def test_verification_summary_does_not_invert_completed_or_future_work(crew, summary, accepted):
    issues = C.requirement_issues(crew, "## 8. Conclusion and Future Work\n\n" + summary)
    if accepted:
        assert issues == []
    else:
        assert len(issues) == 1
        assert issues[0].startswith("Source-reviewed requirement numerical-verification-completed:")
