import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import manuscript_reviewer as review, project_signoff as signoff, research_project as project
from core import research_workspace, workspace
from core.writing_assistant import DraftVersionStore
from research_fixtures import project_fixture


def checked(base, text="# Report\n\nThe comparison was exploratory.\n"):
    project_fixture(base)
    path = research_workspace.project_draft_path("research_project.json", "example")
    (base / path).parent.mkdir(parents=True, exist_ok=True)
    (base / path).write_bytes(text.encode())
    sources = review.load_sources(base, ["idea.md"])
    return review.check_locally(text, sources, manuscript_path=path, version_id="v1")


def test_local_decision_is_scoped_to_exact_copy_and_saved_without_overwriting(tmp_path):
    report = checked(tmp_path)
    text, binding = signoff.preview(tmp_path, report, [])
    with pytest.raises(ValueError):
        signoff.save(tmp_path, report, [], binding, " ")
    first = tmp_path / signoff.save(tmp_path, report, [], binding, "Reader")
    second = tmp_path / signoff.save(tmp_path, report, [], binding, "Second")
    assert first != second
    record = json.loads((first / "approval.json").read_bytes())
    assert record["scope"] == "local_markdown_only" and record["reviewer"] == "Reader"
    assert record["review_id"] == report["review_id"]
    assert (first / "report.md").read_bytes() == text.encode()
    assert record["manuscript_sha256"] == project.sha(text.encode())
    assert not (tmp_path / "research_sharing.json").exists()


@pytest.mark.parametrize("change", ["project", "evidence", "version", "undo", "decision", "copy"])
def test_signoff_rechecks_inputs_after_confirmation(tmp_path, change):
    report = checked(tmp_path)
    text, binding = signoff.preview(tmp_path, report, [])
    if change == "project":
        path = tmp_path / "research_project.json"
        data = json.loads(path.read_bytes())
        data["question"] = "A new question"
        path.write_bytes(project.canonical(data))
    elif change == "evidence":
        (tmp_path / "idea.md").write_text("Changed evidence")
    elif change == "decision":
        review.record_human_decision(tmp_path, manuscript_sha256=report["manuscript_sha256"],
                                     review_id=report["review_id"], finding_id="L001",
                                     decision="request_revision", reviewer="Reader")
    elif change == "copy":
        tmp_path = tmp_path / "copy"
        tmp_path.mkdir()
        checked(tmp_path)
    else:
        store = DraftVersionStore.for_manuscript(tmp_path, report["manuscript_path"], text)
        store.initialize(text)
        store.edit_manually(start=2, end=8, replacement="Revised report")
        if change == "undo":
            assert store.undo()["content"] == text
    with pytest.raises(ValueError):
        signoff.save(tmp_path, report, [], binding, "Reader")
    assert not list((tmp_path / "exports").glob("*/report.md"))


def test_no_implicit_approval_of_placeholders_or_open_findings(tmp_path):
    with pytest.raises(ValueError, match="outline"):
        signoff.preview(tmp_path, checked(tmp_path, "# Draft\n\n…\n"), [])
    report = checked(tmp_path, "# Report\n\nThe measured latency was 3 seconds [9].")
    with pytest.raises(ValueError, match="findings"):
        signoff.preview(tmp_path, report, [])
    decisions = []
    for action in ("request_revision", "dismiss"):
        decisions.append(review.record_human_decision(
            tmp_path, manuscript_sha256=report["manuscript_sha256"], review_id=report["review_id"],
            finding_id=report["findings"][0]["finding_id"], decision=action, reviewer="Reader", reason="Checked"))
        if action == "request_revision":
            with pytest.raises(ValueError, match="open review"):
                signoff.preview(tmp_path, report, decisions)
    assert signoff.preview(tmp_path, report, decisions)[1]["decisions_sha256"] == project.sha(decisions)


def test_failed_decision_write_does_not_publish_a_partial_copy(tmp_path, monkeypatch):
    report = checked(tmp_path)
    _, binding = signoff.preview(tmp_path, report, [])
    write = workspace.atomic_write

    def fail(path, data, **kwargs):
        if path.name == "approval.json":
            raise OSError("injected failure")
        return write(path, data, **kwargs)

    monkeypatch.setattr(workspace, "atomic_write", fail)
    with pytest.raises(OSError, match="injected failure"):
        signoff.save(tmp_path, report, [], binding, "Reader")
    assert not list((tmp_path / "exports").iterdir())
