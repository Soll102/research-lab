"""Scoped transfer of approved observations from Analysis into a project draft."""
from __future__ import annotations

import re

from . import research_project as project, research_results as results


ORIGIN = "approved_results"
_START = "Imported results - origin: user_reported;"
_TABLE = re.compile(r"^\| ID \| Method \| Dataset / split \| Metric \| Value \| Unit \| Status \| Reason \| Reported conditions \|(?:\n\|[^\n]*\|)+", re.M)


def snapshot(base, project_file, draft):
    """Rebuild from the validated files, never from a widget or editable notes."""
    from . import material_review
    from .research_workspace import project_draft_path
    saved = project.load_project(base, project_file)
    if not saved or draft != project_draft_path(project_file, saved["project_id"]):
        raise ValueError("Open the matching project draft before transferring results.")
    review = material_review.load_review(base, project_file, saved)
    if not review:
        raise ValueError("Validate project materials and approve observations in Analysis first.")
    _, inventory, registry = review
    approval = project.load_approval(base, project_file, saved, inventory)
    results.verify_approval(registry, approval, inventory["sha256"])
    return results.render_observations(registry, approval["selected_ids"]), approval["sha256"]


def _span(text):
    if _START not in text:
        if _TABLE.search(text):
            raise ValueError("The imported results table is missing its origin. Restore the full block in Analysis.")
        return None
    start = text.index(_START)
    match = _TABLE.search(text)
    if (not match or match.start() < start or text.count(_START) != 1
            or _TABLE.search(text, match.end())):
        raise ValueError("Check the imported results block. Keep one complete table in the draft.")
    return start, match.end()


def verify_draft(base, draft, text):
    """Reject changed numbers, conditions and missing provenance on checked exports."""
    digest, _ = verify_table_binding(base, draft, text)
    return digest


def verify_table_binding(base, draft, text):
    """Return separate digests for the table and the decision authorizing its rows."""
    if not draft.startswith("notes/drafts/"):
        return None, None
    span = _span(text)
    if not span:
        return None, None
    from .research_workspace import discover_projects, project_draft_path
    catalog = discover_projects(base)
    owner = next((p for p in catalog.projects if project_draft_path(p.relative_path, p.project_id) == draft), None)
    if not owner or owner.project_id in catalog.duplicate_project_ids:
        raise ValueError("Check the project identity before reviewing imported results.")
    expected, approval_digest = snapshot(base, owner.relative_path, draft)
    if text[slice(*span)] != expected:
        raise ValueError("Results differ from approved data. Refresh the table in Analysis.")
    return project.sha(expected.encode()), approval_digest


def table_digest(text):
    span = _span(text)
    return project.sha(text[slice(*span)].encode()) if span else None


def update_notes(notes, table, previous_digest):
    """Keep the user's interpretation and refresh only an unedited generated table."""
    span = _span(notes)
    if not span:
        return notes + ("\n\n" if notes else "") + table
    start, end = span
    old = notes[start:end]
    if old == table:
        return notes
    if project.sha(old.encode()) != previous_digest:
        raise ValueError("The table in your notes was edited or imported. Remove it before adding the approved table.")
    return notes[:start] + table + notes[end:]


def _transfer(base, project_file, draft, version):
    table, digest = snapshot(base, project_file, draft)
    text = version["content"]
    span = _span(text)
    if span:
        old = text[slice(*span)]
        if old == table:
            raise ValueError("The approved table is already in this draft.")
        # Only replace our own unchanged block. Never infer a deletion range from headings.
        if project.sha(old.encode()) != version.get("results_table_sha256"):
            raise ValueError("The previous table is not a verified transfer. Check it in Writing.")
        return span[0], span[1], table, digest
    heading = re.search(r"^## (?:Discussion|Conclusion|References)[ \t]*$", text, re.M | re.I)
    offset = heading.start() if heading else len(text)
    prefix = "" if not offset or text[:offset].endswith("\n\n") else "\n\n"
    return offset, offset, prefix + "## Approved observations\n\n" + table + "\n\n", digest


def propose(store, project_file):
    start, end, replacement, digest = _transfer(store._base, project_file, store._relative, store.current_version)
    return store.create_proposal(
        start=start, end=end, proposed_excerpt=replacement, origin=ORIGIN,
        allowed_source_ids=(project_file, digest),
        reason="Compare the approved observations. Recheck the discussion and conclusions after accepting.",
    )


def verified_transfer(base, draft, version, proposal):
    """The only allowed table edit is exactly what the current approval regenerates."""
    project_file, expected = proposal.allowed_source_ids
    start, end, replacement, digest = _transfer(base, project_file, draft, version)
    if (proposal.start, proposal.end, proposal.proposed_excerpt, expected) != (start, end, replacement, digest):
        raise ValueError("Results or approval changed. Propose the approved table again from Analysis.")
    return table_digest(replacement)
