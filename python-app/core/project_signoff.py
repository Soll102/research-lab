"""Named local decisions on a single checked project revision. No sharing rights."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import tempfile
from uuid import uuid4

from . import manuscript_reviewer as review, project_results, research_workspace, workspace
from .research_project import canonical, load_project, sha, unlinked
from .writing_assistant import DraftVersionStore


def _check_decisions(report, decisions):
    latest = {item["finding_id"]: item for item in decisions}
    for finding in report["findings"]:
        decision = latest.get(finding["finding_id"])
        if decision:
            if (decision.get("manuscript_sha256") != report["manuscript_sha256"]
                    or decision.get("decision") != "dismiss" or not decision.get("reason", "").strip()
                    or not decision.get("reviewer", "").strip()):
                raise ValueError("Resolve the open review decision or revise the text and check it again.")
        elif finding["severity"] in ("high", "medium"):
            raise ValueError("Review the high and medium findings. Revise the text or dismiss with a reason.")


def preview(base, report, decisions):
    """Reconstruct the current inputs. Never sign an older selected history entry."""
    base = Path(base).resolve()
    path = report["manuscript_path"]
    catalog = research_workspace.discover_projects(base)
    matches = [p for p in catalog.projects
               if research_workspace.project_draft_path(p.relative_path, p.project_id) == path]
    if len(matches) != 1 or matches[0].project_id in catalog.duplicate_project_ids:
        raise ValueError("Open the latest draft of a uniquely identified project.")
    owner = matches[0]
    original, origin_hash, sources = review.load_review_documents(base, path, [s["path"] for s in report["sources"]])
    current = DraftVersionStore.for_manuscript(base, path, original).current_version
    text = current["content"] if current else original
    version = current["version_id"] if current else "v1"
    fresh = review.check_locally(text, sources, manuscript_path=path, version_id=version)
    if fresh["review_id"] != report["review_id"]:
        raise ValueError("Version or evidence changed. Check the latest manuscript again.")
    if not text.strip() or any(line.strip() == "…" for line in text.splitlines()):
        raise ValueError("Finish the outline in Writing first. You can still export a draft.")
    saved = review.load_human_decisions(base, review_id=fresh["review_id"])
    if saved != decisions:
        raise ValueError("Review decisions changed. Check the manuscript again.")
    _check_decisions(fresh, saved)
    table, approval = project_results.verify_table_binding(base, path, text)
    binding = {
        "schema": 1, "scope": "local_markdown_only", "workspace_id": catalog.workspace_id,
        "workspace_root_sha256": sha(str(base).encode()), "project_id": owner.project_id,
        "project_sha256": sha(load_project(base, owner.relative_path)), "manuscript_path": path,
        "original_sha256": origin_hash, "version_id": version, "manuscript_sha256": sha(text.encode()),
        "review_id": fresh["review_id"], "decisions_sha256": sha(saved), "table_sha256": table,
        "observation_approval_sha256": approval, "evidence_sha256": [s.sha256 for s in sources],
    }
    return text, binding


def save(base, report, decisions, expected, reviewer):
    """Publish the exact Markdown and decision together in a fresh local folder."""
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 120:
        raise ValueError("Enter a reviewer name of up to 120 characters.")
    base = Path(base).resolve()
    with workspace.metadata_update(base):
        text, binding = preview(base, report, decisions)
        if binding != expected:
            raise ValueError("Project or review changed during approval. Review the latest version again.")
        decision = {**binding, "reviewer": reviewer.strip(), "approved_at": datetime.now(timezone.utc).isoformat()}
        folder = f"exports/{binding['project_id']}-{binding['version_id']}-{uuid4().hex[:12]}"
        destination = unlinked(base, folder)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".ws-review-", dir=destination.parent) as tmp:
            staging = Path(tmp) / "review"
            workspace.atomic_write(staging / "report.md", text.encode(), base=base)
            workspace.atomic_write(staging / "approval.json", canonical(decision), base=base)
            if destination.exists():
                raise FileExistsError("Please retry with a new export folder.")
            staging.rename(destination)
        return folder
