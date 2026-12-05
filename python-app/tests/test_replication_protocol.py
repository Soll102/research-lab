"""Regressions for reviewed archived-data recalculation and malformed model output."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_graph as G, crew_protocol as P, storage
from core.crew import Crew, CrewError


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    return Crew("Recalculate all eligible archived judgments under the attached protocol", "test-key",
                out_dir=tmp_path / "runs/run-test", workspace_base=tmp_path)


def design():
    return {**{key: "Explicit " + key for key in P.SPEC_FIELDS}, "method": "Use every eligible vote",
            "controls": {**{key: "Explicit " + key for key in P.CONTROL_FIELDS},
                         "split": "Not applicable: no model or threshold is fitted"}}


def review(verdict="OK", total=15, issues=()):
    return {"scores": dict(specific=4, falsifiable=4, cost=4, novel=3),
            "total": total, "verdict": verdict, "must_fix": list(issues), "note": "Method checked"}


def test_legacy_total_is_discarded_without_losing_revision_findings(crew):
    first = {"scores": dict(specific=3, falsifiable=3, cost=4, novel=1),
             "total": 2.75, "verdict": "REVISE", "must_fix": ["Use the full eligible cohort"]}
    revised = design()
    replies = iter([json.dumps(first), json.dumps(revised), json.dumps(review())])
    calls = []
    def ask(role, stage, messages, **kwargs):
        calls.append((role, messages, kwargs))
        return next(replies)
    crew.ask = ask
    result = G.node_critic(crew, {"roadmap": {"experiment_spec": design()}})
    assert [item[0] for item in calls] == ["critic", "planner", "critic"]
    revision_payload = json.loads(calls[1][1][-1]["content"])
    assert "total" not in revision_payload["review"] and "scores" not in revision_payload["review"]
    assert revision_payload["review"]["verdict"] == "REVISE"
    assert revision_payload["review"]["must_fix"] == first["must_fix"]
    assert result["research_protocol"]["status"] == "approved"
    assert result["roadmap"]["experiment_spec"] == revised


def test_score_only_method_response_cannot_approve_execution(crew):
    calls = []
    def ask(*args, **kwargs):
        calls.append(1)
        return json.dumps({"scores": dict(specific=5, falsifiable=5, cost=5, novel=5), "total": 20})
    crew.ask = ask
    with pytest.raises(CrewError, match="not approved"):
        G.node_critic(crew, {"roadmap": {"experiment_spec": design()}})
    assert len(calls) == 2
    assessment = json.loads((crew.dir / "03b_critic_plan.json").read_text(encoding="utf-8"))
    assert assessment["verdict"] == "REJECT" and assessment["total"] is None
    assert not crew.research_protocol


def test_format_repair_cannot_remove_a_rejection_or_its_findings(crew):
    rejected = review("REJECT", issues=["Unreadable archived input"])
    rejected["must_fix"].append(None)
    replies = iter([json.dumps(rejected), json.dumps(review())])
    crew.ask = lambda *args, **kwargs: next(replies)
    with pytest.raises(CrewError, match="not approved"):
        G.node_critic(crew, {"roadmap": {"experiment_spec": design()}})
    assessment = json.loads((crew.dir / "03b_critic_plan.json").read_text(encoding="utf-8"))
    assert assessment["verdict"] == "REJECT"
    assert "Unreadable archived input" in assessment["must_fix"]


def test_incomplete_revision_gets_one_schema_retry_and_fresh_method_review(crew):
    replies = iter([json.dumps(review("REVISE", issues=["Resolve cohort"])),
                    '{"method":"Partial design', json.dumps(design()), json.dumps(review())])
    calls = []
    def ask(role, stage, messages, **kwargs):
        calls.append(role)
        return next(replies)
    crew.ask = ask
    result = G.node_critic(crew, {"roadmap": {"experiment_spec": design()}})
    assert calls == ["critic", "planner", "planner", "critic"]
    assert result["plan_verdict"] == "OK"
    assert (crew.dir / "03a_revised_design_attempt_1.md").read_text(encoding="utf-8").endswith("Partial design")


def test_repeated_incomplete_revision_stays_blocked(crew):
    replies = iter([json.dumps(review("REVISE", issues=["Resolve cohort"])), "{", "{"])
    crew.ask = lambda *args, **kwargs: next(replies)
    with pytest.raises(CrewError, match="Revised design invalid"):
        G.node_critic(crew, {"roadmap": {"experiment_spec": design()}})
    assert not (crew.dir / "03a_revised_design.md").is_file()
    assert not crew.research_protocol


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), "4"])
def test_legacy_method_scores_have_no_effect_on_findings(bad):
    item = review()
    item["scores"]["specific"] = bad
    checked = P.method_review(item)
    assert checked["verdict"] == "OK" and checked["scored"] is False
    assert "scores" not in checked and "total" not in checked


def test_nested_replication_tables_count_as_measurements(crew):
    crew.results = {"ran": True, "metrics": {"cells": [{"counts": {"agree": 886, "eligible": 1343}}]}}
    status = P.readiness(crew, {"verdict": "Accept", "review": {"total": 80, "must_fix": []}}, {"passed": True})
    assert status["state"] == "reviewed_draft"
    assert status["publication_ready"] is False


def test_nested_flags_and_nonfinite_values_are_not_measurements(crew):
    crew.results = {"ran": True, "metrics": {"cells": [{"ok": True, "percent": float("nan")}],
                                               "message": "DONE: ok"}}
    status = P.readiness(crew, {"verdict": "Accept", "review": {"total": 80, "must_fix": []}}, {"passed": True})
    assert status["state"] == "needs_review"
    assert any("measurements" in reason for reason in status["reasons"])


def test_approved_protocol_binds_its_original_frozen_inputs(crew):
    snapshot = crew.dir / "inputs/protocol.md"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_text("Use all released observations", encoding="utf-8")
    crew.local_inputs = [{"path": "notes/protocol.md", "snapshot": "inputs/protocol.md", "sha256": "first"}]
    binding = P.input_binding(crew)
    protocol = P.build(crew, {}, design())
    assert protocol["input_binding_sha256"] == binding
    crew.local_inputs[0]["sha256"] = "second"
    assert P.input_binding(crew) != binding


def assert_uncertainty_contract(messages):
    policy = messages[0]["content"]
    for required in ("resampling count", "resampling unit", "random seed", "retained multiplicity",
                     "within-cluster dependence", "No fitting does not make descriptive uncertainty inapplicable"):
        assert required in policy


def test_archived_design_prompt_retains_descriptive_uncertainty_contract(crew):
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(messages)
        return json.dumps(design())
    crew.ask = ask
    G.node_design(crew, {"roadmap": {}})
    assert_uncertainty_contract(seen[0])
    assert "controls.uncertainty" in seen[0][0]["content"]
    assert "controls.seeds" in seen[0][0]["content"]


def test_method_review_and_revision_prompts_keep_uncertainty_contract(crew):
    seen = []
    replies = iter([json.dumps(review("REVISE", issues=["Restore requested cluster uncertainty"])),
                    json.dumps(design()), json.dumps(review())])
    def ask(role, stage, messages, **kwargs):
        seen.append((role, messages))
        return next(replies)
    crew.ask = ask
    G.node_critic(crew, {"roadmap": {"experiment_spec": design()}})
    for role, messages in seen:
        assert_uncertainty_contract(messages)
        if role == "critic":
            assert "return REVISE" in messages[0]["content"]


def test_spec_normalization_excludes_governance_and_supplemental_fields():
    proposed = design()
    proposed.update(critic_status="pending", critic_approval_required_before_execution="Obtain approval",
                    resolved_findings=["Addressed"], falsification_criteria_revision=["Stronger criterion"])
    proposed["controls"]["approval"] = "pending"
    canonical = P.validate_spec(proposed)
    assert set(canonical) == set(P.SPEC_FIELDS) | {"controls"}
    assert set(canonical["controls"]) == set(P.CONTROL_FIELDS)
    assert canonical["success"] == proposed["success"]
    assert proposed["critic_status"] == "pending"  # Raw proposal remains available to its caller.


def test_critic_receives_canonical_design_without_pending_governance(crew):
    proposed = design()
    proposed.update(critic_status="pending", critic_approval_required_before_execution="Obtain approval")
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(messages)
        return json.dumps(review())
    crew.ask = ask
    result = G.node_critic(crew, {"roadmap": {"experiment_spec": proposed},
                                 "research_protocol": {"status": "pending", "protocol": proposed,
                                                       "sources": [{"id": "source-1"}]}})
    payload = json.loads(seen[0][-1]["content"])
    assert "critic_status" not in payload["design"]
    assert "status" not in payload["source_context"]
    assert "protocol" not in payload["source_context"]
    assert payload["source_context"]["sources"] == [{"id": "source-1"}]
    assert "current method reviewer" in seen[0][0]["content"]
    assert "not approval state" in seen[0][0]["content"]
    assert result["research_protocol"]["status"] == "approved"
    assert "critic_status" not in result["roadmap"]["experiment_spec"]


def test_circular_reviewer_finding_does_not_automatically_grant_approval(crew):
    pending = design()
    pending["critic_status"] = "pending"
    circular = {"scores": dict(specific=4, falsifiable=4, cost=1, novel=1), "total": 10,
                "verdict": "REVISE", "must_fix": ["Obtain the required critic approval before execution"]}
    replies = iter([json.dumps(circular), json.dumps(pending), json.dumps(circular)])
    crew.ask = lambda *args, **kwargs: next(replies)
    with pytest.raises(CrewError, match="not approved"):
        G.node_critic(crew, {"roadmap": {"experiment_spec": pending}})
    assert not crew.research_protocol
    raw = json.loads((crew.dir / "03a_revised_design.md").read_text(encoding="utf-8"))
    assert raw["critic_status"] == "pending"
    decision = json.loads((crew.dir / "03b_critic_plan.json").read_text(encoding="utf-8"))
    assert decision["verdict"] == "REVISE"


def test_design_and_revision_put_complete_success_criteria_in_canonical_field(crew):
    seen = []
    proposed = design()
    def ask(role, stage, messages, **kwargs):
        seen.append(messages)
        return json.dumps(proposed)
    crew.ask = ask
    G.node_design(crew, {"roadmap": {}})
    initial = seen[-1][0]["content"]
    assert "expected numerator comparison" in initial and "explicitly in success" in initial
    replies = iter([json.dumps(review("REVISE", issues=["Add numerator comparison"])),
                    json.dumps(proposed), json.dumps(review())])
    def revise(role, stage, messages, **kwargs):
        seen.append(messages)
        return next(replies)
    crew.ask = revise
    G.node_critic(crew, {"roadmap": {"experiment_spec": proposed}})
    revision = seen[-2][0]["content"]
    assert "expected numerator comparison" in revision and "explicitly in success" in revision
    assert "stronger falsification criteria belong in success" in revision


def test_pre_code_review_uses_plan_only_without_stale_generated_narrative(crew):
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append((messages, kwargs))
        return json.dumps(review())
    crew.ask = ask
    G.node_critic(crew, {"roadmap": {"experiment_spec": design()},
                        "synthesis": "STALE_SHIPPED_CODE_NARRATIVE",
                        "verify": {"total": 12, "verified": 9, "unresolved": 2, "suspect": 1,
                                   "coverage_complete": False,
                                   "findings": [{"text": "STALE_SHIPPED_CODE_NARRATIVE"}]}})
    messages, kwargs = seen[0]
    payload = json.loads(messages[-1]["content"])
    assert payload["phase"] == "pre_code_generation"
    assert payload["review_scope"] == "method_plan_only"
    assert payload["implementation_provided"] is False and payload["results_provided"] is False
    assert payload["verification_summary"] == {"total": 12, "verified": 9, "unresolved": 2,
                                                "suspect": 1, "coverage_complete": False}
    assert "synthesis" not in payload and "evidence" not in payload
    assert "STALE_SHIPPED_CODE_NARRATIVE" not in json.dumps(payload)
    assert kwargs["include_run_memory"] is False
    assert "absence of implementation" in messages[0]["content"]
    assert "not a must_fix on its own" in messages[0]["content"]


def test_method_format_repair_and_revision_exclude_generated_run_memory(crew):
    seen = []
    malformed = review("REVISE", issues=["Specify cluster dependence"])
    malformed["must_fix"].append(None)
    replies = iter([json.dumps(malformed), json.dumps(review("REVISE", issues=["Specify cluster dependence"])),
                    json.dumps(design()), json.dumps(review())])
    def ask(role, stage, messages, **kwargs):
        seen.append((role, messages, kwargs))
        return next(replies)
    crew.ask = ask
    G.node_critic(crew, {"roadmap": {"experiment_spec": design()},
                        "synthesis": "STALE_SHIPPED_CODE_NARRATIVE"})
    assert [role for role, _, _ in seen] == ["critic", "critic", "planner", "critic"]
    for role, messages, kwargs in seen:
        assert kwargs["include_run_memory"] is False
        assert "STALE_SHIPPED_CODE_NARRATIVE" not in json.dumps(messages)
        if role == "planner":
            payload = json.loads(messages[-1]["content"])
            assert payload["phase"] == "pre_code_generation"
            assert payload["implementation_provided"] is False and payload["results_provided"] is False


def test_absence_of_code_finding_does_not_automatically_become_acceptance(crew):
    needs_code = review("REVISE", issues=["Implement the requested bootstrap before approval"])
    replies = iter([json.dumps(needs_code), json.dumps(design()), json.dumps(needs_code)])
    crew.ask = lambda *args, **kwargs: next(replies)
    with pytest.raises(CrewError, match="not approved"):
        G.node_critic(crew, {"roadmap": {"experiment_spec": design()}})
    decision = json.loads((crew.dir / "03b_critic_plan.json").read_text(encoding="utf-8"))
    assert decision["verdict"] == "REVISE" and decision["must_fix"] == needs_code["must_fix"]
    assert not crew.research_protocol
