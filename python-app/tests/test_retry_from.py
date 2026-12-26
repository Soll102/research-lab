"""Explicit retries preserve discovery and archive superseded execution evidence."""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_graph as G, crew_protocol as P, crew_state as CS
from core import services, storage, workspace as WS
from core.crew import Crew
from benchmarks.replication import retry_contract


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services, "chat_complete", lambda *a, **k: pytest.fail("Retry must not call models"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))


def saved_attempt(tmp_path):
    WS.write_text("data/input.csv", "id,vote\n1,tie\n", base=tmp_path)
    crew = Crew("Archived vote replication", "never-save-this-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs" / "test", long_run=True, run_experiments=True,
                allow_run=True, workspace_files=["data/input.csv"])
    crew._prepare_workspace_inputs()
    crew.papers = [{"id": "p", "title": "Seed paper", "abstract": "Recorded source evidence", "url": "https://example.org"}]
    crew.literature, crew.data_text, crew.evidence = "Retained source review", "Frozen file inventory", "Supported source"
    spec = {**{key: "Final " + key for key in P.SPEC_FIELDS},
            "controls": {key: "Final " + key for key in P.CONTROL_FIELDS}}
    manager = {"title": "Provisional manager scope", "experiment_spec": {"method": "Provisional method"}}
    final = {"title": "Final design", "experiment_spec": spec}
    protocol = P.build(crew, {}, spec)
    protocol.update(status="approved", method_review={"verdict": "OK", "total": 15, "must_fix": []})
    protocol = P.save(crew, protocol)
    outputs = {
        "manager": {"roadmap": manager}, "literature": {"papers": crew.papers},
        "data": {"data_text": crew.data_text}, "evidence": {"evidence": {"supported": 1}},
        "verify": {"verify": {"coverage_complete": True}}, "synthesizer": {"synthesis": "Retained synthesis"},
        "design": {"roadmap": final, "research_protocol": protocol},
        "critic": {"roadmap": final, "research_protocol": protocol, "plan_verdict": "OK", "plan_total": 15},
        "experiment": {"ran": True}, "analysis": {"analysis": "Old result analysis", "result_review": "Old result review"},
        "idea": {"ideas": "Independent future hypothesis"},
    }
    nodes = G.nodes_for_kind("research", allow_code=True)
    context = {"question": crew.question}
    for layer in G._layers(nodes):
        for node in layer:
            if node.name in outputs:
                context.update(copy.deepcopy(outputs[node.name]))
    context.update(verdict="Revise", review={"total": 90}, validation_passed=False,
                   revision_blocked=True, node_receipts={name: {
                       "state": "complete", "workflow_version": P.WORKFLOW_VERSION,
                       "output": copy.deepcopy(out), "output_sha256": P.digest(out),
                       "input_sha256": "saved-input-hash"} for name, out in outputs.items()})
    crew.code, crew.results, crew.analysis = "old code", {"ran": True, "metrics": {"old": 7}}, "Old result analysis"
    crew.report, crew.review, crew.ideas = "# Stale article", "Old result review", "Independent future hypothesis"
    crew.proposal = G.spec_text(final)
    crew.reviewer_feedback, crew.revision_request, crew.article_audit = "Stale revision", {"must_fix": ["old"]}, {"issues": 1}
    crew.calls = 7
    for name, text in {"04_experiment.py": "old code", "05_results.json": '{"old":7}',
                       "08_report.md": crew.report, "08d_article_audit.json": '{"issues":1}',
                       "roadmap.json": json.dumps(final), "03_proposal.md": crew.proposal,
                       "07_review.md": crew.review, "ideas.md": crew.ideas,
                       "02_literature.md": crew.literature, "search_log.json": '{"selected":1}',
                       "context/drafts/old/checkpoint.json": '{"stale":true}',
                       "context/drafts/old/08b_part.md": "stale writing part",
                       "context/revisions/old/checkpoint.json": '{"stale":true}',
                       "context/writing_checkpoint.json": '{"stale":true}'}.items():
        crew._write(name, text)
    CS.checkpoint(crew, context, completed_layer=8, phase="layers", completed_nodes=sorted(outputs),
                  pending_gates=[], graph_signature=P.digest([(n.name, n.deps) for n in nodes]),
                  revise_rounds=2, revision_pending="writer", prev_sig="old")
    CS.save_usage(crew)
    return crew, outputs, nodes


@pytest.mark.parametrize("selected", ["design", "experiment"])
def test_retry_archives_old_outputs_and_keeps_discovery_and_usage(tmp_path, selected):
    old, outputs, _ = saved_attempt(tmp_path)
    original_checkpoint = (old.dir / "context/checkpoint.json").read_bytes()
    retried = CS.retry_from(old.dir, selected, "new-key", max_requests=20)
    assert not retried.allow_run and retried.calls == 7 and retried.requests == 0
    from core import crew_tools as T
    assert retried.papers == [T.normalize_paper(p) for p in old.papers] and retried.literature == old.literature
    assert retried.local_inputs == old.local_inputs
    assert retried.code == "" and retried.results == {} and retried.analysis == "" and retried.report == ""
    assert retried.article_audit is None and retried.revision_request == {} and retried.reviewer_feedback == ""
    assert (old.dir / "02_literature.md").read_text() == old.literature
    assert (old.dir / "search_log.json").is_file()
    for relative in ("04_experiment.py", "05_results.json", "08_report.md", "context/writing_checkpoint.json",
                     "context/drafts/old/checkpoint.json", "context/revisions/old/checkpoint.json"):
        assert not (old.dir / relative).exists()
    archive = Path(retried.retry_archive)
    manifest = json.loads((archive / "manifest.json").read_text())
    assert manifest["status"] == "committed" and manifest["retry_from"] == selected
    assert (archive / "context/checkpoint.json").read_bytes() == original_checkpoint
    for entry in manifest["files"]:
        assert hashlib.sha256((archive / entry["path"]).read_bytes()).hexdigest() == entry["sha256"]
    context = retried._resume_checkpoint["context"]
    assert "verdict" not in context and "revision_blocked" not in context and "review" not in context
    if selected == "design":
        assert context["roadmap"] == outputs["manager"]["roadmap"]
        assert "research_protocol" not in context and retried.research_protocol is None
        assert retried.ideas == "" and not (old.dir / "ideas.md").exists()
        assert not (old.dir / "roadmap.json").exists()
    else:
        assert context["research_protocol"]["status"] == "approved"
        assert retried.ideas == old.ideas and (old.dir / "ideas.md").is_file()
        assert json.loads(retried.review)["verdict"] == "OK"
        assert (old.dir / "roadmap.json").is_file()
    assert retried._progress["revise_rounds"] == 0 and not retried._progress["revision_pending"]


@pytest.mark.parametrize("selected", ["design", "experiment"])
def test_retry_runs_only_invalidated_nodes_and_dependents(tmp_path, monkeypatch, selected):
    old, outputs, nodes = saved_attempt(tmp_path)
    calls = []
    def callback(name):
        def run(crew, context):
            calls.append(name)
            if name == "design":
                assert context["roadmap"] == outputs["manager"]["roadmap"]
            if name == "experiment":
                assert crew.code == "" and crew.results == {}
                crew.code, crew.results = "new code", {"ran": True, "metrics": {"new": 9}}
            if name == "writer":
                crew.report = "# Newly written report\n\nNew evidence."
                return {"report": crew.report}
            if name == "reviewer":
                return {"verdict": "Accept", "review": {"total": 80, "must_fix": []}}
            return copy.deepcopy(outputs[name])
        return run
    fake_nodes = [G.Node(n.name, n.stage, n.title, n.deps, callback(n.name)) for n in nodes]
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **kw: fake_nodes)
    retried = CS.retry_from(old.dir, selected, "new-key", allow_run=True)
    G.run_graph(retried, max_revise=0)
    expected = {"experiment", "analysis", "writer", "reviewer"}
    if selected == "design":
        expected |= {"design", "critic", "idea"}
    assert set(calls) == expected and len(calls) == len(expected)
    assert retried.calls == 7 and retried.allow_run


def test_unknown_retry_node_is_rejected_without_mutation(tmp_path):
    old, _, _ = saved_attempt(tmp_path)
    before = {p.relative_to(old.dir): p.read_bytes() for p in old.dir.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="Retry supports"):
        CS.retry_from(old.dir, "literature", "new-key")
    assert {p.relative_to(old.dir): p.read_bytes() for p in old.dir.rglob("*") if p.is_file()} == before
    assert not (old.dir / "context/retries").exists()


def test_writer_retry_preserves_measurements_code_and_independent_evidence(tmp_path, monkeypatch):
    old, outputs, nodes = saved_attempt(tmp_path)
    preserved = {}
    for name in ("04_experiment.py", "05_results.json", "04c_code_conformance.json",
                 "execution_manifest.json", "lab_independent_verification.json", "figure.png"):
        if not (old.dir / name).exists():
            old._write(name, "original evidence")
        preserved[name] = (old.dir / name).read_bytes()
    calls = []
    def callback(name):
        def run(crew, context):
            calls.append(name)
            assert crew.code == old.code and crew.results == old.results and crew.analysis == old.analysis
            if name == "writer":
                crew.report = "# Revised article\n\nRecorded results."
                return {"report": crew.report}
            return {"verdict": "Accept", "review": {"total": 80, "must_fix": []}}
        return run
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **kw: [
        G.Node(n.name, n.stage, n.title, n.deps, callback(n.name)) for n in nodes])
    retried = CS.retry_from(old.dir, "writer", "test-key")
    assert retried.code == old.code and retried.results == old.results
    G.run_graph(retried, max_revise=0)
    assert calls == ["writer", "reviewer"]
    assert all((old.dir / name).read_bytes() == value for name, value in preserved.items())
    assert (Path(retried.retry_archive) / "08_report.md").is_file()


def test_report_only_resume_requires_completed_valid_predecessors(tmp_path):
    from types import SimpleNamespace
    old, _, _ = saved_attempt(tmp_path)
    args = SimpleNamespace(resume_run=old.dir, retry_from=None)
    assert retry_contract.report_only_resume(args)
    for node in ("design", "experiment"):
        args.retry_from = node
        assert not retry_contract.report_only_resume(args)
    args.retry_from = "writer"
    assert retry_contract.report_only_resume(args)
    args.retry_from = "reviewer"
    assert retry_contract.report_only_resume(args)
    args.retry_from = None
    saved = CS.read_json(old.dir, "context/checkpoint.json")
    saved["context"]["node_receipts"]["experiment"]["output_sha256"] = "tampered"
    old._write("context/checkpoint.json", json.dumps(saved))
    assert not retry_contract.report_only_resume(args)
    for node in ("writer", "reviewer"):
        args.retry_from = node
        assert not retry_contract.report_only_resume(args)


def test_incomplete_or_stale_graph_does_not_qualify_for_report_budget(tmp_path):
    from types import SimpleNamespace
    old, _, _ = saved_attempt(tmp_path)
    args = SimpleNamespace(resume_run=old.dir, retry_from=None)
    saved = CS.read_json(old.dir, "context/checkpoint.json")
    completed = saved["progress"]["completed_nodes"]
    completed.remove("manager")
    old._write("context/checkpoint.json", json.dumps(saved))
    assert not retry_contract.report_only_resume(args)
    completed.append("manager")
    saved["progress"]["graph_signature"] = "different-workflow"
    old._write("context/checkpoint.json", json.dumps(saved))
    assert not retry_contract.report_only_resume(args)


def test_invalid_retained_receipt_is_rejected_before_archiving(tmp_path):
    old, _, _ = saved_attempt(tmp_path)
    record = CS.read_json(old.dir, "context/checkpoint.json")
    record["context"]["node_receipts"]["manager"]["output"]["roadmap"]["title"] = "tampered"
    old._write("context/checkpoint.json", json.dumps(record))
    with pytest.raises(ValueError, match="invalid or incomplete receipt: manager"):
        CS.retry_from(old.dir, "design", "new-key")
    assert not (old.dir / "context/retries").exists()
    assert (old.dir / "04_experiment.py").read_text() == "old code"


def test_harness_requires_resume_for_retry(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [retry_contract.__file__, "--workspace", str(tmp_path),
                        "--question-file", "notes/question.md", "--seed-paper", "seed.json", "--retry-from", "design"])
    with pytest.raises(SystemExit) as caught:
        retry_contract.main()
    assert caught.value.code == 2
    assert "--retry-from requires --resume-run" in capsys.readouterr().err


def reviewed_attempt(tmp_path):
    old, outputs, nodes = saved_attempt(tmp_path)
    current = "# Current pipeline revision\n\nThe measured result and its scope are retained."
    old.report = current
    old._write("08_report.md",current)
    record = CS.read_json(old.dir,"context/checkpoint.json")
    ctx = record["context"]
    additions = {"writer":{"report":"# Original writer article"},
                 "reviewer":{"verdict":"Revise","review":{"total":60,"must_fix":["An unresolved finding."]}}}
    for name,out in additions.items():
        ctx["node_receipts"][name] = {"state":"complete","workflow_version":P.WORKFLOW_VERSION,
            "output":out,"output_sha256":P.digest(out),"input_sha256":"prior-input"}
    ctx.update(report=current,verdict="Revise",validation_passed=False)
    old._write("peer_review.json",json.dumps(additions["reviewer"]["review"]))
    CS.checkpoint(old,ctx,completed_layer=len(G._layers(nodes))-1,phase="complete",
        completed_nodes=sorted(ctx["node_receipts"]),revise_rounds=3,revision_pending="")
    return old,nodes


@pytest.mark.parametrize("node", ["writer", "reviewer"])
def test_retry_archives_attempt_metadata_but_preserves_budget_receipts(tmp_path, node):
    from core.run_budget import RunBudget

    old, _ = reviewed_attempt(tmp_path)
    old.production_budget = RunBudget(max_requests=5)
    old.production_budget.reserve("settled", 200, 80)
    old.production_budget.settle("settled", {"usage_complete": True, "prompt": 83, "total": 40})
    old.production_budget.reserve("pending", 200, 80)
    CS.save_usage(old)
    receipt = (old.dir / "context/usage_checkpoint.json").read_bytes()
    metadata = ("run.json", "run_header.json", "run_diagnostics.json", "10_usage.json",
                "10_usage.md", "readiness.json", "REPRODUCE.md")
    for name in metadata:
        old._write(name, "old " + name)
    retried = CS.retry_from(old.dir, node, "offline")
    archive = Path(retried.retry_archive)
    assert {name for name in metadata if (old.dir / name).exists()} == set()
    for name in metadata:
        assert (archive / name).read_text() == "old " + name
    assert (old.dir / "context/usage_checkpoint.json").read_bytes() == receipt
    assert retried.production_budget.snapshot() == old.production_budget.snapshot()


def test_review_retry_preserves_current_article_experiment_and_prior_adverse_cycle(tmp_path,monkeypatch):
    old,nodes = reviewed_attempt(tmp_path)
    originals = {name:(old.dir/name).read_bytes() for name in
                 ("08_report.md","04_experiment.py","05_results.json","context/writing_checkpoint.json")}
    prior = (old.dir/"peer_review.json").read_bytes()
    calls = []
    def review(c,ctx):
        calls.append("reviewer")
        assert ctx["report"] == old.report and c.report == old.report
        return {"verdict":"Revise","review":{"total":60,"must_fix":[]}}
    monkeypatch.setattr(G,"nodes_for_kind",lambda *a,**k:[G.Node(n.name,n.stage,n.title,n.deps,
        review if n.name=="reviewer" else lambda *a:pytest.fail("A completed predecessor was rerun")) for n in nodes])
    retried = CS.retry_from(old.dir,"reviewer","test-key",max_requests=20)
    assert not retried.allow_run and retried.code == old.code and retried.results == old.results
    progress = retried._resume_checkpoint["progress"]
    assert retried._resume_checkpoint["context"]["node_receipts"]["writer"]["output"]["report"] == "# Original writer article"
    assert progress["revise_rounds"] == 0 and progress["prior_revision_rounds"] == 3 and progress["review_cycle"] == 1
    archive = Path(retried.retry_archive)
    assert (archive/"peer_review.json").read_bytes() == prior
    assert (archive/"08_report.md").read_bytes() == originals["08_report.md"]
    assert CS.read_json(archive,"context/checkpoint.json")["progress"]["revise_rounds"] == 3
    # The GUI and a later ordinary resume use the graph's default number of
    # revisions. A review-only retry must remain read-only across both paths.
    monkeypatch.setattr(G, "_defer_revision", lambda *a, **k: False)
    monkeypatch.setattr(G, "_revision_node", lambda *a: pytest.fail("Review rewrote the draft"))
    G.run_graph(retried)
    assert calls == ["reviewer"]
    assert all((old.dir/name).read_bytes()==data for name,data in originals.items())


def test_review_retry_rejects_article_changed_since_checkpoint(tmp_path):
    old,_ = reviewed_attempt(tmp_path)
    old._write("08_report.md","# A newer uncheckpointed user edit")
    checkpoint = (old.dir/"context/checkpoint.json").read_bytes()
    with pytest.raises(ValueError,match="differs from its checkpoint"):
        CS.retry_from(old.dir,"reviewer","test-key")
    assert (old.dir/"context/checkpoint.json").read_bytes() == checkpoint
    assert not list((old.dir/"context/retries").glob("*/manifest.json"))


def test_small_allowance_is_only_valid_for_verified_report_resume(tmp_path, monkeypatch, capsys):
    old, _, _ = saved_attempt(tmp_path)
    WS.write_text("notes/question.md", old.question, base=tmp_path)
    WS.write_text("seed.json", json.dumps({"id": "p", "title": "Seed paper", "url": "https://example.org"}),
                  base=tmp_path)
    monkeypatch.setattr(storage, "get_api_key", lambda: pytest.fail("Offline preflight must not read credentials"))
    base = ["--workspace", str(tmp_path), "--question-file", "notes/question.md",
            "--seed-paper", "seed.json", "--input", "data/input.csv", "--preflight"]
    resume = ["--resume-run", str(old.dir)]
    small = ["--requests", "8"]
    assert retry_contract.main(base + small + resume) == 2  # No key; not a CLI parse error.
    preflight = json.loads(capsys.readouterr().out)
    assert preflight["event"] == "PREFLIGHT" and preflight["key_configured"] is False
    assert preflight["backend_probe"]["not_required"] == "report-only resume"
    assert preflight["inputs"][0]["sha256"] == hashlib.sha256((tmp_path / "data/input.csv").read_bytes()).hexdigest()

    def rejected(options, minimum):
        with pytest.raises(SystemExit) as caught:
            retry_contract.main(base + options)
        assert caught.value.code == 2
        assert f"Use {minimum}..100 requests and 1..60 minutes" in capsys.readouterr().err

    rejected(small, 20)
    rejected(["--requests", "19"], 20)
    assert retry_contract.main(base + ["--requests", "20"]) == 2
    assert "not_required" not in json.loads(capsys.readouterr().out)["backend_probe"]
    for node in ("design", "experiment"):
        rejected(small + resume + ["--retry-from", node], 20)
    for limit in ("0", "101"):
        rejected(resume + ["--requests", limit], 1)
    monkeypatch.setattr(B, "ROLE_MODELS", {"writer": ["synthetic:free"]})
    for limit in ("1", "100"):
        assert retry_contract.main(base + resume + ["--requests", limit], key_configured=True) == 0
        assert json.loads(capsys.readouterr().out)["backend_probe"]["not_required"] == "report-only resume"

    record = CS.read_json(old.dir, "context/checkpoint.json")
    record["context"]["node_receipts"]["manager"]["output_sha256"] = "stale"
    old._write("context/checkpoint.json", json.dumps(record))
    rejected(small + resume, 20)
    for node in ("writer", "reviewer"):
        rejected(small + resume + ["--retry-from", node], 20)
    assert not (old.dir / "context/retries").exists()


def test_review_retry_requires_a_fresh_quality_decision_on_the_same_article(tmp_path):
    old, _ = reviewed_attempt(tmp_path)
    ctx = CS.read_json(old.dir, "context/checkpoint.json")["context"]
    before = P.digest(G._gate_subject(old, "quality", ctx))
    ctx["human_decisions"] = [{"stage": "quality", "decision": "approved", "subject_sha256": before}]
    assert G._gate_approved(old, "quality", ctx)
    CS.checkpoint(old, ctx)
    retried = CS.retry_from(old.dir, "reviewer", "offline")
    assert retried.report == old.report
    assert not G._gate_approved(retried, "quality", retried._graph_context)
    assert retried._graph_context["human_decisions"] == ctx["human_decisions"]
    current = P.digest(G._gate_subject(retried, "quality", retried._graph_context))
    retried._graph_context["human_decisions"].append(
        {"stage": "quality", "decision": "approved", "subject_sha256": current})
    assert G._gate_approved(retried, "quality", retried._graph_context)


def test_reviewer_retry_may_not_restart_the_writer_on_resume(tmp_path):
    old, _ = reviewed_attempt(tmp_path)
    retried = CS.retry_from(old.dir, "reviewer", "offline")
    CS.checkpoint(retried, retried._graph_context, revision_pending="writer")
    reopened = CS.resume(old.dir, "offline")
    with pytest.raises(Exception, match="review scope changed"):
        G.run_graph(reopened)
    assert (old.dir / "08_report.md").read_text(encoding="utf-8") == old.report


@pytest.fixture
def eligible_attempt(tmp_path, monkeypatch):
    from core import research_sharing, sharing_store
    from core.run_budget import RunBudget
    monkeypatch.setattr(WS, "active_base", lambda: tmp_path)
    old, nodes = reviewed_attempt(tmp_path)
    old.max_requests = 16
    old.production_budget = RunBudget(max_tokens=85_000, max_requests=16)
    for index in range(7):
        old.production_budget.reserve(f"initial-{index}", 100, 60)
        old.production_budget.settle(f"initial-{index}", None if not index else {
            "usage_complete": True, "prompt": 40, "total": 30})
    CS.checkpoint(old, CS.read_json(old.dir, "context/checkpoint.json")["context"])
    CS.save_usage(old)
    sharing_store.update_store(tmp_path, lambda store: research_sharing.grant(
        store, {"id": "fixture", "kind": "material", "sha256": old.local_inputs[0]["sha256"]},
        "provider", "openrouter", reviewer="tester", granted_at="2026-12-26T00:00:00Z"))
    return old, nodes


def _retry_coordinator(old, plan, **kwargs):
    from core.run_coordinator import RunCoordinator
    def synthetic_gate(payload):
        assert coordinator.approve(True, gate_id=payload["gate_id"], subject_sha256=payload["subject_sha256"])

    coordinator = RunCoordinator(on_gate=synthetic_gate, gate_timeout_s=3)
    coordinator.prepare(old.question, "offline", workspace_base=old.workspace_base, resume_from=old.dir,
                        max_requests=999, max_tokens=500_000, retry_plan=plan, **kwargs)
    return coordinator


@pytest.mark.parametrize("node", ["reviewer", "writer"])
def test_coordinator_replays_only_confirmed_nodes_and_preserves_budget(eligible_attempt, tmp_path, monkeypatch, node):
    from core.selective_rerun import prepare_retry
    old, nodes = eligible_attempt
    before = old.report
    monkeypatch.setattr(storage, "get_openrouter_api_key", lambda: pytest.fail("Preview read secret"))
    plan = prepare_retry(old.dir, node, workspace_base=tmp_path)
    assert plan.used == 7 and plan.remaining == 9 and plan.seconds is None
    assert (plan.held_tokens, plan.known_tokens, plan.unknown_usage) == (160, 420, 1)
    assert not (old.dir / "context/retries").exists()
    monkeypatch.setattr(storage, "get_openrouter_api_key", lambda: "offline")
    seen = []

    def run_node(name):
        def run(crew, ctx):
            assert not crew.allow_run
            assert crew.production_budget.max_requests == 16
            assert crew.max_requests == 16
            assert name in plan.repeat
            seen.append(name)
            crew.retry_guard()
            crew.production_budget.reserve(name, 150, 100)
            crew.production_budget.settle(name, {"usage_complete": True, "prompt": 65, "total": 32})
            CS.save_usage(crew)
            if name == "writer":
                crew.report = "# Fresh version"
                crew._write("08_report.md", crew.report)
                return {"report": crew.report}
            return {"verdict": "Accept", "review": {"total": 90, "must_fix": []}}
        return run

    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node(n.name, n.stage, n.title, n.deps, run_node(n.name)) for n in nodes])
    result = _retry_coordinator(old, plan).resume()
    assert result["execution_status"] == "complete", result.get("error")
    assert seen == (["reviewer"] if node == "reviewer" else ["writer", "reviewer"])
    assert result["production_usage"]["requests"] == 7 + len(seen)
    usage = result["selective_usage"]
    assert usage["original_http"] == 7 and usage["difference"] == len(seen) - 7
    assert usage["attempt_known_tokens"] == 97 * len(seen)
    assert usage["attempt_unknown_usage"] == 0 and usage["unknown_usage"] == 1
    assert (old.dir / "08_report.md").read_text(encoding="utf-8") == (
        before if node == "reviewer" else "# Fresh version")
    assert (old.dir / "context/usage_checkpoint.json").is_file()
    assert (old.dir / "04_experiment.py").read_text(encoding="utf-8") == "old code"
    assert _retry_coordinator(old, plan).resume()["execution_status"] == "error"
    assert len(list((old.dir / "context/retries").iterdir())) == 1
    new = prepare_retry(old.dir, "reviewer", workspace_base=tmp_path)
    assert new.original_requests == 7 and new.remaining == 9 - len(seen)


@pytest.mark.parametrize("change", ["workspace", "grant", "report", "settings", "source",
                                    "ledger", "checkpoint", "stopped"])
def test_retry_detects_changed_consent_before_archiving(eligible_attempt, tmp_path, monkeypatch, change):
    from core import selective_rerun as R, sharing_store
    old, _ = eligible_attempt
    plan = R.prepare_retry(old.dir, "reviewer", workspace_base=tmp_path)
    coordinator = _retry_coordinator(old, plan)
    if change == "workspace":
        monkeypatch.setattr(WS, "active_base", lambda: tmp_path / "other")
    elif change == "grant":
        sharing_store.update_store(tmp_path, lambda s: {**s, "grants": []})
    elif change == "report":
        old._write("08_report.md", "Edited in another window")
    elif change == "settings":
        monkeypatch.setattr(storage, "openrouter_quota_scope", lambda: "another-account")
    elif change == "source":
        WS.write_text("data/input.csv", "id,vote\n1,changed\n", base=tmp_path)
    elif change == "ledger":
        old.production_budget.reserve("outstanding", 10, 10)
        CS.save_usage(old)
    elif change == "checkpoint":
        saved = CS.read_json(old.dir, "context/checkpoint.json")
        saved["options"]["article_words"] += 1
        old._write("context/checkpoint.json", json.dumps(saved))
    else:
        coordinator.stop()
    result = coordinator.resume()
    assert result is None or result["execution_status"] in {"error", "stopped"}
    assert not (old.dir / "context/retries").exists()
    assert (old.dir / "peer_review.json").is_file()


def test_retry_enforces_source_and_grant_after_wait_and_restart(eligible_attempt, tmp_path, monkeypatch):
    from core import selective_rerun as R, sharing_store
    old, _ = eligible_attempt
    plan = R.prepare_retry(old.dir, "reviewer", workspace_base=tmp_path)
    crew = CS.retry_from(old.dir, "reviewer", "offline", retry_plan=plan, max_requests=16)
    resumed = CS.resume(old.dir, "offline", allow_run=True, max_requests=16)
    assert not resumed.allow_run
    monkeypatch.setattr(B.BUDGET, "wait_slot", lambda *a, **kw:
                        sharing_store.update_store(tmp_path, lambda s: {**s, "grants": []}))
    with pytest.raises(PermissionError):
        resumed._reserve_request(plan.models[0], "review", "reviewer")
    assert resumed.calls == old.calls
    with pytest.raises(PermissionError):
        crew.retry_guard()
    with pytest.raises(PermissionError):
        CS.resume(old.dir, "offline", max_requests=16)


def test_new_confirmation_replaces_stale_scope_but_resume_cannot(eligible_attempt, tmp_path):
    from core import selective_rerun as R, sharing_store
    old, _ = eligible_attempt
    first = R.prepare_retry(old.dir, "reviewer", workspace_base=tmp_path)
    previous = CS.retry_from(old.dir, "reviewer", "offline", retry_plan=first, max_requests=16)
    previous.production_budget.reserve("first-review", 100, 50)
    previous.production_budget.settle("first-review", {"usage_complete": True, "prompt": 51, "total": 20})
    CS.save_usage(previous)
    # A new sharing revision leaves the selected source authorized.
    sharing_store.update_store(tmp_path, lambda s: s)
    with pytest.raises(PermissionError, match="Review again"):
        CS.resume(old.dir, "offline", max_requests=16)
    with pytest.raises(PermissionError, match="Preview again"):
        CS.retry_from(old.dir, "reviewer", "offline", retry_plan=first, max_requests=16)
    fresh = R.prepare_retry(old.dir, "reviewer", workspace_base=tmp_path)
    assert fresh.scope_sha256 != first.scope_sha256 and fresh.used == 8
    current = CS.retry_from(old.dir, "reviewer", "offline", retry_plan=fresh, max_requests=16)
    reopened = CS.resume(old.dir, "offline", max_requests=16)
    assert reopened._progress["selective_retry"] == fresh.receipt()
    assert reopened.production_budget.snapshot() == previous.production_budget.snapshot()
    current.retry_guard()
    reopened.retry_guard()
    sharing_store.update_store(tmp_path, lambda s: s)
    with pytest.raises(PermissionError, match="Review again"):
        reopened.retry_guard()


def test_retry_preflight_preserves_edit_after_archive_copy(eligible_attempt, tmp_path, monkeypatch):
    from core.selective_rerun import prepare_retry
    old, _ = eligible_attempt
    plan = prepare_retry(old.dir, "writer", workspace_base=tmp_path)
    article = old.dir / "08_report.md"
    checkpoint = old.dir / "context/checkpoint.json"
    prior = checkpoint.read_bytes()
    write = WS.atomic_write

    def edit_after_archive(path, data, **kwargs):
        result = write(path, data, **kwargs)
        if path.name == "manifest.json" and path.parent.parent.name == "retries":
            article.write_bytes(b"Newer unsaved review")
        return result

    monkeypatch.setattr(WS, "atomic_write", edit_after_archive)
    with pytest.raises(ValueError, match="Artifact changed"):
        CS.retry_from(old.dir, "writer", "offline", retry_plan=plan, max_requests=16)
    assert article.read_bytes() == b"Newer unsaved review"
    assert checkpoint.read_bytes() == prior


def test_retry_rollback_restores_only_its_own_writes(eligible_attempt, tmp_path, monkeypatch):
    from core.selective_rerun import prepare_retry
    old, _ = eligible_attempt
    plan = prepare_retry(old.dir, "writer", workspace_base=tmp_path)
    article = old.dir / "08_report.md"
    originals = {rel: (old.dir / rel).read_bytes() for rel in (
        "context/checkpoint.json", "context/resume.json", "peer_review.json", "context/writing_checkpoint.json")}
    publish = CS._publish_retry_file

    def fail_publication(staged, target):
        if staged.name.startswith(".new-") and target.name == "resume.json":
            assert not article.exists()
            article.write_bytes(b"New manuscript created during rollback")
            raise OSError("interrupted marker publication")
        publish(staged, target)

    monkeypatch.setattr(CS, "_publish_retry_file", fail_publication)
    with pytest.raises(OSError, match="interrupted marker publication"):
        CS.retry_from(old.dir, "writer", "offline", retry_plan=plan, max_requests=16)
    assert article.read_bytes() == b"New manuscript created during rollback"
    assert all((old.dir / name).read_bytes() == data for name, data in originals.items())
    archive, = (old.dir / "context/retries").iterdir()
    assert (archive / "08_report.md").read_bytes() == old.report.encode()
