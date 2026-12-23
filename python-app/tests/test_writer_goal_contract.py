"""Opt-in routing only; stub provider calls, never a semantic quality score."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import sys

import pytest

os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_deep as DEEP, crew_manuscript as M, crew_task_validation as T, services, storage
from core.crew import Crew

QUESTION = "Which outcome is measured? What controlled test would resolve the comparison?"
OWNER = "3. Analysis and Comparison"
OTHER = "4. Gaps and Future Work"
ROWS = [dict(id="Q1", question="Which outcome is measured?", owner_section=OWNER,
             deliverable="Distinguish the outcome from intermediate metrics."),
        dict(id="Q2", question="What controlled test would resolve the comparison?", owner_section=OTHER,
             deliverable="State a discriminating test as a proposal, not a reported result.")]


def enabled():
    return {"enabled": True, "required_questions": copy.deepcopy(ROWS)}


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Network forbidden"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Network forbidden"))
    c = Crew(QUESTION, "offline", task_kind="survey", article_quality=True,
             run_experiments=False, article_words=3000, workspace_base=tmp_path,
             out_dir=tmp_path / "run")
    c._prepare_workspace_inputs()
    c.papers = [{"id": "a", "title": "Retriever", "abstract": "A retrieval outcome is measured."},
                {"id": "b", "title": "Reader", "abstract": "An answer outcome is measured."}]
    return c


def response(title):
    body = (f"This {title} section discusses the requested comparison. "
            "A proposed follow-up would hold the questions and evaluation conditions fixed, "
            "while changing one component. The proposal is not a reported empirical finding. "
            "The available material should be considered before choosing a method or claiming superiority.")
    if title == "Abstract":
        body += " " + " ".join(["evidence"] * (160 - len(body.split())))
    return f"## {title}\n\n{body}"


def capture(c, monkeypatch):
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(copy.deepcopy(messages))
        title = re.search(r"Start with '## ([^']+)'", messages[0]["content"])[1]
        text = response(title)
        kwargs["response_validator"](text)
        return text
    c.ask = ask
    monkeypatch.setattr(DEEP, "_outline", lambda c: DEEP._normalize(None, c))
    return seen


def titles(c):
    return [t for t, _ in DEEP._sections(c)]


def test_default_and_explicit_off_make_identical_real_section_requests(crew, monkeypatch):
    seen = capture(crew, monkeypatch)
    outline = DEEP._normalize(None, crew)
    sec = next(s for s in outline["sections"] if s["title"] == OWNER)
    DEEP._section(crew, outline, sec)
    crew.writer_goal_contract = {"enabled": False, "required_questions": "ignored while off"}
    DEEP._section(crew, outline, sec)
    assert seen[0] == seen[1]
    assert "EXPLICIT QUESTION OWNERSHIP" not in json.dumps(seen[0])
    assert M.goal_brief(None, OWNER) == ""


def test_enabled_request_receives_only_owned_deliverables(crew, monkeypatch):
    seen = capture(crew, monkeypatch)
    crew.writer_goal_contract = enabled()
    outline = DEEP._normalize(None, crew)
    for title in (OWNER, OTHER, "6. Conclusion"):
        sec = next(s for s in outline["sections"] if s["title"] == title)
        DEEP._section(crew, outline, sec)
    for request, ids in zip(seen, (["Q1"], ["Q2"], [])):
        raw = request[1]["content"].split("[EXPLICIT QUESTION OWNERSHIP - experimental routing]\n")[1]
        plan, _ = json.JSONDecoder().raw_decode(raw)
        assert [q["id"] for q in plan["owned_deliverables"]] == ids
        assert "not evidence" in plan["instructions"]
        assert "do not invent" in plan["instructions"]
        assert "non-reporting as a negative result" in plan["instructions"]
        assert "solvable calculations/extractions" in plan["instructions"]
    assert "other_question_owners" in plan


@pytest.mark.parametrize("mutate", [
    lambda r: r.append(dict(r[0], id="Q3")),
    lambda r: r.append(dict(r[1], id="Q1")),
    lambda r: r[0].update(owner_section="Missing section"),
    lambda r: r[0].update(owner_section="References"),
    lambda r: r[0].update(owner_section="Abstract"),
    lambda r: r[0].update(question=""),
    lambda r: r[0].update(deliverable="x" * 601),
    lambda r: r[0].update(extra="Unrecognized field"),
    lambda r: r[0].update(id="bad-id"),
    lambda r: r[0].update(deliverable=False),
    lambda r: r.clear(),
    lambda r: r.extend([dict(r[0], id=f"Q{i}") for i in range(3, 12)]),
])
def test_invalid_routing_never_silently_repairs_or_invents_owner(crew, mutate):
    raw = enabled()
    mutate(raw["required_questions"])
    crew.writer_goal_contract = raw
    with pytest.raises(ValueError):
        M.goal_contract(crew, titles(crew))


@pytest.mark.parametrize("bad", [True, "yes", {}, {"enabled": "true"}, {"enabled": 1}])
def test_enable_requires_explicit_boolean(crew, bad):
    crew.writer_goal_contract = bad
    with pytest.raises(ValueError):
        M.goal_contract(crew, titles(crew))


def test_hash_binds_original_question_and_ownership(crew):
    crew.writer_goal_contract = enabled()
    plan = M.goal_contract(crew, titles(crew))
    assert plan == M.goal_contract(crew, titles(crew))
    assert crew.writer_goal_contract == enabled()  # input never mutated
    crew.question += " Focus on latency."
    changed = M.goal_contract(crew, titles(crew))
    assert changed["contract_sha256"] != plan["contract_sha256"]
    crew.writer_goal_contract["required_questions"][0]["owner_section"] = "2. Literature Overview"
    assert M.goal_contract(crew, titles(crew))["contract_sha256"] != changed["contract_sha256"]


@pytest.mark.parametrize("body,occurrences,prose", [
    (f"## {OWNER}\n\nWhich outcome is measured? [1]", 1, True),
    (f"## {OWNER}\n\n", 1, False),
    (f"## {OWNER}\n\nOne.\n\n## {OWNER}\n\nTwo.", 2, False),
    (f"```markdown\n## {OWNER}\nnot a real section\n```", 0, False),
    ("Unrelated body with no owner heading.", 0, False),
])
def test_qa_never_mistakes_presence_echo_or_citation_for_goal_success(crew, body, occurrences, prose):
    crew.writer_goal_contract = enabled()
    plan = M.goal_contract(crew, titles(crew))
    receipt = T.goal_coverage(body, plan)
    row = receipt["required_questions"][0]
    assert row["owner_occurrences"] == occurrences and row["owner_has_prose"] == prose
    assert row["answer_status"] == row["source_support_status"] == receipt["assessment_status"] == "unassessed"
    assert receipt["requires_human_review"]
    assert "passed" not in receipt and "publication_ready" not in receipt
    assert receipt["report_sha256"] == hashlib.sha256(body.encode()).hexdigest()
    assert T.goal_coverage(body + " changed", plan)["report_sha256"] != receipt["report_sha256"]


def test_real_writer_on_off_outputs_artifacts_and_changes_checkpoint_identity(crew, monkeypatch):
    seen = capture(crew, monkeypatch)
    monkeypatch.setattr(DEEP, "_research_context", lambda c: "Frozen offline context")
    baseline = DEEP.write(crew)
    before = json.loads((crew.dir / "context/writing_checkpoint.json").read_text())
    assert "goal_contract_path" not in before and "goal_coverage_path" not in before
    requests_before = len(seen)
    crew.writer_goal_contract = enabled()
    candidate = DEEP.write(crew)
    after = json.loads((crew.dir / "context/writing_checkpoint.json").read_text())
    plan = json.loads((crew.dir / after["goal_contract_path"]).read_text())
    qa = json.loads((crew.dir / after["goal_coverage_path"]).read_text())
    assert before["fingerprint"] != after["fingerprint"]
    assert len(seen) - requests_before == requests_before  # no extra model call
    assert baseline == candidate  # stub response fixed; not an efficacy claim
    assert qa["contract_sha256"] == plan["contract_sha256"]
    assert qa["report_sha256"] == hashlib.sha256(candidate.encode()).hexdigest()
    assert all(row["owner_has_prose"] for row in qa["required_questions"])
    assert all("EXPLICIT QUESTION OWNERSHIP" in q[1]["content"] for q in seen[requests_before:])
    crew.writer_goal_contract = {"enabled": False}
    assert DEEP.write(crew) == baseline
    disabled = json.loads((crew.dir / "context/writing_checkpoint.json").read_text())
    assert disabled["fingerprint"] == before["fingerprint"]
    assert "goal_contract_path" not in disabled and "goal_coverage_path" not in disabled


@pytest.mark.parametrize("mode", ["gap", "explainer"])
def test_incompatible_profile_fails_before_provider_call(crew, mode):
    crew.writer_goal_contract = enabled()
    crew.ask = lambda *a, **k: pytest.fail("Do not spend budget on unsupported experiment")
    if mode == "gap":
        crew.papers = []
    else:
        crew.editorial_profile = "explainer"
    with pytest.raises(ValueError, match="sectioned reports only"):
        DEEP.write(crew)



def test_long_resume_reuses_only_identical_goal_contract(crew, monkeypatch):
    crew.long_run = True
    crew._deep_record = {}
    crew.writer_goal_contract = enabled()
    seen = capture(crew, monkeypatch)
    monkeypatch.setattr(DEEP, "_research_context", lambda c: "Frozen offline context")
    first = DEEP.write(crew)
    count = len(seen)
    identity = json.loads((crew.dir / "context/writing_checkpoint.json").read_text())["fingerprint"]
    assert DEEP.write(crew) == first and len(seen) == count
    crew.writer_goal_contract["required_questions"][0]["deliverable"] = "Explain which outcome the source actually measures."
    DEEP.write(crew)
    changed = json.loads((crew.dir / "context/writing_checkpoint.json").read_text())["fingerprint"]
    assert changed != identity and len(seen) == 2 * count


def test_inflight_configuration_change_cannot_reassign_later_sections(crew, monkeypatch):
    crew.writer_goal_contract = enabled()
    seen = capture(crew, monkeypatch)
    ask = crew.ask
    def mutation(*args, **kwargs):
        result = ask(*args, **kwargs)
        crew.writer_goal_contract = {"enabled": False}
        return result
    crew.ask = mutation
    report = DEEP.write(crew)
    assert all("EXPLICIT QUESTION OWNERSHIP" in request[1]["content"] for request in seen)
    manifest = json.loads((crew.dir / "context/writing_checkpoint.json").read_text())
    plan = json.loads((crew.dir / manifest["goal_contract_path"]).read_text())
    qa = json.loads((crew.dir / manifest["goal_coverage_path"]).read_text())
    assert plan["required_questions"] == ROWS
    assert qa["report_sha256"] == hashlib.sha256(report.encode()).hexdigest()


def test_empty_requirements_do_not_upgrade_existing_task_assessment(crew):
    original = T.check(QUESTION, "The question needs a source-supported answer.")
    assert original["assessment_status"] == "unassessed"
    crew.writer_goal_contract = enabled()
    T.goal_coverage("The question needs a source-supported answer.", M.goal_contract(crew, titles(crew)))
    assert T.check(QUESTION, "The question needs a source-supported answer.") == original
