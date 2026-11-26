"""Caught experiment failures cannot become successful research measurements."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_repair as REPAIR, crew_stats as STATS
from core.crew import Crew


def run_observed_output(tmp_path, monkeypatch, stdout):
    crew = Crew("Archived-data replication", "test-key", out_dir=tmp_path / "run",
                workspace_base=tmp_path, allow_run=True, run_experiments=True)
    crew.code = "print('observed sandbox output')\n"
    logs = []
    monkeypatch.setattr(crew, "_log", lambda *a, **kw: logs.append((a, kw)))
    # These tests exercise the production stage5 result parser and persistence;
    # no model call or unisolated experiment is needed.
    def repaired_result(observed_crew, code, workdir, timeout):
        return code, {"ok": True, "backend": "wsl", "exit": 0,
                      "workdir": str(workdir), "timed_out": False,
                      "seconds": 0.1, "stdout": stdout}, [{"kind": "ok"}]
    monkeypatch.setattr(REPAIR, "run_with_repair", repaired_result)
    monkeypatch.setattr(STATS, "build", lambda *a: {"rows": [], "chart": None})
    return crew, crew.stage5_run(), logs


@pytest.mark.parametrize("marker", ["ERROR: missing eligible key", " error : malformed vote",
                                    "Traceback (most recent call last):"])
def test_exit_zero_and_partial_metrics_cannot_hide_execution_failure(tmp_path, monkeypatch, marker):
    stdout = ('AGREE: 886\nRESULT_JSON: {"metrics":{"agree":886,"eligible":1343}}\n'
              + marker + "\nDONE: ok\n")
    crew, result, logs = run_observed_output(tmp_path, monkeypatch, stdout)
    assert result["ran"] is False
    assert result["process_succeeded"] is True and result["exit"] == 0
    assert result["execution_errors"] == [marker.strip()]
    # Preserve partial output for diagnosis without accepting it as a successful
    # experiment. The raw RESULT_JSON is kept byte-for-byte in parsed form.
    assert result["metrics"]["agree"] == 886
    assert result["result_json"]["metrics"]["eligible"] == 1343
    assert json.loads((crew.dir / "05_results.json").read_text())["ran"] is False
    assert logs[-1][1]["ok"] is False


def test_valid_nested_replication_table_is_preserved(tmp_path, monkeypatch):
    cells = [{"group": "GPT4/human", "turn": 1, "setup": "S1",
              "agree": 886, "eligible": 1343, "agreement_percent": 65.9717}]
    output = {"metrics": {"agreement_cells": cells, "all_cells_match": True}}
    stdout = "NOTE: no ERROR marker occurred\nERROR_RATE: 0.0\nRESULT_JSON: " + json.dumps(output) + "\nDONE: ok\n"
    _, result, logs = run_observed_output(tmp_path, monkeypatch, stdout)
    assert result["ran"] is True and result["process_succeeded"] is True
    assert result["execution_errors"] == []
    assert result["metrics"]["agreement_cells"] == cells
    assert result["result_json"] == output
    assert logs[-1][1]["ok"] is True
