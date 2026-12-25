"""Offline fault injection at layer, final-review and active-time boundaries."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_graph as G, crew_state as CS, services, storage
from core.crew import Crew, CrewAwaitingApproval, CrewError, CrewStopped


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("No model or network requests in scheduler tests")

    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "get", offline)
    monkeypatch.setattr(services.requests, "post", offline)
    monkeypatch.setattr(services, "chat_complete", offline)


def make(tmp_path, **kwargs):
    return Crew("Compare two retrieval methods", "offline-test-key",
                workspace_base=tmp_path, out_dir=tmp_path / "runs" / "guardrails",
                semi_autonomous=True, **kwargs)


def install(monkeypatch, *nodes):
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: nodes)


def writer(crew, ctx):
    crew.report = "# Comparison\n\nA synthetic statement cites [8].\n"
    crew._write("08_report.md", crew.report)
    return {"verdict": "Accept"}


@pytest.mark.parametrize("first,exc,status", [
    ("data", CrewError, "error"),
    ("literature", CrewError, "error"),
    ("data", CrewStopped, "stopped"),
    ("data", None, "error"),
])
def test_retry_preserves_success_and_waits_for_whole_layer(tmp_path, monkeypatch, first, exc, status):
    events = []

    def literature(crew, ctx):
        events.append("literature")
        crew.literature = "Synthetic evidence"
        crew._write("01_papers.json", "[]")
        return {"papers": [], "literature": crew.literature}

    def data(crew, ctx):
        if "failed" not in events:
            events.append("failed")
            if exc is None:
                return ["malformed result"]
            raise exc("fault injection")
        events.append("recovered")
        return {"data_text": "recovered"}

    def gate(stage, payload):
        events.append("gate:" + stage)
        return True

    install(monkeypatch,
            G.Node("manager", "manager", "Manager", [], lambda *_: {"roadmap": {}}),
            G.Node("literature", "literature", "Literature", ["manager"], literature),
            G.Node("data", "data", "Data", ["manager"], data),
            G.Node("writer", "writer", "Writer", ["literature", "data"], writer))
    # Real futures, deterministic receipt order: a failed result can arrive
    # either before or after the future that owns the human milestone.
    monkeypatch.setattr(G, "as_completed",
                        lambda futures: sorted(futures, key=lambda f: futures[f].name != first))
    crew = make(tmp_path, gate=gate)
    assert crew.run(max_revise=0)["status"] == status
    saved = CS.read_json(crew.dir, "context/checkpoint.json")
    assert (crew.dir / "01_papers.json").is_file()
    assert saved["status"] == "paused"
    assert set(saved["progress"]["completed_nodes"]) == {"manager", "literature"}
    assert not saved["progress"]["pending_gates"]
    assert saved["context"]["node_receipts"]["literature"]["output"]["literature"] == "Synthetic evidence"
    assert "gate:literature" not in events
    if first == "literature":
        # Simulate a checkpoint from the old scheduler with a premature gate.
        saved["progress"]["pending_gates"] = ["literature"]
        saved["status"] = "awaiting_approval"
        crew._write("context/checkpoint.json", json.dumps(saved))
    restored = CS.resume(crew.dir, "offline", gate=gate)
    assert restored.run(max_revise=0)["execution_status"] == "complete"
    assert events.count("literature") == 1
    assert events.count("gate:research_plan") == events.count("gate:literature") == 1
    assert events.index("recovered") < events.index("gate:literature") < events.index("gate:quality")


@pytest.mark.parametrize("task_kind", ["paper", "survey"])
def test_stop_and_resume_every_gate_preserves_receipts_and_completed_nodes(tmp_path, monkeypatch, task_kind):
    from core.run_budget import RunBudget

    stages = ("research_plan", "literature", "plan", "quality")
    nodes = ("manager", "literature", "critic", "writer")
    executed, seen = [], []

    def operation(name):
        def execute(crew, ctx):
            executed.append(name)
            budget = crew.production_budget
            budget.reserve(name, 100, 50)
            budget.settle(name, {"usage_complete": True, "prompt": 15, "total": 5, "reasoning": 2})
            crew.calls += 1
            crew.tokens += 20
            if name == "writer":
                return writer(crew, ctx)
            if name == "manager":
                return {"roadmap": {"title": "Initial plan"}}
            if name == "critic":
                return {"roadmap": {"title": "Revised plan"}}
            return {"papers": [], "literature": "No publications selected"}
        return execute

    install(monkeypatch, *(G.Node(name, name, name, list(nodes[i-1:i]), operation(name))
                           for i, name in enumerate(nodes)))

    def gate(stage, payload):
        seen.append((stage, payload["subject_sha256"], payload["cost_so_far"]))
        if stage == stop_at:
            raise CrewStopped("Stop while waiting for review")
        return True

    crew = make(tmp_path, task_kind=task_kind, gate=gate, max_requests=20,
                production_budget=RunBudget(10000, 20))
    for index, stop_at in enumerate(stages, start=1):
        result = crew.run(max_revise=0)
        assert result["status"] == "stopped", result.get("error")
        record = CS.read_json(crew.dir, "context/checkpoint.json")
        assert record["progress"]["pending_gates"] == [stop_at]
        assert executed == list(nodes[:index])
        assert record["production_budget"]["actual_tokens"] == 20 * index
        assert [r["request_id"] for r in record["production_budget"]["receipts"]] == list(nodes[:index])
        assert seen[-1][0] == stop_at
        assert seen[-1][2] == {"calls": index, "tokens": 20 * index}
        crew = CS.resume(crew.dir, "offline", max_requests=20, gate=gate)

    stop_at = None
    assert crew.run(max_revise=0)["execution_status"] == "complete"
    assert executed == list(nodes)
    assert [s for s, _, _ in seen] == [stage for stage in stages for _ in range(2)]
    assert seen[::2] == seen[1::2]
    decisions = CS.read_json(crew.dir, "human_decisions.json")["decisions"]
    assert [(d["stage"], d["decision"]) for d in decisions] == [(s, "approved") for s in stages]


def test_pending_final_draft_is_idempotent(tmp_path, monkeypatch):
    seen = []

    def marked(crew, ctx):
        crew.cjk_found = True
        crew.report = "# Comparison\n\n[font-error] A synthetic statement cites [8].\n"
        crew._write("08_report.md", crew.report)
        return {"verdict": "Revise"}

    def defer(stage, payload):
        assert stage == "quality"
        raise CrewAwaitingApproval("Read later")

    install(monkeypatch, G.Node("writer", "writer", "Writer", [], marked),
            G.Node("reviewer", "reviewer", "Reviewer", ["writer"], lambda *_: {"verdict": "Revise"}))
    crew = make(tmp_path, gate=defer)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    before = (crew.dir / "08_report.md").read_bytes()
    for marker in (b"CITATION OUT OF RANGE", b"REPORT STILL CONTAINS FONT-ERROR"):
        assert before.count(marker) == 1
    restored = CS.resume(crew.dir, "offline", gate=lambda stage, _: seen.append(stage) or True)
    # The default max_revise is larger than the first attempt's limit. The
    # awaiting draft must not silently become a new writing task.
    assert restored.run()["execution_status"] == "complete"
    assert seen == ["quality"]
    assert (crew.dir / "08_report.md").read_bytes() == before
    assert sum("Fabricated citations remain" in w for w in restored.warnings) == 1
    assert len(CS.read_json(crew.dir, "human_decisions.json")["decisions"]) == 1


def test_resume_preserves_edits_before_recomputing_final_readiness(tmp_path, monkeypatch):
    install(monkeypatch, G.Node("writer", "writer", "Writer", [], writer))
    crew = make(tmp_path)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    draft = crew.dir / "08_report.md"
    draft.write_bytes(b"My own changes\n")
    restored = CS.resume(crew.dir, "offline", gate=lambda *_: pytest.fail("Cannot approve a stale draft"))
    result = restored.run(max_revise=0)
    assert result["execution_status"] == "error"
    assert "changed outside this run" in result["error"]
    assert draft.read_bytes() == b"My own changes\n"


def test_resume_retains_unspent_active_seconds_not_time_at_gate(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(G.time, "monotonic", lambda: now[0])

    def manager(crew, ctx):
        now[0] += 3
        return {"roadmap": {"title": "Synthetic"}}

    def defer(stage, payload):
        now[0] += 120
        raise CrewAwaitingApproval("Read later")

    install(monkeypatch, G.Node("manager", "manager", "Manager", [], manager))
    crew = make(tmp_path, max_run_seconds=10, gate=defer)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    assert CS.read_json(crew.dir, "context/checkpoint.json")["remaining_run_seconds"] == 7
    assert CS.read_json(crew.dir, "context/usage_checkpoint.json")["remaining_run_seconds"] == 7
    now[0] += 3600
    restored = CS.resume(crew.dir, "offline", gate=lambda *_: True)
    assert restored.run(max_revise=0)["execution_status"] == "complete"
    assert restored._run_deadline == now[0] + 7


def test_failed_worker_cannot_replenish_exhausted_deadline(tmp_path, monkeypatch):
    now, calls = [100.0], []
    monkeypatch.setattr(G.time, "monotonic", lambda: now[0])

    def timeout(crew, ctx):
        calls.append("attempt")
        now[0] += 11
        crew._check_stop()

    install(monkeypatch, G.Node("data", "data", "Data", [], timeout))
    crew = make(tmp_path, max_run_seconds=10)
    assert crew.run()["status"] == "timeout"
    assert CS.read_json(crew.dir, "context/checkpoint.json")["remaining_run_seconds"] == 10
    assert CS.read_json(crew.dir, "context/usage_checkpoint.json")["remaining_run_seconds"] == 0
    restored = CS.resume(crew.dir, "offline")
    assert restored.run()["status"] == "timeout"
    assert calls == ["attempt"]


def test_reviewable_evidence_gaps_stay_resumable_even_if_validation_passed(tmp_path):
    crew = make(tmp_path)
    writer(crew, {})
    context = {"validation_passed": True, "readiness": {"state": "needs_review",
               "reasons": ["Unresolved discovery gap"]}}
    CS.checkpoint(crew, context, phase="complete", pending_gates=[])
    assert CS.read_json(crew.dir, "context/resume.json")["status"] == "needs_review"
    assert CS.resume(crew.dir, "offline")._resume_checkpoint["status"] == "needs_review"


def test_fixed_draft_retires_only_generated_warnings(tmp_path):
    crew = make(tmp_path)
    crew.warnings.append("Keep this separate warning")
    writer(crew, {})
    G._finalize_warnings(crew)
    assert "CITATION OUT OF RANGE" in crew.report
    crew.report = crew.report.replace("A synthetic statement cites [8].", "Revised text.")
    G._finalize_warnings(crew)
    assert crew.report == "# Comparison\n\nRevised text.\n"
    assert crew.warnings == ["Keep this separate warning"]
    assert (crew.dir / "08_report.md").read_bytes() == crew.report.encode()


def test_legacy_resume_uses_saved_limit_and_prior_accounting(tmp_path):
    crew = make(tmp_path, max_run_seconds=10)
    crew.calls, crew.tokens = 3, 800
    CS.checkpoint(crew, {}, phase="layers", pending_gates=[])
    saved = CS.read_json(crew.dir, "context/checkpoint.json")
    saved.pop("remaining_run_seconds")
    crew._write("context/checkpoint.json", json.dumps(saved))
    restored = CS.resume(crew.dir, "offline")
    assert restored._resume_remaining_seconds == 10
    assert (restored.calls, restored.tokens) == (3, 800)


@pytest.mark.parametrize("seconds", [True, -1, 11, "10", float("nan")])
def test_bad_clock_receipt_is_not_a_new_budget(tmp_path, seconds):
    crew = make(tmp_path, max_run_seconds=10)
    CS.checkpoint(crew, {}, phase="layers", pending_gates=[])
    crew._write("context/usage_checkpoint.json", json.dumps({"remaining_run_seconds": seconds}))
    with pytest.raises(ValueError, match="remaining active time"):
        CS.resume(crew.dir, "offline")


def test_local_review_worker_never_loads_a_key_or_executes_another_node(tmp_path, monkeypatch):
    from core import providers, workspace, workspace_branch
    from core.workers import CrewWorker
    install(monkeypatch, G.Node("writer", "writer", "Writer", [], writer))
    crew = make(tmp_path)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    monkeypatch.setattr(workspace, "active_base", lambda: tmp_path)

    def forbidden(*args, **kwargs):
        pytest.fail("Local review must not load credentials or rerun the graph")

    monkeypatch.setattr(providers, "current_config", forbidden)
    monkeypatch.setattr(G, "_execute_node", forbidden)
    worker = CrewWorker(crew.question, "", {"stop": False}, resume_from=str(crew.dir),
                        review_only=True, preserve_resume_settings=True, gates_enabled=True,
                        expected_workspace_id=workspace_branch.workspace_id_for(tmp_path))
    worker.GATE_TIMEOUT_S = 2
    results, gates = [], []
    def approve(payload):
        gates.append(payload["stage"])
        worker.decide(True, gate_id=payload["gate_id"])
    worker.gate.connect(approve)
    worker.done.connect(results.append)
    worker.run()
    assert gates == ["quality"], results[-1].get("error")
    assert results[-1]["execution_status"] == "complete"
    assert not results[-1]["readiness"]["publication_ready"]
    assert results[-1]["requests_this_session"] == 0
    with pytest.raises(ValueError, match="review step changed"):
        CS.resume(crew.dir, "", review_only=True)


def test_local_review_recomputes_readiness_and_rejects_deletion_during_gate(tmp_path, monkeypatch):
    install(monkeypatch, G.Node("writer", "writer", "Writer", [], writer))
    crew = make(tmp_path)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    saved = CS.read_json(crew.dir, "context/checkpoint.json")
    saved["context"]["readiness"] = {"state": "reviewed_draft", "reasons": []}
    crew._write("context/checkpoint.json", json.dumps(saved))
    seen = []

    def approve(stage, payload):
        seen.append(payload["items"])
        (crew.dir / "08_report.md").unlink()
        return True

    restored = CS.resume(crew.dir, "", review_only=True, gate=approve)
    result = restored.run()
    assert len(seen) == 1 and "draft readiness: needs_review" in seen[0]
    assert result["execution_status"] == "error" and "draft is missing" in restored.error
    assert result["status"] == result["persistence_status"] == "save_failed"
    assert not (crew.dir / "human_decisions.json").exists()
    assert CS.final_review_only(CS.read_json(crew.dir, "context/checkpoint.json"))


def test_local_review_refuses_an_edited_draft_before_writing(tmp_path, monkeypatch):
    install(monkeypatch, G.Node("writer", "writer", "Writer", [], writer))
    crew = make(tmp_path)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    before = (crew.dir / "context/checkpoint.json").read_bytes()
    (crew.dir / "08_report.md").write_text("Edited manually", encoding="utf8")
    with pytest.raises(ValueError, match="draft is missing or has changed"):
        CS.resume(crew.dir, "", review_only=True)
    assert (crew.dir / "context/checkpoint.json").read_bytes() == before


def test_full_request_cap_still_allows_final_human_review_without_new_call(tmp_path, monkeypatch):
    from core.run_budget import RunBudget
    budget = RunBudget(max_requests=1)
    budget.reserve("already-used", 1, 1)
    install(monkeypatch, G.Node("writer", "writer", "Writer", [], writer))
    crew = make(tmp_path, production_budget=budget)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    marker = CS.read_json(crew.dir, "context/resume.json")
    assert marker["production_budget"] == {"max_requests": 1, "requests": 1}
    assert marker["progress"]["pending_gates"] == ["quality"]
    before = (crew.dir / "08_report.md").read_bytes()
    decisions = []
    restored = CS.resume(crew.dir, "offline", gate=lambda stage, _: decisions.append(stage) or True)
    result = restored.run()
    assert result["execution_status"] == "complete" and result["status"] == "needs_review"
    assert result["readiness"]["publication_ready"] is False
    assert result["production_usage"] == budget.snapshot()
    assert decisions == ["quality"]
    assert (crew.dir / "08_report.md").read_bytes() == before
    from core.crew_protocol import digest
    content_hash = digest(before.decode("utf-8"))
    for artifact in ("readiness.json", "run_diagnostics.json", "08h_task_validation.json"):
        assert CS.read_json(crew.dir, artifact)["report_sha256"] == content_hash
    assert CS.read_json(crew.dir, "run.json")["readiness"] == result["readiness"]
    assert CS.read_json(crew.dir, "context/resume.json")["status"] == "needs_review"
