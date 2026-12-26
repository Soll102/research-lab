"""R3: Scientific Writing Assistant tests — scoped edits, diff highlights, stale blocking, undo and reload."""
from __future__ import annotations

import ast
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.writing_assistant import (
    DraftVersionStore,
    ScopeViolationError,
    StaleProposalError,
    compare_excerpts,
)


def test_histories_follow_relative_path_and_imported_content(tmp_path):
    for folder in ("alpha", "beta"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "draft.md").write_text("Same text")
    first = DraftVersionStore.for_manuscript(tmp_path, "alpha/draft.md", "Same text")
    first.initialize("Same text")
    first.edit_manually(start=0, end=4, replacement="New")
    assert not DraftVersionStore.for_manuscript(tmp_path, "beta/draft.md", "Same text").versions
    assert not DraftVersionStore.for_manuscript(tmp_path, "alpha/draft.md", "Changed").versions
    reopened = DraftVersionStore.for_manuscript(tmp_path, "alpha/draft.md", "Same text")
    assert reopened.current_version["content"] == "New text"


def test_protected_cell_cannot_be_changed_by_selecting_only_its_value(tmp_path):
    store = DraftVersionStore(tmp_path)
    store.initialize(SAMPLE_DRAFT)
    start = SAMPLE_DRAFT.index("12.4")
    proposal = store.create_proposal(start=start, end=start + 4, proposed_excerpt="2", reason="edit")
    with pytest.raises(ScopeViolationError):
        store.accept_proposal(proposal)
    store.reject_proposal(proposal)
    with pytest.raises(StaleProposalError):
        store.accept_proposal(proposal)


def test_stale_store_cannot_overwrite_newer_history(tmp_path):
    first = DraftVersionStore(tmp_path)
    first.initialize("Hello")
    second = DraftVersionStore(tmp_path)
    first.edit_manually(start=0, end=5, replacement="Updated")
    with pytest.raises(StaleProposalError):
        second.edit_manually(start=0, end=5, replacement="Older")
    assert DraftVersionStore(tmp_path).current_version["content"] == "Updated"


SAMPLE_DRAFT = (
    "# Introduction\n\n"
    "Latency matters for interactive systems [1].\n\n"
    "# Results\n\n"
    "| Trial | Value |\n"
    "|---|---|\n"
    "| T1 | 12.4 ms |\n\n"
    "The measured runtime was 12.4 s in trial one [1].\n\n"
    "# Conclusion\n\n"
    "Further trials are needed.\n"
)


def test_scoped_revision_preserves_outside_sections_and_reloads_after_restart(tmp_path):
    store = DraftVersionStore(tmp_path)
    v1 = store.initialize(SAMPLE_DRAFT)
    assert v1["version_id"] == "v1"
    assert v1["reviewed_draft"] is False

    target = "The measured runtime was 12.4 s in trial one [1]."
    start = SAMPLE_DRAFT.index(target)
    end = start + len(target)

    prop = store.create_proposal(
        start=start,
        end=end,
        proposed_excerpt="The measured runtime was 12.4 ms in trial one [1].",
        reason="Fix unit mismatch s -> ms",
        issue_id="L001",
        allowed_source_ids=("S1",),
    )
    diff = store.compare_proposal(prop)
    assert diff["changed"] is True
    assert diff["units_changed"] is True
    assert diff["tables_changed"] is False
    assert diff["citations_changed"] is False

    v2 = store.accept_proposal(prop)
    assert v2["version_id"] == "v2"
    assert v2["parent_version_id"] == "v1"
    assert v2["reviewed_draft"] is False
    assert len(v2["needs_recheck_spans"]) == 1
    # Introduction, table, and Conclusion are byte-for-byte identical.
    assert v2["content"].startswith(SAMPLE_DRAFT[:start])
    assert v2["content"].endswith(SAMPLE_DRAFT[end:])
    assert "| T1 | 12.4 ms |" in v2["content"]

    # Reopen from disk (simulating app restart): compare and undo work cleanly.
    reopened = DraftVersionStore(tmp_path)
    assert reopened.current_version["version_id"] == "v2"
    v3 = reopened.undo(note="Revert to inspect original")
    assert v3["version_id"] == "v3"
    assert v3["parent_version_id"] == "v2"
    assert v3["restored_from_version_id"] == "v1"
    assert v3["content"] == v1["content"]
    assert len(reopened.versions) == 3  # append-only, history preserved


def test_stale_proposal_is_blocked_after_manual_edit_and_locked_tables_protected(tmp_path):
    store = DraftVersionStore(tmp_path)
    store.initialize(SAMPLE_DRAFT)

    target = "The measured runtime was 12.4 s in trial one [1]."
    start = SAMPLE_DRAFT.index(target)
    end = start + len(target)

    # Proposal created against v1.
    stale_prop = store.create_proposal(
        start=start,
        end=end,
        proposed_excerpt="The measured runtime was 12.4 ms in trial one [1].",
        reason="AI suggestion on v1",
    )

    # User manually edits the same sentence first -> creates v2.
    store.edit_manually(
        start=start,
        end=end,
        replacement="The measured runtime was 12.4 ms in T1 [1].",
        note="User manual fix",
    )
    assert store.current_version["version_id"] == "v2"

    # Accepting the stale proposal based on v1 must fail.
    with pytest.raises(StaleProposalError):
        store.accept_proposal(stale_prop)

    # Attempting to alter an approved table row with lock_tables=True must fail.
    table_row = "| T1 | 12.4 ms |"
    t_start = store.current_version["content"].index(table_row)
    t_end = t_start + len(table_row)
    table_prop = store.create_proposal(
        start=t_start,
        end=t_end,
        proposed_excerpt="| T1 | 99.9 ms |",
        reason="Attempt to alter locked table",
    )
    with pytest.raises(ScopeViolationError):
        store.accept_proposal(table_prop, lock_tables=True)

    # Rejecting keeps current version unchanged.
    cur_before = store.current_version
    after_reject = store.reject_proposal(table_prop, reason="Do not touch approved data")
    assert after_reject["version_id"] == cur_before["version_id"]
    assert after_reject["sha256"] == cur_before["sha256"]


def test_compare_excerpts_flags_claim_strength_numbers_and_formulas():
    diff = compare_excerpts(
        "Our method reduces latency by 10% ($x = 1$) [1].",
        "Our method conclusively proves latency drops by 25% ($x = 2$) [1][2].",
    )
    assert diff["numbers_changed"] is True
    assert diff["citations_changed"] is True
    assert diff["formulas_changed"] is True
    assert diff["claim_strength_increased"] is True
    assert "proves" in diff["strong_terms_added"]


def test_writing_assistant_has_no_qt_http_or_benchmark_imports():
    path = ROOT / "core" / "writing_assistant.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"PySide6", "PyQt5", "PyQt6", "qtpy", "httpx", "requests", "urllib", "benchmarks", "providers", "services"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_compare_distinguishes_prose_citations_from_quantities():
    before = "Across six trials, latency was 14.2 ms and accuracy was 91%."
    after = "Across six trials, latency was 14.2 ms and accuracy was 91% [1, 2]."
    diff = compare_excerpts(before, after)
    assert diff["changed"] and diff["citations_changed"]
    assert not diff["numbers_changed"] and not diff["units_changed"]
    assert diff["numbers_added"] == [] and diff["numbers_removed"] == []
    changed = compare_excerpts(after, after.replace("14.2", "18.5"))
    assert changed["numbers_changed"] and changed["units_changed"]
    assert changed["numbers_added"] == ["18.5"] and changed["numbers_removed"] == ["14.2"]
    assert not changed["citations_changed"]
    repeated = compare_excerpts("A was 2 ms, B was 2 ms, C was 3 ms.",
                                "A was 2 ms, B was 3 ms, C was 3 ms.")
    assert repeated["numbers_changed"] and repeated["numbers_added"] == ["3"]
    assert repeated["numbers_removed"] == ["2"]


def test_compare_keeps_bracketed_measurements_and_math_or_code_numeric():
    for before, after in (
        ("Measured [1] ms.", "Measured [2] ms."),
        ("The vector [1, 2] is small.", "The vector [2, 2] is small."),
        ("$x=[1,2]$", "$x=[1,3]$"),
        ("| Value | [1] |", "| Value | [2] |"),
        ("arr[1] is the value.", "arr[2] is the value."),
        ("The interval [1, 2] is finite.", "The interval [1, 3] is finite."),
    ):
        assert compare_excerpts(before, after)["numbers_changed"], (before, after)
    assert compare_excerpts("$x=[1,2]$", "$x=[1,3]$")["formulas_changed"]
    assert compare_excerpts("| Value | [1] |", "| Value | [2] |")["tables_changed"]


def test_ordered_citations_changed_sign_and_incomplete_table_lines_are_visible(tmp_path):
    result = compare_excerpts("It may improve by -6% [1] [2].", "It improves by 6% [2] [1].")
    assert result["numbers_changed"] and result["units_changed"] and result["citations_changed"]
    assert result["claim_strength_increased"]
    store = DraftVersionStore(tmp_path)
    text = "Trial | Value\n---|---\nA | 4 ms\n"
    store.initialize(text)
    a = text.index("4")
    with pytest.raises(ScopeViolationError):
        store.edit_manually(start=a, end=a + 1, replacement="9")


def test_project_prose_cannot_modify_a_slice_of_an_approved_measurement(tmp_path):
    from research_fixtures import project_fixture
    from core import crew_research, material_review, research_workspace, research_project, research_results
    project_fixture(tmp_path)
    rel = "research_project.json"
    project = research_project.load_project(tmp_path, rel)
    preview = tmp_path / "runs" / ("material-review-" + "1" * 32)
    inventory, registry = crew_research.prepare_bundle(project, tmp_path, preview)
    material_review.save_review(tmp_path, rel, project, preview, inventory, registry)
    approval = research_results.approve_registry(registry, ["latency-1"], reviewer="editor",
        approved_at="2026-12-26T00:00:00Z", inventory_sha256=inventory["sha256"])
    path = research_project.approval_path(tmp_path, rel, project)
    path.write_bytes(research_project.canonical(approval))
    draft = research_workspace.project_draft_path(rel, project["project_id"])
    text = "Latency was 0.125 s [observation:latency-1]. Other figures: 34."
    (tmp_path / draft).parent.mkdir(parents=True)
    (tmp_path / draft).write_bytes(text.encode())
    store = DraftVersionStore.for_manuscript(tmp_path, draft, text)
    store.initialize(text)
    for token, replacement in [("125", "5"), ("s [observation", "ms [observation"), ("latency-1", "other")]:
        i = text.index(token)
        proposal = store.create_proposal(start=i, end=i + len(token), proposed_excerpt=replacement, reason="test")
        assert store.compare_proposal(proposal)["measurements_locked"]
        with pytest.raises(ScopeViolationError, match="measurement"):
            store.accept_proposal(proposal)
        store.reject_proposal(proposal)
    restored = DraftVersionStore.for_manuscript(tmp_path, draft, text)
    assert restored.edit_manually(start=0, end=7, replacement="The delay")["version_id"] == "v2"
    assert (tmp_path / draft).read_bytes() == text.encode()


def test_full_context_preserves_mathematical_scope_and_pending_proposals(tmp_path):
    store = DraftVersionStore(tmp_path)
    store.initialize("Area was $x+y$ [1].")
    proposal = store.create_proposal(start=11, end=12, proposed_excerpt="-", reason="Correct operator")
    assert store.compare_proposal(proposal)["formulas_changed"]
    reopened = DraftVersionStore(tmp_path)
    assert reopened.pending_proposals == (proposal,)
    reopened.reject_proposal(proposal)
    assert not DraftVersionStore(tmp_path).pending_proposals
