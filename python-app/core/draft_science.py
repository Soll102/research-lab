"""Local scientific invariants for a selected draft. Reading a draft never approves its data."""
from __future__ import annotations

from pathlib import Path
import re

from . import research_project as project, research_results as results, review_checks

MARKER = re.compile(r"\[(?:observation|trial|calculation):[^\]\r\n]+\]", re.I)
BOUND_TABLE = re.compile(r"<!--\s*labs-(?:table|figure|calculation):.*?-->", re.S)


def _selected(base, relative):
    from . import material_review, research_workspace
    parts = Path(relative).parts
    if len(parts) == 3 and parts[0] == "runs" and parts[-1] in ("08_report.md", "08_report_polished.md"):
        root = project.unlinked(base, f"runs/{parts[1]}")
        path = project.unlinked(root, "research/approval.json")
        if not path.exists():
            return []
        approval = project.json_bytes(project.read_record(path))
        if not approval:
            return []
        registry = project.json_bytes(project.read_record(project.unlinked(root, "research/registry.json")))
        inventory = project.json_bytes(project.read_record(project.unlinked(root, "research/inventory.json")))
        if inventory.get("sha256") != project.sha({k: v for k, v in inventory.items() if k != "sha256"}):
            raise ValueError("Recheck the run inventory before changing results.")
    elif relative.startswith("notes/drafts/"):
        disc = research_workspace.discover_projects(base)
        parent = next((p for p in disc.projects if research_workspace.project_draft_path(
            p.relative_path, p.project_id) == relative), None)
        if not parent:
            return []
        if parent.project_id in disc.duplicate_project_ids:
            raise ValueError("Resolve the duplicate project before changing results.")
        saved = project.load_project(base, parent.relative_path)
        bundle = material_review.load_review(base, parent.relative_path, saved)
        if not bundle:
            return []
        _, inventory, registry = bundle
        approval = project.load_approval(base, parent.relative_path, saved, inventory)
        if not approval:
            return []
    else:
        return []
    results.verify_approval(registry, approval, inventory["sha256"])
    return results.selected_rows(registry, approval["selected_ids"])


def _units_in(text, units):
    pattern = re.compile(
        r"(?<![\w.+\-−])(" + review_checks.NUMBER + r")[ \t\u00a0]*(" +
        "|".join(re.escape(u) for u in sorted(units, key=len, reverse=True)) + r")(?!\w)", re.I
    )
    for match in pattern.finditer(text):
        unit = match[2].lower()
        yield (review_checks.number_key(match[1]), review_checks.UNITS.get(unit, unit)), match[0]


def measurements_changed(base: Path, relative: str, before: str, after: str):
    """Check the full version, including edits to one digit, units and observation anchors."""
    if MARKER.findall(before) != MARKER.findall(after) or BOUND_TABLE.findall(before) != BOUND_TABLE.findall(after):
        return True
    if not relative:
        return False
    rows = _selected(base, relative)
    if not rows:
        return False
    approved, units, scalar = set(), set(review_checks.UNITS), set()
    for row in rows:
        if row.get("value") is None:
            continue
        value = review_checks.number_key(str(row["value"]))
        unit = str(row.get("unit") or "").strip().lower()
        if unit:
            units.add(unit)
            approved.add((value, review_checks.UNITS.get(unit, unit)))
        else:
            scalar.add(value)

    def bound(text):
        quantities = [literal for key, literal in _units_in(text, units) if key in approved]
        values = [m[0] for m in re.finditer(r"(?<![\w.])" + review_checks.NUMBER + r"(?!\w|\.\d)", text)
                  if review_checks.number_key(m[0]) in scalar] if scalar else []
        pairs = []
        # The same numeric values in a different order can invert a comparison.
        for line in text.splitlines():
            if MARKER.search(line):
                pairs.append((MARKER.findall(line), [m[0] for m in review_checks.MEASUREMENT.finditer(line)]))
        return quantities, values, pairs

    return bound(before) != bound(after)
