"""Bounded implementation conformance must precede every real execution."""
import json
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_code_review as R, crew_graph as G, crew_protocol as P, sandbox as SB, services, storage
from core.crew import Crew, CrewError

CODE = "import json\nvalues = [1, 2]\nprint('RESULT_JSON: ' + json.dumps({'sum': sum(values)}))\nprint('DONE: ok')\n"
FIXED = CODE.replace("[1, 2]", "[1, 2, 3]")


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    c = Crew("Evaluate a deterministic calculation", "test-key", out_dir=tmp_path / "runs/run-test",
             workspace_base=tmp_path)
    spec = {**{key: "Explicit " + key for key in P.SPEC_FIELDS},
            "controls": {key: "Explicit " + key for key in P.CONTROL_FIELDS}}
    c.research_protocol = P.save(c, {**P.build(c, {}, spec), "status": "approved"})
    c.code = CODE
    return c


def judgment(code=CODE, failed=None, assigned=None):
    # A mocked model supplies complete anchored assignment coverage. These tests
    # check the orchestration contract, not the mocked judgment's scientific merit.
    assigned = assigned if assigned is not None else R.requirements(judgment.crew)
    failed = failed if any(item["id"] == failed for item in assigned) else None
    return json.dumps({"verdict": "REVISE" if failed else "OK", "must_fix": ["Implement " + failed] if failed else [],
                       "checks": [{"requirement_id": item["id"],
                                   "status": "fail" if item["id"] == failed else "pass",
                                   "reason": "Missing required implementation" if item["id"] == failed else "Code assessed",
                                   "code_ref": None if item["id"] == failed else "L3"}
                                  for item in assigned]})


def batch_judgment(messages, failed=None):
    payload = json.loads(messages[-1]["content"])
    return judgment(failed=failed, assigned=payload["requirements"])


def test_complete_review_binds_actual_code_method_and_input_receipt(crew):
    judgment.crew = crew
    seen = []
    crew.ask = lambda role, stage, messages, **kw: seen.append((role, messages, kw)) or batch_judgment(messages)
    assert R.ensure(crew, CODE) == CODE
    receipt = R.require(crew, CODE)
    assert receipt["approved"] is True and receipt["coverage_complete"]
    assert receipt["code_sha256"] == P.digest(CODE)
    assert receipt["plan_sha256"] == P.digest(crew.research_protocol["protocol"])
    payload = json.loads(seen[0][1][-1]["content"])
    assert payload["phase"] == "pre_execution" and payload["implementation_provided"] is True
    assert payload["results_provided"] is False and payload["actual_code"] == R.numbered_code(CODE)
    assert payload["line_count"] == len(CODE.splitlines())
    assert payload["execution_input_paths"] == []
    assert SB.CODE_SOURCE_REUSE_HINT in seen[0][1][0]["content"]
    assert seen[0][2]["include_run_memory"] is False
    assert seen[0][2]["effort_override"] == "low" and seen[0][2]["want_tokens"] >= 4000
    assert P.execution_manifest(crew)["code_conformance"] == receipt


def test_failed_control_repairs_then_re_reviews_changed_code(crew):
    judgment.crew = crew
    repaired = [False]
    calls = []
    def ask(role, stage, messages, **kwargs):
        calls.append((role, messages, kwargs))
        if role == "coder":
            repaired[0] = True
            return "```python\n" + FIXED + "```"
        return batch_judgment(messages, failed=None if repaired[0] else "controls.uncertainty")
    crew.ask = ask
    assert R.ensure(crew, CODE) == FIXED
    assert [item[0] for item in calls] == ["critic"] * 6 + ["coder"] + ["critic"] * 6
    assert SB.CODE_SOURCE_REUSE_HINT in calls[6][1][0]["content"]
    assert json.loads(calls[6][1][-1]["content"])["approved_method"] == crew.research_protocol["protocol"]
    assert json.loads(calls[7][1][-1]["content"])["actual_code"] == R.numbered_code(FIXED)
    assert json.loads(calls[6][1][-1]["content"])["actual_code_raw"] == CODE
    assert all(item[2]["include_run_memory"] is False for item in calls)
    assert (crew.dir / "04c_001_code_attempt_1.py").read_text(encoding="utf-8") == CODE
    assert R.require(crew, FIXED)["code_sha256"] == P.digest(FIXED)


def test_repeated_missing_bootstrap_blocks_after_two_repairs(crew):
    judgment.crew = crew
    calls = []
    def ask(role, stage, messages, **kwargs):
        calls.append(role)
        return batch_judgment(messages, failed="controls.uncertainty") if role == "critic" else "```python\n" + FIXED + "```"
    crew.ask = ask
    with pytest.raises(CrewError, match="bounded repairs"):
        R.ensure(crew, CODE)
    assert calls == ["critic"] * 6 + ["coder"] + ["critic"] * 6 + ["coder"] + ["critic"] * 6
    assert crew.code_conformance["approved"] is False


@pytest.mark.parametrize("damage", ["missing", "duplicate", "false_reference", "malformed_id", "malformed_status", "malformed_verdict"])
def test_incomplete_or_unanchored_code_checks_never_approve(crew, damage):
    judgment.crew = crew
    data = json.loads(judgment(assigned=R.requirements(crew)[:3]))
    if damage == "missing":
        data["checks"].pop()
    elif damage == "duplicate":
        data["checks"][-1] = data["checks"][0]
    elif damage == "false_reference":
        data["checks"][0]["code_ref"] = "L999"
    elif damage == "malformed_id":
        data["checks"][0]["requirement_id"] = []
    elif damage == "malformed_status":
        data["checks"][0]["status"] = []
    else:
        data["verdict"] = []
    crew.ask = lambda *args, **kwargs: json.dumps(data)
    with pytest.raises(CrewError, match="incomplete"):
        R.ensure(crew, CODE)
    assert crew.code_conformance["approved"] is False


def test_invalid_python_repair_never_gets_reviewed_or_executed(crew):
    judgment.crew = crew
    calls = []
    def ask(role, stage, messages, **kwargs):
        calls.append(role)
        return batch_judgment(messages, failed="runtime_integrity") if role == "critic" else "```python\nprint(\n```"
    crew.ask = ask
    with pytest.raises(CrewError, match="invalid Python"):
        R.ensure(crew, CODE)
    assert calls == ["critic"] * 6 + ["coder"]
    assert crew.code_conformance["approved"] is False


def test_execution_receipt_rejects_changed_code_or_approved_method(crew):
    judgment.crew = crew
    crew.ask = lambda role, stage, messages, **kwargs: batch_judgment(messages)
    R.ensure(crew, CODE)
    with pytest.raises(CrewError, match="changed after conformance"):
        R.require(crew, FIXED)
    crew.research_protocol["protocol"]["method"] = "A changed method"
    with pytest.raises(CrewError, match="changed after conformance"):
        R.require(crew, CODE)


def test_repeated_reviews_keep_unique_attempt_artifacts(crew):
    judgment.crew = crew
    crew.ask = lambda role, stage, messages, **kwargs: batch_judgment(messages)
    R.ensure(crew, CODE)
    R.ensure(crew, CODE)
    assert (crew.dir / "04c_001_code_attempt_1.py").is_file()
    assert (crew.dir / "04c_002_code_attempt_1.py").is_file()


def test_schema_repair_is_accounted_and_cannot_erase_adverse_findings(crew, monkeypatch):
    judgment.crew = crew
    assigned = R.requirements(crew)[:3]
    invalid = json.loads(judgment(failed="method", assigned=assigned))
    invalid["checks"][2].pop("status")
    replies = iter([json.dumps(invalid), judgment(assigned=assigned)])
    seen = []
    monkeypatch.setitem(B.ROLE_MODELS, "critic", ["review-model"])
    monkeypatch.setitem(B.FREE_MODELS, "review-model", B.ModelInfo("review-model", "test", 120000, 32768))
    def reply(messages, key, model, **kw):
        seen.append((model, messages))
        kw["stats"].update(finish="stop", usage={})
        return next(replies)
    monkeypatch.setattr(services, "chat_complete", reply)
    validator = R._preserving_validator(crew, assigned, CODE, "format_test")
    raw = crew.ask("critic", "code-conformance", [{"role": "user", "content": "Review every assigned requirement"}],
                   max_try=1, response_validator=validator)
    assert [model for model, _ in seen] == ["review-model", "review-model"]
    assert crew.calls == 2 and crew.requests == 2
    assert "Validator diagnostic:" in seen[1][1][-1]["content"]
    assert "status (pass|fail|uncertain)" in seen[1][1][-1]["content"]
    assessed = validator(raw)
    assert not assessed["approved"] and assessed["verdict"] == "REVISE"
    assert any(check["requirement_id"] == "method" and check["status"] == "fail" for check in assessed["checks"])
    assert list(crew.dir.glob("context/invalid-response-*.md"))


def saved_incomplete_code(crew):
    crew._resume_checkpoint = {"saved": True}
    crew._write("04_experiment.py", CODE)
    receipt = {"schema": 3, "status": "blocked", "coverage_complete": False, "attempt": 1,
               "serial": 1, "review_scope": "implementation_conformance", "batch_receipts": [],
               **R._bindings(crew, CODE)}
    crew._write(R.RECEIPT_FILE, json.dumps(receipt))
    return receipt


@pytest.mark.parametrize("damage", ["code", "method", "completed_review", "adverse_candidate"])
def test_resume_rejects_changed_code_or_method_and_existing_negative_review(crew, damage):
    receipt = saved_incomplete_code(crew)
    if damage == "code":
        crew._write("04_experiment.py", FIXED)
    elif damage == "method":
        crew.research_protocol["protocol"]["method"] = "Different method"
    elif damage == "completed_review":
        crew._write(R.RECEIPT_FILE, json.dumps({**receipt, "coverage_complete": True}))
    else:
        crew._write("04c_001_review_attempt_1_batch_1_candidate_1.md", json.dumps({
            "verdict": "REVISE", "must_fix": ["Real implementation defect"], "checks": []}))
    assert R.resumable_code(crew) is None


def test_graph_reuses_verified_code_but_still_requires_fresh_full_review(crew, monkeypatch):
    judgment.crew = crew
    saved_incomplete_code(crew)
    monkeypatch.setattr(crew, "stage4_code", lambda **kw: pytest.fail("Saved valid code should not be regenerated"))
    reviewed = []
    def ask(role, stage, messages, **kw):
        reviewed.append(role)
        return batch_judgment(messages)
    crew.ask = ask
    monkeypatch.setattr(crew, "stage5_run", lambda: setattr(crew, "results", {"ran": True}))
    context = {"plan_verdict": "OK", "research_protocol": crew.research_protocol,
               "roadmap": {"experiment_spec": crew.research_protocol["protocol"]}}
    assert G.node_experiment(crew, context)["ran"]
    assert reviewed == ["critic"] * 6
    assert R.require(crew, CODE)["approved"]


def test_graph_cannot_execute_before_conformance_approval(crew, monkeypatch):
    judgment.crew = crew
    context = {"plan_verdict": "OK", "research_protocol": crew.research_protocol,
               "roadmap": {"experiment_spec": crew.research_protocol["protocol"]}}
    calls = []
    monkeypatch.setattr(crew, "stage4_code", lambda **kw: setattr(crew, "code", CODE))
    monkeypatch.setattr(crew, "stage5_run", lambda: calls.append("execute"))
    crew.ask = lambda role, stage, messages, **kw: batch_judgment(messages, failed="frozen_input_paths") if role == "critic" else FIXED
    with pytest.raises(CrewError, match="bounded repairs"):
        G.node_experiment(crew, context)
    assert calls == [] and crew.code_conformance_required is True


def test_model_metadata_cannot_override_code_owned_receipt_bindings(crew):
    judgment.crew = crew
    def ask(role, stage, messages, **kwargs):
        data = json.loads(batch_judgment(messages))
        data.update(code_sha256="forged", plan_sha256="forged", protocol_sha256="forged",
                    input_binding_sha256="forged", serial=999)
        return json.dumps(data)
    crew.ask = ask
    R.ensure(crew, CODE)
    receipt = R.require(crew, CODE)
    assert receipt["code_sha256"] == P.digest(CODE)
    assert receipt["plan_sha256"] == P.digest(crew.research_protocol["protocol"])
    assert receipt["serial"] == 1


def test_code_anchors_are_derived_from_line_ids_not_model_paraphrases(crew):
    judgment.crew = crew
    data = json.loads(judgment())
    data["checks"][0].update(code_ref="L1-L2", code_anchor="A paraphrase of grouped imports")
    assessed = R.validate_review(json.dumps(data), R.requirements(crew), CODE)
    assert assessed["approved"] is True
    assert assessed["checks"][0]["code_anchor"] == "import json\nvalues = [1, 2]"
    assert "paraphrase" not in assessed["checks"][0]["code_anchor"]


@pytest.mark.parametrize("reference", [True, False, 3, None, [], {}, "L0", "L01", "L999",
                                       "L3-L2", "L2-L999", "L-1", "L3-4", "L2 - L3", ""])
def test_invalid_passed_line_references_cannot_approve(crew, reference):
    judgment.crew = crew
    data = json.loads(judgment())
    data["checks"][0]["code_ref"] = reference
    with pytest.raises(ValueError, match="reference"):
        R.validate_review(json.dumps(data), R.requirements(crew), CODE)


@pytest.mark.parametrize("negative", ["REJECT", "FAIL", "reject", " fail "])
def test_unambiguous_negative_verdict_aliases_remain_blocking(crew, negative):
    judgment.crew = crew
    data = json.loads(judgment(failed="controls.uncertainty"))
    data["verdict"] = negative
    assessed = R.validate_review(json.dumps(data), R.requirements(crew), CODE)
    assert assessed["verdict"] == "REVISE" and assessed["approved"] is False
    assert "Implement controls.uncertainty" in assessed["must_fix"]
    assert assessed["checks"][9]["code_ref"] is None


def test_receipt_revalidation_detects_tampered_derived_line_anchors(crew):
    judgment.crew = crew
    crew.ask = lambda role, stage, messages, **kwargs: batch_judgment(messages)
    R.ensure(crew, CODE)
    crew.code_conformance["checks"][0]["code_anchor"] = "No split logic present"
    with pytest.raises(CrewError, match="derived line anchors"):
        R.require(crew, CODE)


def test_execution_paths_are_exact_snapshots_not_original_provenance_labels(crew):
    judgment.crew = crew
    source = b"value\n1\n"
    snapshot = crew.dir / "inputs/data/votes.csv"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_bytes(source)
    crew.local_inputs = [{"path": "data/votes.csv", "snapshot": "inputs/data/votes.csv",
                          "bytes": len(source), "sha256": hashlib.sha256(source).hexdigest()}]
    crew.research_protocol = P.save(crew, {**P.build(crew, {}, crew.research_protocol["protocol"]),
                                         "status": "approved"})
    seen = []
    crew.ask = lambda role, stage, messages, **kw: seen.append(messages) or batch_judgment(messages)
    R.ensure(crew, CODE)
    payload = json.loads(seen[0][-1]["content"])
    assert payload["execution_input_paths"] == ["inputs/data/votes.csv"]
    assert payload["frozen_input_manifest"][0]["path"] == "data/votes.csv"
    assert "provenance labels" in seen[0][0]["content"]


def test_disjoint_line_references_derive_actual_text_with_omission_markers(crew):
    judgment.crew = crew
    data = json.loads(judgment())
    data["checks"][0]["code_ref"] = "L1-L2,L4"
    assessed = R.validate_review(json.dumps(data), R.requirements(crew), CODE)
    assert assessed["checks"][0]["code_anchor"] == "import json\nvalues = [1, 2]\n[… omitted code …]\nprint('DONE: ok')"


@pytest.mark.parametrize("reference", ["L1,L999", "L2-L999,L1", "L1,,L2", "L1," + ",".join(["L2"] * 256)])
def test_invalid_multiple_references_cannot_approve(crew, reference):
    judgment.crew = crew
    data = json.loads(judgment())
    data["checks"][0]["code_ref"] = reference
    with pytest.raises(ValueError, match="reference"):
        R.validate_review(json.dumps(data), R.requirements(crew), CODE)


@pytest.mark.parametrize("reference,canonical", [("L1,L2,L3,L4,L4", "L1-L4"), ("L1,L1", "L1"),
                                                  ("L3,L2", "L2-L3"), ("L1-L3,L2-L4", "L1-L4"),
                                                  (" L4, L2-L3, L1 ", "L1-L4")])
def test_all_valid_line_selections_are_sorted_and_merged_without_changing_verdict(crew, reference, canonical):
    judgment.crew = crew
    data = json.loads(judgment(failed="controls.uncertainty"))
    data["checks"][0]["code_ref"] = reference
    assessed = R.validate_review(json.dumps(data), R.requirements(crew), CODE)
    assert assessed["checks"][0]["code_ref"] == canonical
    assert assessed["approved"] is False and assessed["verdict"] == "REVISE"
    assert any("controls.uncertainty" in issue for issue in assessed["must_fix"])


def test_valid_unordered_duplicate_references_can_support_explicit_ok_with_canonical_receipt(crew):
    judgment.crew = crew
    def ask(role, stage, messages, **kwargs):
        data = json.loads(batch_judgment(messages))
        data["checks"][0]["code_ref"] = "L4,L1-L3,L2,L1"
        return json.dumps(data)
    crew.ask = ask
    R.ensure(crew, CODE)
    receipt = R.require(crew, CODE)
    assert receipt["checks"][0]["code_ref"] == "L1-L4"
    assert receipt["checks"][0]["code_anchor"] == CODE.rstrip("\n")
    assert receipt["approved"] is True


def test_schema_fallback_cannot_erase_valid_adverse_checks_or_findings(crew):
    judgment.crew = crew
    assigned = R.requirements(crew)[:3]
    malformed = json.loads(judgment(assigned=assigned))
    malformed["verdict"] = "REVISE"
    malformed["must_fix"] = ["Read measured values from the frozen input"]
    malformed["checks"][0].update(status="fail", reason="Measured values are fabricated", code_ref=None)
    malformed["checks"][1]["code_ref"] = "L999"
    validator = R._preserving_validator(crew, assigned, CODE, "test_batch")
    with pytest.raises(ValueError, match="reference"):
        validator(json.dumps(malformed))
    assessed = validator(judgment(assigned=assigned))
    assert assessed["approved"] is False and assessed["verdict"] == "REVISE"
    assert assessed["checks"][0]["status"] == "fail"
    assert "Read measured values from the frozen input" in assessed["must_fix"]
    assert (crew.dir / "test_batch_candidate_1.md").is_file()
    assert (crew.dir / "test_batch_candidate_2.md").is_file()


def test_partial_negative_raw_array_reaches_repair_after_complete_format_fallback(crew):
    judgment.crew = crew
    assigned = R.requirements(crew)[:3]
    partial = [{"requirement_id": assigned[0]["id"], "status": "uncertain",
                "reason": "Cannot trace the metric calculation", "code_ref": None}]
    validator = R._preserving_validator(crew, assigned, CODE, "test_partial")
    with pytest.raises(ValueError, match="every assigned"):
        validator(json.dumps(partial))
    assessed = validator(judgment(assigned=assigned))
    assert assessed["coverage_complete"] is True and assessed["approved"] is False
    assert assessed["checks"][0]["status"] == "uncertain"
    assert any("Cannot trace" in issue for issue in assessed["must_fix"])


def test_complete_negative_raw_list_preserves_findings_but_cannot_approve(crew):
    judgment.crew = crew
    raw = json.dumps(json.loads(judgment(failed="controls.uncertainty"))["checks"])
    assessed = R.validate_review(raw, R.requirements(crew), CODE)
    assert assessed["coverage_complete"] is True and assessed["approved"] is False
    assert assessed["verdict"] == "REVISE"
    assert any("controls.uncertainty" in issue for issue in assessed["must_fix"])


def test_raw_all_pass_list_and_partial_negative_list_cannot_approve(crew):
    judgment.crew = crew
    with pytest.raises(ValueError, match="explicit OK"):
        R.validate_review(json.dumps(json.loads(judgment())["checks"]), R.requirements(crew), CODE)
    checks = json.loads(judgment(failed="controls.uncertainty"))["checks"][:-1]
    with pytest.raises(ValueError, match="every assigned requirement"):
        R.validate_review(json.dumps(checks), R.requirements(crew), CODE)


def test_review_batches_cover_each_requirement_once_with_same_bindings(crew):
    judgment.crew = crew
    seen = []
    crew.ask = lambda role, stage, messages, **kw: seen.append(json.loads(messages[-1]["content"])) or batch_judgment(messages)
    R.ensure(crew, CODE)
    assert [len(payload["requirements"]) for payload in seen] == [3, 3, 3, 3, 3, 1]
    ids = [item["id"] for payload in seen for item in payload["requirements"]]
    assert ids == [item["id"] for item in R.requirements(crew)]
    assert len(set(ids)) == len(ids)
    assert len({payload["code_sha256"] for payload in seen}) == 1
    receipt = R.require(crew, CODE)
    assert receipt["assigned"] == receipt["assessed"] == 16
    assert all(batch["approved"] and batch["verdict"] == "OK" for batch in receipt["batch_receipts"])


def test_missing_later_batch_retains_prior_coverage_and_blocks_execution(crew):
    judgment.crew = crew
    def ask(role, stage, messages, **kwargs):
        payload = json.loads(messages[-1]["content"])
        data = json.loads(batch_judgment(messages))
        if payload["batch_index"] == 4:
            data["checks"].pop()
        return json.dumps(data)
    crew.ask = ask
    with pytest.raises(CrewError, match="incomplete"):
        R.ensure(crew, CODE)
    assert crew.code_conformance["approved"] is False
    assert crew.code_conformance["assigned"] == 16 and crew.code_conformance["assessed"] == 9
    assert len(crew.code_conformance["batch_receipts"]) == 3


def test_receipt_cannot_approve_if_a_batch_loses_its_explicit_ok(crew):
    judgment.crew = crew
    crew.ask = lambda role, stage, messages, **kwargs: batch_judgment(messages)
    R.ensure(crew, CODE)
    crew.code_conformance["batch_receipts"][0]["verdict"] = "REVISE"
    with pytest.raises(CrewError, match="explicit complete approval"):
        R.require(crew, CODE)


def test_group_subset_units_and_fixed_bootstrap_are_reviewed_without_method_changes(crew):
    judgment.crew = crew
    original = dict(crew.research_protocol["protocol"])
    original["controls"] = dict(original["controls"], uncertainty="5000 uniform question-cluster bootstrap resamples with shared draws")
    crew.research_protocol = P.save(crew, {**P.build(crew, {}, original), "status": "approved"})
    repaired = [False]
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append((role, messages))
        if role == "coder":
            repaired[0] = True
            return FIXED
        return batch_judgment(messages, failed="controls.uncertainty" if not repaired[0] else None)
    crew.ask = ask
    R.ensure(crew, CODE)
    required = {item["id"]: item["requirement"] for item in R.requirements(crew)}
    assert "call-site arguments" in required["group_isolation"]
    assert "consistent declared units" in required["runtime_integrity"]
    assert "do not change it to size weighting" in required["controls.uncertainty"]
    repair = next(messages for role, messages in seen if role == "coder")
    assert "Prioritize the approved method" in repair[0]["content"]
    assert "Do not remove legitimate inline post-measurement target comparisons" in repair[0]["content"]
    assert crew.research_protocol["protocol"] == original
