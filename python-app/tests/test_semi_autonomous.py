"""Human reviews control progress without repeating completed research work."""
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_graph as G, crew_state as CS
from core import crew_tools as T, services, storage
from core.crew import Crew, CrewAwaitingApproval, CrewError, CrewStopped


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))


def make(tmp_path, **kwargs):
    return Crew("Compare the evidence for two retrieval methods", "offline-test-key",
                workspace_base=tmp_path, out_dir=tmp_path / "runs" / "reviewed",
                semi_autonomous=True, **kwargs)


def workflow(monkeypatch, events):
    def manager(crew, ctx):
        events.append("node:manager")
        return {"roadmap": {"title": "Initial direction", "subquestions": ["Compare limitations"]}}

    def literature(crew, ctx):
        events.append("node:literature")
        crew.papers = [T.normalize_paper({"title": "Retrieved paper", "id": "paper-1",
                                        "abstract": "Bounded source evidence."})]
        crew.literature = "Retrieved evidence and limitations"
        crew._write("01_papers.json", json.dumps(crew.papers))
        return {"papers": crew.papers}

    def critic(crew, ctx):
        events.append("node:critic")
        crew.proposal = "Compare both methods under the same conditions"
        return {"roadmap": {"title": "Final method", "experiment_spec": {"method": crew.proposal}},
                "plan_verdict": "OK"}

    def experiment(crew, ctx):
        events.append("node:experiment")
        return {}

    def writer(crew, ctx):
        events.append("node:writer")
        crew.report = "# Comparison\n\nEvidence remains limited.\n"
        crew._write("08_report.md", crew.report)
        return {"verdict": "Accept"}

    nodes = [G.Node("manager", "manager", "Manager", [], manager),
             G.Node("literature", "literature", "Literature", ["manager"], literature),
             G.Node("critic", "critic", "Critic", ["literature"], critic),
             G.Node("experiment", "experiment", "Experiment", ["critic"], experiment),
             G.Node("writer", "writer", "Writer", ["experiment"], writer)]
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: nodes)


def test_quality_gate_counts_only_matching_claims_and_keeps_warnings(tmp_path):
    crew = make(tmp_path)
    crew.report = "Example draft"
    crew.warnings = ["Example warning"]
    crew.article_audit = {"report_sha256": G.PROTOCOL.digest(crew.report), "assigned": 2, "assessed": 1,
                          "claims": [{"claim_ref": "a", "verdict": "uncertain"},
                                     {"claim_ref": "b", "assessment_status": "no_eligible_evidence"}],
                          "unresolved": ["b"]}
    items = "\n".join(G._gate_payload(crew, "quality", {})["items"])
    assert "Claims assessed: 1/2" in items and "Missing evidence: 1" in items
    assert "Uncertain: 1" in items and "Example warning" in items
    crew.article_audit["assessed"] = 2
    assert "Claims assessed" not in "\n".join(G._gate_payload(crew, "quality", {})["items"])
    crew.article_audit["assessed"] = 1
    crew.report += " revised"
    assert "Claims assessed" not in "\n".join(G._gate_payload(crew, "quality", {})["items"])


def test_optional_readiness_copy_cannot_abort_the_final_gate(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    crew = make(tmp_path, gate=lambda stage, payload: events.append("gate:" + stage) or True)
    write = crew._write

    def fail_projection(name, data):
        if name == "readiness.json":
            events.append(name)
            raise OSError("readiness copy unavailable")
        if name == "run.json":
            events.append(name)
        return write(name, data)

    monkeypatch.setattr(crew, "_write", fail_projection)
    result = crew.run(max_revise=0)
    assert result["execution_status"] == "complete"
    assert result["readiness_pending"] and result["persistence_status"] == "committed"
    assert events[-3:] == ["gate:quality", "run.json", "readiness.json"]
    assert CS.read_json(crew.dir, "run.json")["readiness"] == result["readiness"]


def test_four_reviews_precede_discovery_execution_and_completion(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    crew = None

    def approve(stage, payload):
        events.append("gate:" + stage)
        saved = CS.read_json(crew.dir, "context/checkpoint.json")
        assert saved["status"] == "awaiting_approval"
        assert stage in saved["progress"]["pending_gates"]
        assert payload["limits"]["max_requests"] == crew.max_requests
        assert payload["subject_sha256"]
        assert Path(payload["run_dir"]) == crew.dir
        if stage == "research_plan":
            assert (crew.dir / "00_research_plan.json").is_file()
            assert "node:literature" not in events
        if stage == "plan":
            assert "node:experiment" not in events
        if stage == "quality":
            assert (crew.dir / "08_report.md").is_file()
        return True

    crew = make(tmp_path, gate=approve)
    result = crew.run(max_revise=0)
    assert result["status"] == "needs_review"  # human acceptance cannot invent a scientific audit
    assert result["execution_status"] == "complete"
    assert events == ["node:manager", "gate:research_plan", "node:literature", "gate:literature",
                      "node:critic", "gate:plan", "node:experiment", "node:writer", "gate:quality"]
    decisions = CS.read_json(crew.dir, "human_decisions.json")["decisions"]
    assert [row["stage"] for row in decisions] == ["research_plan", "literature", "plan", "quality"]
    assert all(row["decision"] == "approved" for row in decisions)
    assert result["semi_autonomous"] and not result["pending_gates"]


def test_missing_reviewer_pauses_and_resume_cannot_disable_review(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    crew = make(tmp_path)
    assert crew.run()["status"] == "awaiting_approval"
    assert events == ["node:manager"]
    assert not crew.long_run and not crew.autonomous_web
    restored = CS.resume(crew.dir, "new-key", semi_autonomous=False)
    assert restored.semi_autonomous and restored.gates_required
    assert restored.run()["status"] == "awaiting_approval"
    assert events == ["node:manager"]
    accepted = []
    restored = CS.resume(crew.dir, "new-key", gate=lambda stage, _: accepted.append(stage) or True)
    assert restored.run(max_revise=0)["execution_status"] == "complete"
    assert events.count("node:manager") == 1
    assert accepted == ["research_plan", "literature", "plan", "quality"]


def test_pending_final_review_resumes_without_repeating_approved_milestones(tmp_path, monkeypatch):
    events, reviews = [], []
    workflow(monkeypatch, events)

    def review(stage, payload):
        reviews.append(stage)
        if stage == "quality":
            raise CrewAwaitingApproval("Review this draft later")
        return True

    crew = make(tmp_path, gate=review)
    assert crew.run(max_revise=0)["status"] == "awaiting_approval"
    before = list(events)
    resumed_reviews = []
    restored = CS.resume(crew.dir, "new-key", gate=lambda stage, _: resumed_reviews.append(stage) or True)
    assert restored.run(max_revise=0)["execution_status"] == "complete"
    assert events == before
    assert resumed_reviews == ["quality"]
    assert len(CS.read_json(crew.dir, "human_decisions.json")["decisions"]) == 4


def test_existing_autonomous_run_can_resume_with_human_review(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    nodes = G.nodes_for_kind("research")
    original_experiment = nodes[3].fn

    def interrupted(*args):
        raise CrewStopped("Interrupted before the experiment")

    nodes[3].fn = interrupted
    crew = Crew("Compare the evidence for two retrieval methods", "offline-key", long_run=True,
                workspace_base=tmp_path, out_dir=tmp_path / "runs" / "older")
    assert crew.run()["status"] == "stopped"
    assert not (crew.dir / "human_decisions.json").exists()
    # A pre-migration checkpoint has neither of the new optional fields.
    saved = CS.read_json(crew.dir, "context/checkpoint.json")
    saved.pop("semi_autonomous")
    saved.pop("gates_required")
    crew._write("context/checkpoint.json", json.dumps(saved))
    nodes[3].fn = original_experiment
    reviews = []

    def approve(stage, payload):
        reviews.append(stage)
        if stage == "research_plan":
            assert "node:experiment" not in events
            assert G._initial_roadmap(saved["context"])["title"] == "Initial direction"
        return True

    restored = CS.resume(crew.dir, "new-key", semi_autonomous=True, gate=approve)
    assert restored.run(max_revise=0)["execution_status"] == "complete"
    assert reviews == ["research_plan", "literature", "plan", "quality"]
    assert events.count("node:manager") == events.count("node:literature") == events.count("node:critic") == 1


def test_rejecting_direction_preserves_artifacts_and_blocks_discovery(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    crew = make(tmp_path, gate=lambda *a: False)
    assert crew.run()["status"] == "rejected"
    assert events == ["node:manager"]
    assert (crew.dir / "00_research_plan.json").is_file()
    assert CS.read_json(crew.dir, "human_decisions.json")["decisions"][0]["decision"] == "rejected"
    assert CS.resume(crew.dir, "new-key").run()["status"] == "awaiting_approval"


def test_truthy_text_cannot_grant_human_approval(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    crew = make(tmp_path, gate=lambda *a: "approved")
    assert crew.run()["status"] == "awaiting_approval"
    assert events == ["node:manager"]


def test_changed_draft_requires_another_human_decision(tmp_path):
    seen = []
    crew = make(tmp_path, gate=lambda stage, _: seen.append(stage) or True)
    crew.report = "Original draft"
    ctx = {"readiness": {"state": "needs_review"}}
    G._run_gate(crew, "quality", ctx)
    G._run_gate(crew, "quality", ctx)
    assert seen == ["quality"]
    crew.report = "Revised conclusion"
    G._run_gate(crew, "quality", ctx)
    assert seen == ["quality", "quality"]


def test_content_changed_during_a_review_cannot_receive_stale_approval(tmp_path):
    crew = make(tmp_path)
    crew.report = "Original draft"

    def edited(*args):
        crew.report = "Changed conclusion"
        return True

    crew.gate = edited
    ctx = {}
    with pytest.raises(CrewAwaitingApproval, match="content changed"):
        G._run_gate(crew, "quality", ctx)
    assert not ctx.get("human_decisions")


def test_external_draft_edits_are_preserved_and_cannot_be_silently_approved(tmp_path):
    crew = make(tmp_path)
    crew.report = "Original draft"
    crew._write("08_report.md", crew.report)

    def edited(*args):
        crew._write("08_report.md", "Human-edited conclusion")
        return True

    crew.gate = edited
    ctx = {}
    with pytest.raises(CrewError, match="Draft on disk changed"):
        G._run_gate(crew, "quality", ctx)
    assert (crew.dir / "08_report.md").read_text() == "Human-edited conclusion"
    assert not ctx.get("human_decisions")


def test_discovery_peers_finish_before_the_review_opens(tmp_path, monkeypatch):
    literature_done, data_done = threading.Event(), threading.Event()

    def literature(crew, ctx):
        literature_done.set()
        return {}

    def data(crew, ctx):
        assert literature_done.wait(5)
        data_done.set()
        return {}

    def review(stage, payload):
        assert data_done.is_set()
        return True

    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node("literature", "literature", "Literature", [], literature),
        G.Node("data", "data", "Data", [], data)])
    assert make(tmp_path, gate=review).run(max_revise=0)["execution_status"] == "complete"


def test_human_reading_time_does_not_exhaust_the_run_deadline(tmp_path, monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(G.time, "monotonic", lambda: clock[0])

    def review(*args):
        clock[0] += 500
        return True

    crew = make(tmp_path, gate=review)
    crew._run_deadline = 20.0
    G._run_gate(crew, "research_plan", {})
    crew._check_stop()
    assert crew._run_deadline == 520.0


def test_resume_worker_restores_saved_reviews_when_setup_is_autonomous(tmp_path, monkeypatch):
    from core.workers import CrewWorker
    events = []
    workflow(monkeypatch, events)
    crew = make(tmp_path)
    assert crew.run()["status"] == "awaiting_approval"
    worker = CrewWorker("Unused setup question", "new-key", {}, resume_from=crew.dir,
                        gates_enabled=False)
    reviews, results = [], []
    worker.gate.connect(lambda payload: reviews.append(payload["stage"]) or
                        worker.decide(True, gate_id=payload["gate_id"]))
    worker.done.connect(results.append)
    worker.run()  # no background QThread or model transport
    assert results[0]["execution_status"] == "complete"
    assert reviews == ["research_plan", "literature", "plan", "quality"]
    assert events.count("node:manager") == 1


def test_decision_is_single_use_bound_to_one_gate_and_rejects_late_clicks():
    from core.workers import CrewWorker
    worker = CrewWorker("Review this study", "test-key", {})
    worker.GATE_TIMEOUT_S = 0.5
    ids, attempts = [], []
    def respond(payload):
        token = payload["gate_id"]
        attempts.extend([worker.decide(True), worker.decide("yes", gate_id=token),
                         worker.decide(True, gate_id=ids[-1] if ids else "stale"),
                         worker.decide(not ids, gate_id=token),
                         worker.decide(True, gate_id=token)])
        ids.append(token)
    worker.gate.connect(respond)
    assert worker._gate_cb("literature", {}) is True
    assert worker._gate_cb("quality", {"gate_id": ids[0]}) is False
    assert ids[0] != ids[1] and attempts == [False, False, False, True, False] * 2
    assert not worker.decide(True, gate_id=ids[1])
    worker.GATE_TIMEOUT_S = 0
    with pytest.raises(CrewAwaitingApproval):
        worker._gate_cb("quality", {})
    assert attempts[-5:] == [False] * 5


def test_stop_during_review_cannot_be_replaced_by_approval():
    from core.workers import CrewWorker
    flag = {}
    worker = CrewWorker("Review this study", "test-key", flag)
    accepted = []
    def cancel(payload):
        flag["stop"] = True
        accepted.append(worker.decide(True, gate_id=payload["gate_id"]))
    worker.gate.connect(cancel)
    with pytest.raises(CrewStopped):
        worker._gate_cb("quality", {})
    assert accepted == [False]


def test_unanswered_worker_review_retains_a_resumable_gate(tmp_path, monkeypatch):
    from core.workers import CrewWorker
    events = []
    workflow(monkeypatch, events)
    worker = CrewWorker("Compare the evidence for retrieval", "offline-key", {},
                        workspace_base=tmp_path, out_dir=tmp_path / "runs" / "timeout",
                        autonomous_web=False)
    worker.GATE_TIMEOUT_S = 0
    results = []
    worker.done.connect(results.append)
    worker.run()
    assert results[0]["status"] == "awaiting_approval"
    assert results[0]["pending_gates"] == ["research_plan"]
    assert events == ["node:manager"]


def test_automatic_batch_callers_keep_their_existing_workflow(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    crew = Crew("An automatic frozen benchmark", "offline-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs" / "automatic")
    result = crew.run(max_revise=0)
    assert result["execution_status"] == "complete"
    assert not result["semi_autonomous"] and not result["gates_required"]
    assert not (crew.dir / "human_decisions.json").exists()


def test_desktop_resume_keeps_saved_caps_instead_of_new_setup_values(tmp_path, monkeypatch):
    from core.workers import CrewWorker

    events = []
    workflow(monkeypatch, events)
    original = make(tmp_path, max_requests=45, power_step_timeout=75)
    assert original.run()["status"] == "awaiting_approval"
    worker = CrewWorker("An unrelated future task", "offline-key", {},
                        resume_from=original.dir, max_requests=400, power_step_timeout=900,
                        preserve_resume_settings=True)
    gates, results = [], []
    worker.gate.connect(lambda payload: gates.append(payload) or
                        worker.decide(True, gate_id=payload["gate_id"]))
    worker.done.connect(results.append)
    worker.run()
    assert results[0]["execution_status"] == "complete"
    assert all(gate["limits"]["max_requests"] == 45 for gate in gates)
    saved = CS.read_json(original.dir, "context/checkpoint.json")
    assert saved["options"]["power_step_timeout"] == 75
    assert saved["max_requests"] == 45
    assert events.count("node:manager") == 1


def test_agent_activity_events_match_real_node_boundaries(tmp_path, monkeypatch):
    events = []
    workflow(monkeypatch, events)
    crew = make(tmp_path, gate=lambda *_: True)
    assert crew.run(max_revise=0)["execution_status"] == "complete"
    activity = [(step.node, step.state) for step in crew.steps if step.node]
    assert activity == [(name, state) for name in ("manager", "literature", "critic", "experiment", "writer")
                        for state in ("running", "succeeded")]
