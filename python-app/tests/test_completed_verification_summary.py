"""Replay the configured run-bound summary requirement, with truthful and negated wording."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

APP=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(APP))
from core import crew_report_contract as C
RUN=APP/"experiments/replication_study/study-20261106-mtbench/runs/run-20261107-112457-paper-replication"


@pytest.mark.parametrize("summary,accepted",[
    ("Independent numerical verification of all eight cells is completed. Future work includes independent human scientific review.",True),
    ("Completed independent numerical reconstruction confirms the measured table. Additional external peer review remains useful.",True),
    ("Independent numerical verification is not completed. Independent human scientific review is pending.",False),
    ("No independent numerical verification has been completed. Future human scientific review remains pending.",False),
    ("Independent numerical verification will be completed. Independent human scientific review is pending.",False),
    ("We have not yet completed independent numerical verification. Independent human scientific review remains pending.",False),
    ("Future work should perform an independent second numerical reconstruction before confirming the counts.",False),
])
def test_verification_summary_does_not_invert_completed_or_future_work(summary,accepted):
    crew=SimpleNamespace(dir=RUN,task_kind="research",
        papers=json.loads((RUN/"01_papers.json").read_text(encoding="utf8")),
        local_inputs=json.loads((RUN/"00_workspace_inputs.json").read_text(encoding="utf8")))
    issues=C.requirement_issues(crew,"## 8. Conclusion and Future Work\n\n"+summary)
    assert (not issues)==accepted
