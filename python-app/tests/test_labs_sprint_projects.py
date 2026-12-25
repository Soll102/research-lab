"""Offline acceptance inputs shared by Labs project, review and writing tests."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import crew_evidence, crew_research, research_project, research_results, run_spec
from core.crew_entailment import support_assessment
from labs_sprint_fixtures import CORRECT_UNIT_CLAIM, make_sprint_projects


def _prepare(sample):
    project = research_project.load_project(sample.base)
    assert project["project_id"] == sample.project_id
    assert project["question"] == sample.question
    spec = run_spec.build_run_spec(
        workspace_base=sample.base, workflow=project["mode"], question=project["question"],
        words=3000, requests=80, project=project, project_file="research_project.json",
        material_paths=[entry["path"] for entry in project["materials"]],
    )
    folder = sample.base / "runs" / "run-same-name"
    inventory, registry = crew_research.prepare_bundle(project, sample.base, folder)
    assert spec.task_kind == "paper"
    assert spec.input_rels == ["idea.md", "data/trials.jsonl"]
    assert {item.rel: item.sha256 for item in spec.inputs} == {
        entry["path"]: entry["sha256"] for entry in inventory["materials"]
    }
    row, = registry["observations"]
    assert (row["id"], row["value"], row["unit"]) == (sample.observation_id, sample.value, sample.unit)
    assert row["binding"]["sha256"] == spec.inputs[1].sha256
    assert row["binding"]["location"]["line"] == 1
    return spec, inventory, registry


def test_sibling_project_inputs_and_approvals_remain_separate(tmp_path):
    a, b = make_sprint_projects(tmp_path)
    first, inventory, registry = _prepare(a)
    second, other_inventory, other_registry = _prepare(b)
    assert first.workspace_id != second.workspace_id
    assert first.project_id != second.project_id
    assert first.input_rels == second.input_rels
    assert all(left.sha256 != right.sha256 for left, right in zip(first.inputs, second.inputs))
    assert _prepare(a) == (first, inventory, registry)

    approval = research_results.approve_registry(
        registry, [a.observation_id], reviewer="Fixture reviewer",
        approved_at="2026-12-25T00:00:00Z", inventory_sha256=inventory["sha256"],
    )
    research_results.verify_approval(registry, approval, inventory["sha256"])
    with pytest.raises(ValueError, match="Stale or changed"):
        research_results.verify_approval(other_registry, approval, other_inventory["sha256"])


def test_repeated_sentence_has_two_independent_targets(tmp_path):
    a, _ = make_sprint_projects(tmp_path)
    draft = (a.base / "draft.md").read_text(encoding="utf8")
    hits = [row for row in crew_evidence.document_candidates(draft) if row["claim"] == a.claim]
    assert len(hits) == 2
    assert {row["start"] for row in hits} == {draft.index(a.claim), draft.rindex(a.claim)}
    assert len({row["claim_ref"] for row in hits}) == 2
    for row in hits:
        assert draft[row["start"]:row["end"]] == a.claim


def test_review_detects_wrong_unit_and_accepts_literal_correction(tmp_path):
    _, b = make_sprint_projects(tmp_path)
    _, _, registry = _prepare(b)
    draft = (b.base / "draft.md").read_text(encoding="utf8")
    row, = registry["observations"]
    evidence = [(1, f"The latency was {row['value']} {row['unit']}.")]
    original, = crew_evidence.document_candidates(draft)
    assert original["claim"] == b.claim
    wrong = support_assessment(original["claim"], evidence)
    assert wrong["issue"]
    assert any(item["status"] == "unresolved" for item in wrong["quantity_grounding"]["quantities"])
    corrected = draft[:original["start"]] + CORRECT_UNIT_CLAIM + draft[original["end"]:]
    revised, = crew_evidence.document_candidates(corrected)
    assert revised["claim"] == CORRECT_UNIT_CLAIM
    assert not support_assessment(revised["claim"], evidence)["issue"]
    assert (b.base / "draft.md").read_text(encoding="utf8") == draft
