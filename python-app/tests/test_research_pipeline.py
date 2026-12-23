"""Regression contracts for research order, complete audits and draft readiness."""
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_evidence as E, crew_graph as G
from core import crew_inventory as INV, crew_protocol as P, crew_state as CS
from core import crew_verifier as V, sandbox as SB, storage
from core.crew import Crew, CrewError, CrewStopped, REPORT_STRUCTURES


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    import requests
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))


def make(tmp_path, **kwargs):
    return Crew("Compare scientific findings", "test-key", out_dir=tmp_path / "runs/run-test",
                workspace_base=tmp_path, **kwargs)


def spec():
    return {**{key: "A concrete " + key for key in P.SPEC_FIELDS},
            "controls": {key: "Explicit " + key for key in P.CONTROL_FIELDS}}


def review(verdict="OK", issues=None):
    return {"scores": dict(specific=4, falsifiable=4, cost=4, novel=3), "total": 15,
            "verdict": verdict, "must_fix": issues or [], "note": "Method assessed"}


def seeded(c, n=12):
    sentences = [f"Model {i} supports controlled scientific comparison under explicit assumptions." for i in range(n)]
    c.papers = [{"title": "Controlled study", "abstract": "\n\n".join(sentences)}]
    c.literature = "\n\n".join(s + " [1]" for s in sentences)
    c.report = "# Study\n\n## 1. Introduction\n\n" + c.literature
    return sentences


def audit_reply(messages, partial=None, duplicate=False, extra=False):
    text = messages[-1]["content"]
    candidates = json.JSONDecoder().raw_decode(text.split("[CLAIM CANDIDATES]\n", 1)[1])[0]
    quotes = json.JSONDecoder().raw_decode(text.split("[QUOTE CANDIDATES]\n", 1)[1])[0]
    rows = []
    for c in candidates[:partial]:
        quote = next((q for q in quotes if q["quote"].rstrip(".") in c["claim"]), None)
        rows.append({"claim_ref": c["claim_ref"], "quote_ref": quote["quote_ref"] if quote else None,
                     "verdict": "supported" if quote else "uncertain"})
    if duplicate and rows:
        rows.append(rows[0])
    if extra:
        rows.append({"claim_ref": "D999999:9999999", "quote_ref": None, "verdict": "uncertain"})
    return json.dumps({"checks": rows})


def test_execution_follows_discovery_design_and_method_review():
    for kind in ("research", "paper", "survey", "forecast"):
        nodes = G.nodes_for_kind(kind)
        positions = {n.name: i for i, layer in enumerate(G._layers(nodes)) for n in layer}
        assert positions["literature"] < positions["design"] < positions["critic"] < positions["writer"]
        if "experiment" in positions:
            assert positions["verify"] < positions["experiment"] < positions["analysis"] < positions["writer"]
    assert [n.name for n in G._layers(G.NODES)[1]] == ["literature", "data"]


def test_partial_article_audit_preserves_missing_checks_across_batches(tmp_path):
    c = make(tmp_path, task_kind="survey", article_quality=True)
    seeded(c)
    calls = []
    c.ask = lambda role, stage, messages, **kw: calls.append(1) or audit_reply(messages, partial=1)
    audit = G._article_claim_audit(c, c.report, E.ensure(c))
    assert len(calls) == 2 * audit["batches"]
    assert audit["assigned"] == 12 and audit["assessed"] == audit["batches"]
    assert len(audit["unresolved"]) == 12 - audit["batches"] and not audit["coverage_complete"]
    assert audit["status"] == "incomplete" and audit["issues"] >= len(audit["unresolved"])


@pytest.mark.parametrize("duplicate,extra", [(True, False), (False, True)])
def test_duplicate_or_unknown_article_ids_never_pass_coverage(tmp_path, duplicate, extra):
    c = make(tmp_path, task_kind="survey", article_quality=True)
    seeded(c, 2)
    c.ask = lambda role, stage, messages, **kw: audit_reply(messages, duplicate=duplicate, extra=extra)
    audit = G._article_claim_audit(c, c.report, E.ensure(c))
    assert not audit["coverage_complete"] and audit["assignment_errors"]


@pytest.mark.parametrize("rows", [[], [{"claim_index": True, "verdict": "SUPPORTS"}],
    [{"claim_index": 0, "verdict": "SUPPORTS"}] * 3,
    [{"claim_index": 9, "verdict": "SUPPORTS"}],
    [{"claim_index": 0, "verdict": "UNKNOWN"}],
    [{"claim_index": 0, "verdict": "SUPPORTS", "confidence": "1.0"}]])
def test_malformed_citation_batch_keeps_all_assigned_claims(tmp_path, rows):
    c = make(tmp_path)
    seeded(c, 1)
    c.ask = lambda *a, **kw: json.dumps({"verifications": rows})
    result = V.verify_all_claims(c.literature, c.papers, c)
    assert result["total_claims"] == 1 and len(result["not_verified"]) == 1
    assert result["verification_rate"] == 0 and not result["coverage_complete"]


def test_missing_citation_response_is_in_denominator(tmp_path):
    c = make(tmp_path)
    seeded(c, 3)
    c.ask = lambda *a, **kw: json.dumps({"verifications": [{
        "claim_index": 0, "verdict": "SUPPORTS", "confidence": 0.8, "reason": "Supported"}]})
    result = V.verify_all_claims(c.literature, c.papers, c)
    assert result["verification_rate"] == pytest.approx(1 / 3)
    assert len(result["not_verified"]) == 2


def test_unresolved_verification_is_propagated_to_synthesis(tmp_path):
    c = make(tmp_path)
    seeded(c, 3)
    seen = []
    c.ask = lambda role, stage, messages, **kw: seen.append(messages) or '{"verifications":[]}'
    ctx = G.node_verify(c, {})
    G.node_synthesizer(c, ctx)
    assert "3 unresolved assigned claims" in seen[-1][-1]["content"]
    assert "NOT_VERIFIED" in seen[-1][-1]["content"]
    assert any("3 assigned claims remain unverified" in warning for warning in c.warnings)


def test_verifier_reads_claim_relevant_results_beyond_source_opening(tmp_path):
    c = make(tmp_path)
    c.papers = [{"abstract": "General background. " * 400,
                 "extended": "Unrelated material. " * 300 + "\nResults: controlled accuracy is 0.87.\n"}]
    c.literature = "Controlled accuracy is 0.87. [1]"
    seen = []
    c.ask = lambda role, stage, messages, **kw: seen.append(messages) or '{"verifications":[]}'
    V.verify_all_claims(c.literature, c.papers, c)
    assert "Results: controlled accuracy is 0.87" in seen[0][-1]["content"]
    assert "retrieval_coverage" in seen[0][-1]["content"]


def test_verifier_propagates_stop_instead_of_continuing(tmp_path):
    c = make(tmp_path)
    seeded(c, 1)
    c.ask = lambda *a, **kw: (_ for _ in ()).throw(CrewStopped("cancelled"))
    with pytest.raises(CrewStopped):
        V.verify_all_claims(c.literature, c.papers, c)


def test_source_retrieval_retains_methods_results_and_limits(monkeypatch):
    from core import crew_tools as T
    class Response:
        text = "".join(f"<section><h2>{title}</h2>{title} content. " + "Evidence. " * 80 + "</section>"
                       for title in ("Introduction", "Methods", "Results", "Limitations", "Conclusion"))
        def raise_for_status(self):
            pass
    monkeypatch.setattr(T.requests, "get", lambda *a, **kw: Response())
    monkeypatch.setattr(T, "_AR5IV_GAP", 0)
    text = T.tool_fulltext("2601.00001", max_chars=6000)
    # The receipt-aware collector returns source text rather than injecting
    # synthetic section labels into the excerpt. Keep each substantive section.
    assert all(f"{title} content." in text for title in ("Methods", "Results", "Limitations"))
    assert len(text) <= 6000


def test_successful_xor_and_random_seed_do_not_establish_real_data():
    for code in ("X = [[0,0],[0,1],[1,0],[1,1]]", "random.seed(7)\nread_observations()"):
        result = INV.label_results(code, {"ran": True, "is_real": True})
        assert result["is_real"] is False and result["data_kind"] == "unknown"
    result = INV.label_results("# SYNTHETIC DATA", {"ran": True})
    assert result["data_kind"] == "synthetic"
    assert not INV.scan_resources([{"abstract": "We use MNIST."}])["has_real_data"]


def test_rejected_or_malformed_method_prevents_code_generation(tmp_path):
    c = make(tmp_path)
    called = []
    c.stage4_code = lambda **kw: called.append("code")
    ctx = {"roadmap": {"experiment_spec": spec()}, "synthesis": "Evidence"}
    c.ask = lambda *a, **kw: json.dumps(review("REJECT", ["Missing data"]))
    with pytest.raises(CrewError, match="not approved"):
        G.node_critic(c, ctx)
    with pytest.raises(CrewError, match="approved"):
        G.node_experiment(c, ctx)
    assert not called


def test_successful_process_without_measurements_is_not_reviewed_research(tmp_path):
    c = make(tmp_path)
    c.results = {"ran": True, "metrics": {"DONE": "ok", "ERROR": "missing data"}}
    ctx = {"verdict": "Accept", "review": {"total": 80, "must_fix": []}}
    readiness = P.readiness(c, ctx, {"passed": True})
    assert readiness["state"] == "needs_review"
    assert any("measurements" in reason for reason in readiness["reasons"])


def test_revised_method_is_reviewed_again_before_approval(tmp_path):
    c = make(tmp_path)
    seen = []
    revised = spec()
    revised["method"] = "Corrected held-out evaluation"
    def reply(role, *args, **kw):
        seen.append(role)
        return json.dumps(revised if role == "planner" else review(
            "REVISE" if len(seen) == 1 else "OK", ["Fix split"] if len(seen) == 1 else []))
    c.ask = reply
    ctx = {"roadmap": {"experiment_spec": spec()}, "synthesis": "Evidence"}
    result = G.node_critic(c, ctx)
    assert seen == ["critic", "planner", "critic"]
    assert result["plan_verdict"] == "OK" and result["roadmap"]["experiment_spec"] == revised
    assert result["research_protocol"]["status"] == "approved"


def test_approval_timeout_does_not_auto_approve():
    from core.workers import CrewWorker
    worker = CrewWorker("q", "key", {}, gates_enabled=True)
    worker.GATE_TIMEOUT_S = 0
    with pytest.raises(CrewStopped, match="Approval gate timed out"):
        worker._gate_cb("plan", {})


def test_generated_code_cannot_fall_back_to_host_subprocess(tmp_path, monkeypatch):
    monkeypatch.setattr(SB, "detect_backends", lambda *a: ["subprocess"])
    monkeypatch.setattr(SB, "_run_subprocess", lambda *a: pytest.fail("Host process executed"))
    result = SB.run("print('ok')", tmp_path, require_isolation=True)
    assert not result.ok and result.backend == "blocked"


def test_resume_reuses_completed_peer_in_interrupted_parallel_layer(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True, run_experiments=False)
    completed = threading.Event()
    hits, fail = [], [True]
    real_checkpoint = CS.checkpoint
    def checkpoint(crew, ctx, **progress):
        real_checkpoint(crew, ctx, **progress)
        if "first" in progress.get("completed_nodes", []):
            completed.set()
    def first(crew, ctx):
        hits.append("first")
        return {"first_result": "retained"}
    def second(crew, ctx):
        hits.append("second")
        if fail[0]:
            assert completed.wait(5)
            raise CrewStopped("interrupted peer")
        assert ctx["first_result"] == "retained"
        return {}
    monkeypatch.setattr(CS, "checkpoint", checkpoint)
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **kw: [
        G.Node("first", "x", "First", [], first), G.Node("second", "x", "Second", [], second)])
    assert c.run()["status"] == "stopped"
    fail[0] = False
    restored = CS.resume(c.dir, "test-key")
    assert restored.run()["status"] == "needs_review"
    assert hits == ["first", "second", "second"]


def test_rejection_at_parallel_discovery_gate_preserves_rejected_status(tmp_path, monkeypatch):
    c = make(tmp_path, gate=lambda *a: False)
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **kw: [
        G.Node("literature", "x", "Literature", [], lambda *a: {}),
        G.Node("data", "x", "Data", [], lambda *a: {})])
    result = c.run()
    assert result["status"] == "rejected" and not result["has_report"]


def test_complete_literature_pipeline_produces_a_reviewed_draft(tmp_path, monkeypatch):
    c = make(tmp_path, task_kind="survey", article_quality=True, run_experiments=False)
    sentences = seeded(c, 7)
    report = "# Controlled comparison\n\n" + "\n\n".join(
        f"## {s['title']}\n\n{sentences[i]} [1]" for i, s in enumerate(
            REPORT_STRUCTURES['survey'][:-1]))
    report += "\n\n## References\n\n[1] Controlled study.\n"
    monkeypatch.setattr(G, "node_literature", lambda *a: {"papers": 1})
    # Rebind the node callable while keeping the actual DAG dependencies.
    monkeypatch.setattr(G, "NODES", [G.Node(n.name, n.stage, n.title, n.deps,
        (lambda *a: {"papers": 1}) if n.name == "literature" else n.fn) for n in G.NODES])
    def write_draft():
        c.report = report
        c._write("08_report.md", report)
        return report

    c.stage8_report = write_draft
    def reply(role, stage, messages, **kw):
        if role == "manager":
            return json.dumps(G.default_roadmap(c.question))
        if role == "verifier":
            items = json.loads(messages[-1]["content"].split("Claims to verify:\n", 1)[1])
            return json.dumps({"verifications": [{"claim_index": item["index"], "verdict": "SUPPORTS",
                                                 "reason": "Source supports", "confidence": .9} for item in items]})
        if role == "evidence":
            return audit_reply(messages) if "[CLAIM CANDIDATES]" in messages[-1]["content"] else '{"checks":[]}'
        if role == "reviewer":
            return '{"scores":{"novelty":20,"method":20,"clarity":20,"honesty":20},"total":80,"verdict":"Accept","must_fix":[]}'
        return "Mechanisms and comparison conditions remain bounded by source evidence."
    c.ask = reply
    summary = c.run()
    assert summary["status"] == "ok", summary
    assert (c.dir / "08_report.md").read_bytes() == report.encode("utf-8")
    assert summary["report_sha256"] == P.digest(report)
    assert summary["validation_passed"] is True
    assert summary["readiness"]["state"] == "reviewed_draft"
    assert summary["readiness"]["publication_ready"] is False
    assert (c.dir / "research_protocol.json").exists()
