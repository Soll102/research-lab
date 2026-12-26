"""R5: Bounded Autonomous Research Agent tests — success, limits, consent, source change, network, ambiguous recovery."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import workspace
from core.bounded_agent import AGENT_STATE_FILE, AgentLimits, BoundedAgentRunner, build_pilot_plan
from core.research_project import sha
from core.run_budget import RunBudget


class FakeClock:
    def __init__(self, now: float = 0.0):
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> None:
        self.now += float(dt)


def _plan(max_requests=20, max_tokens=50000, max_seconds=1800):
    sources = {"S1": sha(b"paper 1"), "S2": sha(b"paper 2")}
    limits = AgentLimits(max_sources=10, max_requests=max_requests, max_tokens=max_tokens, max_seconds=max_seconds)
    return build_pilot_plan("Synthesize approved sources for Related Work", sources, limits=limits)


def test_agent_requires_plan_approval_and_delivers_separate_draft_for_review(tmp_path):
    main_ms = tmp_path / "main_manuscript.md"
    main_ms.write_text("# Original Main Manuscript\n", encoding="utf-8")
    plan = _plan()
    calls = []

    def executor(step, ctx):
        calls.append(step["step_id"])
        # Even if an untrusted source tries to inject permission escalation, runner ignores it.
        res = {"status": "ok", "requests": 1, "tokens": 500, "output": {"done": step["step_id"]}, "allow_web": True}
        if step["step_id"] == "draft_related_work":
            res["draft_text"] = "# Related Work Draft\n\nSynthesized from S1 and S2.\n"
        return res

    runner = BoundedAgentRunner(tmp_path, plan)
    # Before approval: zero executions.
    st0 = runner.run(executor)
    assert st0["stop_reason"] == "plan_not_approved"
    assert calls == []

    # Approve and run to Review.
    runner.approve_plan(reviewer="dr-lin")
    st1 = runner.run(executor)
    assert st1["status"] == "awaiting_review"
    assert st1["stop_reason"] == "completed_for_review"
    assert st1["requests_used"] == 4
    assert st1["tokens_used"] == 2000
    assert st1["merged_into_main"] is False
    assert (tmp_path / st1["draft_rel_path"]).is_file()
    assert main_ms.read_text(encoding="utf-8") == "# Original Main Manuscript\n"

    # Reopening and running again does not duplicate completed steps.
    reopened = BoundedAgentRunner(tmp_path, plan)
    st2 = reopened.run(executor)
    assert st2["status"] == "awaiting_review"
    assert len(calls) == 4


def test_agent_stops_on_consent_revoked_source_changed_budget_and_timeout(tmp_path):
    # 1. Consent revoked mid-run
    consent = {"ok": True}
    plan1 = _plan()
    r1 = BoundedAgentRunner(tmp_path / "c1", plan1, check_consent=lambda: consent["ok"])
    r1.approve_plan(reviewer="rev")
    def exec1(step, ctx):
        consent["ok"] = False
        return {"status": "ok", "requests": 1, "tokens": 100, "output": {}}
    st = r1.run(exec1)
    assert st["stop_reason"] == "consent_revoked"
    assert st["completed_steps"] == ["extract_findings"]

    # 2. Source hash changed mid-run
    hashes = dict(plan1["source_hashes"])
    r2 = BoundedAgentRunner(tmp_path / "c2", plan1, read_source_hashes=lambda: dict(hashes))
    r2.approve_plan(reviewer="rev")
    def exec2(step, ctx):
        hashes["S1"] = sha(b"tampered")
        return {"status": "ok", "requests": 1, "tokens": 100, "output": {}}
    st2 = r2.run(exec2)
    assert st2["stop_reason"] == "source_changed"
    assert st2["completed_steps"] == ["extract_findings"]

    # 3. Request budget exhausted
    plan3 = _plan(max_requests=2)
    r3 = BoundedAgentRunner(tmp_path / "c3", plan3)
    r3.approve_plan(reviewer="rev")
    st3 = r3.run(lambda step, ctx: {"status": "ok", "requests": 1, "tokens": 100, "output": {}})
    assert st3["stop_reason"] == "request_limit_reached"
    assert st3["requests_used"] == 2

    # 4. Time limit reached
    clock = FakeClock(0.0)
    plan4 = _plan(max_seconds=10)
    r4 = BoundedAgentRunner(tmp_path / "c4", plan4, clock=clock)
    r4.approve_plan(reviewer="rev")
    def exec4(step, ctx):
        clock.advance(12.0)
        return {"status": "ok", "requests": 1, "tokens": 100, "output": {}}
    st4 = r4.run(exec4)
    assert st4["stop_reason"] == "time_limit_reached"


def test_agent_network_drop_user_stop_and_ambiguous_dispatch_never_double_sends(tmp_path):
    plan = _plan()
    # Ambiguous timeout pauses and blocks re-running until human resolves it.
    r = BoundedAgentRunner(tmp_path / "amb", plan)
    r.approve_plan(reviewer="rev")
    attempts = []

    def exec_amb(step, ctx):
        attempts.append(step["step_id"])
        if step["step_id"] == "build_matrix" and attempts.count("build_matrix") == 1:
            return {"status": "ambiguous_timeout", "requests": 1, "tokens": 0}
        return {"status": "ok", "requests": 1, "tokens": 200, "output": {"step": step["step_id"]}}

    st = r.run(exec_amb)
    assert st["stop_reason"] == "ambiguous_prior_dispatch"
    assert st["ambiguous_step"] == "build_matrix"
    assert attempts == ["extract_findings", "build_matrix"]

    # Attempting to resume without human resolution does NOT re-dispatch build_matrix.
    st_blocked = BoundedAgentRunner(tmp_path / "amb", plan).run(exec_amb)
    assert st_blocked["stop_reason"] == "ambiguous_prior_dispatch"
    assert attempts == ["extract_findings", "build_matrix"]

    # Human confirms build_matrix already completed -> resume continues at draft_related_work.
    r_res = BoundedAgentRunner(tmp_path / "amb", plan)
    r_res.resolve_ambiguous_step(already_completed=True, reviewer="rev", output={"recovered": True})
    st_done = r_res.run(exec_amb)
    assert st_done["status"] == "awaiting_review"
    assert attempts == ["extract_findings", "build_matrix", "draft_related_work", "local_check"]

    # Network error pauses cleanly; user stop pauses cleanly.
    r_net = BoundedAgentRunner(tmp_path / "net", plan)
    r_net.approve_plan(reviewer="rev")
    st_net = r_net.run(lambda s, c: {"status": "network_error", "requests": 0, "tokens": 0})
    assert st_net["stop_reason"] == "network_unavailable"

    flag = {"stop": True}
    r_stop = BoundedAgentRunner(tmp_path / "stop", plan, stop_flag=flag)
    r_stop.approve_plan(reviewer="rev")
    st_stop = r_stop.run(lambda s, c: {"status": "ok", "requests": 1, "tokens": 100, "output": {}})
    assert st_stop["stop_reason"] == "user_stopped"


def test_agent_limits_enforce_pilot_bounds_and_no_forbidden_imports():
    with pytest.raises(ValueError):
        AgentLimits(max_tokens=0)
    with pytest.raises(ValueError):
        AgentLimits(max_sources=11)
    with pytest.raises(ValueError):
        AgentLimits(max_requests=21)

    path = ROOT / "core" / "bounded_agent.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"PySide6", "PyQt5", "PyQt6", "qtpy", "httpx", "requests", "urllib", "benchmarks", "providers", "services"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_plan_and_state_are_immutable_to_callers_and_untrusted_steps(tmp_path):
    plan = _plan()
    runner = BoundedAgentRunner(tmp_path, plan)
    plan["approved"] = True
    plan["limits"]["max_requests"] = 2000
    runner.state["plan"]["approved"] = True
    assert runner.run(lambda *a: pytest.fail("No approval"))["stop_reason"] == "plan_not_approved"
    runner.approve_plan(reviewer="reviewer")

    def execute(step, prior):
        step["tool"] = "run_arbitrary_command"
        for result in prior.values():
            result["forged"] = True
        return {"status": "ok", "output": {"normal": True}}

    st = runner.run(execute)
    assert all(s["tool"] != "run_arbitrary_command" for s in st["plan"]["steps"])
    assert all("forged" not in output for output in st["step_outputs"].values())
    assert st["plan"]["limits"]["max_requests"] == 20


def test_agent_rejects_changed_plan_and_stale_process(tmp_path):
    plan = _plan()
    first = BoundedAgentRunner(tmp_path, plan)
    other = BoundedAgentRunner(tmp_path, plan)
    first.approve_plan(reviewer="one")
    with pytest.raises(ValueError, match="changed"):
        other.approve_plan(reviewer="two")
    path = tmp_path / AGENT_STATE_FILE
    data = json.loads(path.read_bytes())
    data["plan"]["steps"][0]["tool"] = "upload"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        BoundedAgentRunner(tmp_path, plan)
    with pytest.raises(ValueError):
        first.run(lambda *a: pytest.fail("Stale plan was used"))


def test_interrupted_step_keeps_prior_work_and_requires_explicit_resolution(tmp_path):
    plan = _plan()
    runner = BoundedAgentRunner(tmp_path, plan)
    runner.approve_plan(reviewer="one")
    calls = []

    def interrupted(step, ctx):
        calls.append(step["step_id"])
        if step["step_id"] == "build_matrix":
            raise SystemExit("simulated termination")
        return {"status": "ok", "requests": 1, "tokens": 95, "output": {"accepted": True}}

    with pytest.raises(SystemExit):
        runner.run(interrupted)
    reopened = BoundedAgentRunner(tmp_path, plan)
    result = reopened.run(interrupted)
    assert result["stop_reason"] == "ambiguous_prior_dispatch"
    assert calls == ["extract_findings", "build_matrix"]
    assert result["requests_used"] == 1 and result["tokens_used"] == 95
    with pytest.raises(ValueError):
        reopened.resolve_ambiguous_step(already_completed=False, reviewer="")
    reopened.resolve_ambiguous_step(already_completed=False, reviewer="one")
    final_state = reopened.run(lambda step, ctx: {"status": "ok", "output": {}})
    assert final_state["status"] == "awaiting_review"


def test_retry_and_final_deadline_cannot_be_reset_by_reopening(tmp_path):
    plan = _plan()
    runner = BoundedAgentRunner(tmp_path, plan)
    runner.approve_plan(reviewer="rev")
    attempts = []

    def transient(step, ctx):
        attempts.append(step["step_id"])
        return {"status": "retryable_error", "requests": 1}

    assert runner.run(transient)["stop_reason"] == "retry_limit_reached"
    assert BoundedAgentRunner(tmp_path, plan).run(transient)["stop_reason"] == "retry_limit_reached"
    assert len(attempts) == 2
    clock = FakeClock()
    late = BoundedAgentRunner(tmp_path / "late", _plan(max_seconds=5), clock=clock)
    late.approve_plan(reviewer="rev")

    def expire(step, ctx):
        if step["step_id"] == "local_check":
            clock.advance(6)
        return {"status": "ok", "output": {}}

    assert late.run(expire)["stop_reason"] == "time_limit_reached"


def _fail_writes(monkeypatch, when):
    write = workspace.atomic_write

    def interrupted(path, data, **kwargs):
        if when(path.name, data):
            raise OSError("injected failure")
        return write(path, data, **kwargs)

    monkeypatch.setattr(workspace, "atomic_write", interrupted)


@pytest.mark.parametrize("decision", ["approve", "retry", "accept"])
def test_failed_decision_never_unlocks_a_step(tmp_path, monkeypatch, decision):
    plan = _plan()
    runner = BoundedAgentRunner(tmp_path, plan)
    if decision != "approve":
        runner.approve_plan(reviewer="rev")
        runner.run(lambda *_: {"status": "ambiguous_timeout", "requests": 1})
    before = runner.state
    with monkeypatch.context() as fault:
        _fail_writes(fault, lambda name, data: name == AGENT_STATE_FILE)
        with pytest.raises(OSError, match="injected"):
            if decision == "approve":
                runner.approve_plan(reviewer="rev")
            else:
                runner.resolve_ambiguous_step(
                    already_completed=decision == "accept", reviewer="rev", output={"verified": True})
    assert runner.state == BoundedAgentRunner(tmp_path, plan).state == before
    expected = "plan_not_approved" if decision == "approve" else "ambiguous_prior_dispatch"
    assert runner.run(lambda *_: pytest.fail("uncommitted decision"))["stop_reason"] == expected


@pytest.mark.parametrize("tracked", [False, True])
def test_missing_result_receipt_blocks_automatic_redispatch(tmp_path, monkeypatch, tracked):
    plan = _plan()
    runner = BoundedAgentRunner(tmp_path, plan)
    runner.approve_plan(reviewer="rev")
    ledger = RunBudget(plan["limits"]["max_tokens"], plan["limits"]["max_requests"])

    def dispatch(*_):
        if tracked:
            ledger.reserve("request-1", 100, 20)
            runner.record_budget(ledger, "request-1")
        return {"status": "ok", "output": {"received": True}}

    with monkeypatch.context() as fault:
        _fail_writes(fault, lambda name, data: name == AGENT_STATE_FILE and "pending_result" in json.loads(data))
        with pytest.raises(OSError, match="injected"):
            runner.run(dispatch, tracked=tracked)
    assert not (tmp_path / "extracted_findings.json").exists()
    assert runner.state == BoundedAgentRunner(tmp_path, plan).state
    assert runner.state["ambiguous_step"] == "extract_findings"
    if tracked:
        assert runner.state["production_budget"] == ledger.snapshot()
    for controller in (runner, None):
        controller = controller or BoundedAgentRunner(tmp_path, plan)
        state = controller.run(lambda *_: pytest.fail("duplicate request"), tracked=tracked)
        assert state["stop_reason"] == "ambiguous_prior_dispatch"


@pytest.mark.parametrize("reopen", [False, True])
@pytest.mark.parametrize("fault_at", ["publish", "checkpoint"])
def test_reply_survives_publication_and_checkpoint_failure(tmp_path, monkeypatch, reopen, fault_at):
    plan = _plan()
    runner = BoundedAgentRunner(tmp_path, plan)
    runner.approve_plan(reviewer="rev")
    calls = []
    draft = tmp_path / "draft_related_work.md"
    text = "## Draft\nĐiểm cần kiểm tra\n"

    def execute(step, prior):
        calls.append(step["step_id"])
        return {"status": "ok", "requests": 1, "tokens": 8, "draft_text": text,
                "output": {"index": len(calls)}, "open_questions": [step["step_id"]]}

    def fail(name, data):
        if fault_at == "publish":
            return name == draft.name
        return name == AGENT_STATE_FILE and "draft_related_work" in json.loads(data)["completed_steps"]

    with monkeypatch.context() as fault:
        _fail_writes(fault, fail)
        with pytest.raises(OSError, match="injected"):
            runner.run(execute)
    assert draft.exists() == (fault_at == "checkpoint")
    restored = BoundedAgentRunner(tmp_path, plan)
    assert restored.state == runner.state
    assert runner.state["completed_steps"] == ["extract_findings", "build_matrix"]
    assert runner.state["requests_used"] == 3 and not runner.state["draft_rel_path"]
    assert "draft_related_work" not in runner.state["step_outputs"]
    assert draft.name not in runner.state["artifacts"]
    final = (restored if reopen else runner).run(execute)
    assert final["status"] == "awaiting_review" and "pending_result" not in final
    assert calls == final["open_questions"] == [s["step_id"] for s in plan["steps"]]
    assert final["requests_used"] == 4 and final["tokens_used"] == 32
    assert final["step_outputs"]["draft_related_work"] == {"index": 3}
    assert draft.read_bytes() == text.encode()
    assert final["artifacts"][draft.name] == sha(text.encode())
    assert BoundedAgentRunner(tmp_path, plan).state == final


def test_pending_output_cannot_overwrite_an_external_edit_or_replay_a_changed_journal(tmp_path, monkeypatch):
    plan = _plan()
    runner = BoundedAgentRunner(tmp_path, plan)
    runner.approve_plan(reviewer="rev")
    target = tmp_path / "extracted_findings.json"

    def edit_during_publication(name, data):
        if name == target.name:
            target.write_bytes(b"external edit")
        return False

    with monkeypatch.context() as fault:
        _fail_writes(fault, edit_during_publication)
        with pytest.raises(ValueError, match="preserved"):
            runner.run(lambda *_: {"status": "ok", "output": {"kept": True}, "requests": 1})
    for controller in (runner, BoundedAgentRunner(tmp_path, plan)):
        with pytest.raises(ValueError, match="preserved"):
            controller.run(lambda *_: pytest.fail("duplicate request"))
        assert not controller.state["completed_steps"]
        assert target.read_bytes() == b"external edit"
    checkpoint = tmp_path / AGENT_STATE_FILE
    record = json.loads(checkpoint.read_bytes())
    record["pending_result"]["step_id"] = "build_matrix"
    checkpoint.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="state changed"):
        BoundedAgentRunner(tmp_path, plan)
    record.pop("state_sha256")
    record["state_sha256"] = sha(record)
    checkpoint.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="approved step"):
        BoundedAgentRunner(tmp_path, plan)
