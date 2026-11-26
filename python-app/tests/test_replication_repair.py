"""Model repairs must remain valid, reviewed, and bound to frozen inputs."""
import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_code_review as CR, crew_repair as R
from core import sandbox as SB, services, storage, workspace as WS
from core.crew import Crew, CrewStopped

ORIGINAL = "print(UNDEFINED_COUNT)\n"
VALID = ("import csv, json\n"
         "with open('inputs/data/votes.csv', newline='') as source:\n"
         "    rows = list(csv.DictReader(source))\n"
         "print('RESULT_JSON: ' + json.dumps({'metrics': {'count': len(rows)}}))\n")
MALFORMED = "```python\nx = 1 if True\n```"
TOOLCALL = "<tool_call>bash<arg_key>command</arg_key><arg_value>ls</arg_value></tool_call>"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "get", lambda *a, **kw: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **kw: pytest.fail("Unexpected network"))
    monkeypatch.setitem(B.ROLE_MODELS, "coder", ["invalid", "valid"])
    for model in ("invalid", "valid"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 120000, 32768))


def prepared(tmp_path, **kw):
    WS.write_text("data/votes.csv", "id,winner\n1,tie\n2,model_a\n", base=tmp_path)
    c = Crew("Replicate archived agreement", "test-key", workspace_base=tmp_path,
             out_dir=tmp_path / "run", workspace_files=["data/votes.csv"], **kw)
    c._prepare_workspace_inputs()
    c.code = ORIGINAL
    return c


def transport(monkeypatch, replies):
    seen = []
    def reply(messages, key, model, **kw):
        seen.append((model, messages))
        kw["stats"].update(finish="stop", usage={})
        return replies[model]
    monkeypatch.setattr(services, "chat_complete", reply)
    return seen


def sandbox_runs(monkeypatch):
    seen = []
    def run(code, workdir=None, **kw):
        seen.append(code)
        assert not SB.scan_code(code)
        if len(seen) == 1:
            return SB.SandboxResult(ok=False, backend="wsl", exit=1, seconds=0.1,
                                    stdout="NameError: UNDEFINED_COUNT")
        return SB.SandboxResult(ok=True, backend="wsl", exit=0, seconds=0.1,
                                stdout='RESULT_JSON: {"metrics": {"count": 2}}\nDONE: ok\n')
    monkeypatch.setattr(SB, "run", run)
    return seen


@pytest.mark.parametrize("invalid", [MALFORMED, TOOLCALL, "import reference_experiment\nprint(1)\n"])
def test_malformed_repair_recovers_before_artifact_or_execution(tmp_path, monkeypatch, invalid):
    c = prepared(tmp_path, long_run=True)
    calls = transport(monkeypatch, {"invalid": invalid, "valid": VALID})
    executed = sandbox_runs(monkeypatch)
    code, result, history = R.run_with_repair(c, ORIGINAL, tmp_path / "first", 30)
    assert [model for model, _ in calls] == ["invalid", "valid"]
    assert c.calls == 2 and c.requests == 2
    assert executed == [ORIGINAL, VALID]
    assert code == VALID and result["ok"] and len(history) == 2
    assert (c.dir / "04b_fix_1.py").read_text() == VALID
    assert "NameError" in json.loads((c.dir / "04b_failed_attempt_1.json").read_text())["stdout"]


def test_all_invalid_repairs_preserve_original_and_failed_output(tmp_path, monkeypatch):
    c = prepared(tmp_path)
    calls = transport(monkeypatch, {"invalid": MALFORMED, "valid": TOOLCALL})
    executed = sandbox_runs(monkeypatch)
    code, result, history = R.run_with_repair(c, ORIGINAL, tmp_path / "first", 30)
    assert [model for model, _ in calls] == ["invalid", "valid"] and c.calls == 2
    assert executed == [ORIGINAL] and code == ORIGINAL and c.code == ORIGINAL
    assert not result["ok"] and result["stdout"] == "NameError: UNDEFINED_COUNT"
    assert len(history) == 1 and not list(c.dir.glob("04b_fix_*.py"))


def test_forbidden_repair_is_never_executed_or_saved(tmp_path, monkeypatch):
    c = prepared(tmp_path)
    transport(monkeypatch, {"invalid": "import socket\nprint(1)\n",
                           "valid": "import subprocess\nsubprocess.run(['ls'])\n"})
    executed = sandbox_runs(monkeypatch)
    code, result, _ = R.run_with_repair(c, ORIGINAL, tmp_path / "first", 30)
    assert executed == [ORIGINAL] and code == ORIGINAL and not result["ok"]
    assert not list(c.dir.glob("04b_fix_*.py"))


def test_repair_request_retains_complete_plan_code_and_frozen_input_context(tmp_path, monkeypatch):
    c = prepared(tmp_path, long_run=True)
    c.proposal = "approved normalization and controls " * 650 + "FINAL REQUIRED BOOTSTRAP CONTROL"
    full_code = "# retained code context\n" * 800 + ORIGINAL + "# FINAL REQUIRED METRIC OUTPUT\n"
    calls = transport(monkeypatch, {"invalid": VALID, "valid": TOOLCALL})
    assert R.diagnose(c, full_code, {"exit": 1, "stdout": "NameError"}, c.question) == VALID
    prompt = calls[0][1][-1]["content"]
    assert "FINAL REQUIRED BOOTSTRAP CONTROL" in prompt
    assert "FINAL REQUIRED METRIC OUTPUT" in prompt
    assert "inputs/data/votes.csv" in prompt and "1,tie" in prompt
    assert "expected benchmark values are comparison targets only" in calls[0][1][0]["content"]
    assert SB.CODE_SOURCE_REUSE_HINT in calls[0][1][0]["content"]


def test_retry_rebuilds_inputs_after_failed_program_mutates_workdir(tmp_path, monkeypatch):
    c = prepared(tmp_path)
    frozen = (c.dir / "inputs/data/votes.csv").read_bytes()
    transport(monkeypatch, {"invalid": VALID, "valid": TOOLCALL})
    observed = []
    def run(code, workdir=None, **kw):
        target = Path(workdir) / "inputs/data/votes.csv"
        observed.append(target.read_bytes())
        if len(observed) == 1:
            target.write_bytes(b"id,winner\nFORGED,model_b\n")
            return SB.SandboxResult(ok=False, backend="wsl", exit=1, stdout="NameError")
        return SB.SandboxResult(ok=True, backend="wsl", exit=0, stdout="DONE: ok")
    monkeypatch.setattr(SB, "run", run)
    _, result, _ = R.run_with_repair(c, ORIGINAL, tmp_path / "first", 30)
    assert result["ok"] and observed == [frozen, frozen]
    assert (c.dir / "inputs/data/votes.csv").read_bytes() == frozen


def test_changed_patch_is_reviewed_and_receipt_required_before_rerun(tmp_path, monkeypatch):
    c = prepared(tmp_path)
    c.code_conformance_required = True
    transport(monkeypatch, {"invalid": VALID, "valid": TOOLCALL})
    events = []
    approved = VALID + "print('DONE: ok')\n"
    monkeypatch.setattr(CR, "require", lambda crew, code: events.append(("require", code)))
    monkeypatch.setattr(CR, "ensure", lambda crew, code: events.append(("review", code)) or approved)
    def run(code, workdir=None, **kw):
        events.append(("execute", code))
        return SB.SandboxResult(ok=code == approved, backend="wsl", exit=0 if code == approved else 1,
                                stdout="DONE: ok" if code == approved else "NameError")
    monkeypatch.setattr(SB, "run", run)
    code, result, _ = R.run_with_repair(c, ORIGINAL, tmp_path / "first", 30)
    assert events == [("require", ORIGINAL), ("execute", ORIGINAL), ("review", VALID),
                      ("require", approved), ("execute", approved)]
    assert code == approved and result["ok"]
    assert (c.dir / "04b_fix_1.py").read_text() == approved


@pytest.mark.parametrize("interrupt", [CrewStopped("Stop requested"), B.BudgetExhausted("No quota")])
def test_conformance_stop_or_quota_error_is_never_swallowed(tmp_path, monkeypatch, interrupt):
    c = prepared(tmp_path)
    c.code_conformance_required = True
    transport(monkeypatch, {"invalid": VALID, "valid": TOOLCALL})
    sandbox_runs(monkeypatch)
    monkeypatch.setattr(CR, "require", lambda *a: None)
    monkeypatch.setattr(CR, "ensure", lambda *a: (_ for _ in ()).throw(interrupt))
    with pytest.raises(type(interrupt)):
        R.run_with_repair(c, ORIGINAL, tmp_path / "first", 30)
    assert not list(c.dir.glob("04b_fix_*.py"))
