"""R3: Scientific Writing Assistant — versioned drafts, scoped proposals, compare, accept/reject/undo.

Pure Python (no Qt, HTTP adapters, or benchmark imports).
Invariants enforced:
- Every manuscript version is persisted with its SHA-256, parent version, origin, and
  explicit `reviewed_draft=False` (revisions never inherit whole-paper approval).
- Proposals are strictly bound to `(base_version_id, base_sha256, start, end)`. If the user
  edited the manuscript in the meantime, applying the stale proposal is blocked.
- Scoped edits preserve every character outside `[start, end]`, compute a structured diff
  highlighting changed numbers, units, citations, tables, formulas, and claim strength,
  and flag any section/claims requiring re-evaluation.
- Rejecting keeps the base version unchanged; Undo appends a new traceable version pointing
  to the restored content so adverse review history is never erased.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import difflib
import json
from pathlib import Path
import re
from uuid import uuid4

from . import workspace as WS
from . import draft_science, project_results, review_checks
from .research_project import json_bytes, read_record, sha, unlinked

HISTORY_FILE = ".labs-draft-versions.json"
HISTORY_SCHEMA = 1

_NUM_UNIT_RE = review_checks.MEASUREMENT
_BARE_NUM_RE = re.compile(r"(?<![A-Za-z0-9_])" + review_checks.NUMBER + r"(?![A-Za-z0-9_])")
_HEDGE_RE = re.compile(r"\b(may|might|could|possibly|suggests?|appears?|likely|potentially)\b", re.I)
_CITE_RE = re.compile(r"\[\d+(?:\s*[-–,]\s*\d+)*\]")
_FORMULA_RE = re.compile(r"\$\$[^$]+\$\$|\$[^$\n]+\$")
_STRONG_CLAIM_RE = re.compile(
    r"\b(proves?|proved|demonstrates?|definitively|always|never|guarantees?|outperforms? all|conclusively)\b",
    re.IGNORECASE,
)


class StaleProposalError(ValueError):
    """The manuscript changed after this revision proposal was created."""


class ScopeViolationError(ValueError):
    """The edit range is invalid or attempts to modify locked content."""


@dataclass(frozen=True)
class RevisionProposal:
    proposal_id: str
    base_version_id: str
    base_sha256: str
    start: int
    end: int
    original_excerpt: str
    proposed_excerpt: str
    reason: str
    issue_id: str = ""
    allowed_source_ids: tuple[str, ...] = ()
    origin: str = "assistant"  # "assistant" or "manual"
    created_at: str = ""

    def to_dict(self) -> dict:
        return {
            "proposal_id": self.proposal_id,
            "base_version_id": self.base_version_id,
            "base_sha256": self.base_sha256,
            "start": self.start,
            "end": self.end,
            "original_excerpt": self.original_excerpt,
            "proposed_excerpt": self.proposed_excerpt,
            "reason": self.reason,
            "issue_id": self.issue_id,
            "allowed_source_ids": list(self.allowed_source_ids),
            "origin": self.origin,
            "created_at": self.created_at,
        }


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _extract_table_lines(text: str) -> list[str]:
    lines = text.splitlines()
    selected = {i for i, line in enumerate(lines) if line.strip().startswith("|") and line.strip().endswith("|")}
    for i, line in enumerate(lines):
        if i and "|" in line and re.fullmatch(r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*", line):
            selected.add(i - 1)
            j = i
            while j < len(lines) and "|" in lines[j]:
                selected.add(j)
                j += 1
    return [lines[i] for i in sorted(selected)]


_CODE_SPAN_RE = re.compile(r"\x60{3}[\s\S]*?\x60{3}|~~~[\s\S]*?~~~|\x60[^\x60\n]+\x60")
_BRACKET_UNIT_RE = re.compile(
    r"\s*(?:ms|milliseconds?|s|sec|seconds?|us|µs|microseconds?|ns|%|percent|mb|gb|gib|mib|kb|kib|kg|g|m|cm|mm|hz|khz|mhz|ghz)(?!\w)",
    re.IGNORECASE,
)
_BRACKET_VALUE_CONTEXT = re.compile(
    r"\b(?:arrays?|vectors?|ranges?|intervals?|values?|indices|indexes|matrix|matrices|lists?|"
    r"tensors?|coordinates?|samples?)\s*$", re.IGNORECASE
)


def _without_prose_citations(text: str) -> str:
    """Mask clear prose citation spans; retain ambiguous bracketed quantities."""
    # Citation flags still examine original text. Formulas, code, tables,
    # explicit array/interval contexts, and measured units remain numeric.
    protected = [m.span() for pattern in (_FORMULA_RE, _CODE_SPAN_RE)
                 for m in pattern.finditer(text)]
    result = list(text)
    previous_citation_end = -1
    for match in _CITE_RE.finditer(text):
        start, end = match.span()
        if any(start < right and end > left for left, right in protected):
            continue
        line_start = text.rfind("\n", 0, start) + 1
        prefix = text[line_start:start].rstrip()
        if (not prefix or prefix.lstrip().startswith("|")
                or prefix[-1] in "=([{,:"
                or _BRACKET_VALUE_CONTEXT.search(prefix)
                or _BRACKET_UNIT_RE.match(text[end:])
                or (start != previous_citation_end and not text[start-1].isspace()
                    and text[start-1] not in ".!?;)")):
            continue
        result[start:end] = " " * (end - start)
        previous_citation_end = end
    return "".join(result)


def compare_excerpts(before: str, after: str) -> dict:
    """Compare original vs. proposed text and highlight scientific risk changes."""
    before_n = _normalize(before)
    after_n = _normalize(after)

    before_numeric = _without_prose_citations(before_n)
    after_numeric = _without_prose_citations(after_n)
    # Ordered occurrences catch changed repeats and swapped quantities.
    before_nums = _BARE_NUM_RE.findall(before_numeric)
    after_nums = _BARE_NUM_RE.findall(after_numeric)
    before_units = [(m.group(1), m.group(2).lower()) for m in _NUM_UNIT_RE.finditer(before_numeric)]
    after_units = [(m.group(1), m.group(2).lower()) for m in _NUM_UNIT_RE.finditer(after_numeric)]
    before_cites = _CITE_RE.findall(before_n)
    after_cites = _CITE_RE.findall(after_n)
    before_tables = _extract_table_lines(before_n)
    after_tables = _extract_table_lines(after_n)
    before_formulas = _FORMULA_RE.findall(before_n)
    after_formulas = _FORMULA_RE.findall(after_n)
    before_strong = sorted({m.group(0).lower() for m in _STRONG_CLAIM_RE.finditer(before_n)})
    after_strong = sorted({m.group(0).lower() for m in _STRONG_CLAIM_RE.finditer(after_n)})

    diff_lines = list(
        difflib.unified_diff(
            before_n.splitlines(),
            after_n.splitlines(),
            fromfile="before",
            tofile="after",
            lineterm="",
        )
    )
    return {
        "changed": before_n != after_n,
        "numbers_changed": before_nums != after_nums,
        "numbers_added": sorted((Counter(after_nums) - Counter(before_nums)).elements()),
        "numbers_removed": sorted((Counter(before_nums) - Counter(after_nums)).elements()),
        "units_changed": before_units != after_units,
        "citations_changed": before_cites != after_cites,
        "citations_added": sorted(set(after_cites) - set(before_cites)),
        "citations_removed": sorted(set(before_cites) - set(after_cites)),
        "tables_changed": before_tables != after_tables,
        "formulas_changed": before_formulas != after_formulas,
        "claim_strength_increased": bool(set(after_strong) - set(before_strong)) or len(_HEDGE_RE.findall(after_n)) < len(_HEDGE_RE.findall(before_n)),
        "claim_strength_changed": before_strong != after_strong or _HEDGE_RE.findall(before_n) != _HEDGE_RE.findall(after_n),
        "strong_terms_added": sorted(set(after_strong) - set(before_strong)),
        "unified_diff": "\n".join(diff_lines),
    }


class DraftVersionStore:
    """Persistent, append-only version history for one manuscript directory."""

    def __init__(self, base: str | Path, *, filename: str = HISTORY_FILE):
        self._base = Path(base).expanduser().resolve()
        self._filename = filename
        self._relative = ""
        self._state = self._load()

    @classmethod
    def for_manuscript(cls, base: Path, relative: str, content: str):
        """A changed import starts a separate history, even at the same path."""
        path = unlinked(base, relative).relative_to(base.resolve()).as_posix()
        digest = sha(_normalize(content).encode("utf-8"))
        identity = sha([path, digest])
        store = cls(base, filename=f".labs-draft-{identity}.json")
        store._relative = path
        if store.versions and store.versions[0]["sha256"] != digest:
            raise ValueError("Draft history does not match the imported manuscript.")
        return store

    def _path(self) -> Path:
        return unlinked(self._base, self._filename)

    def _load(self) -> dict:
        path = self._path()
        self._snapshot = read_record(path) if path.is_file() else None
        if self._snapshot is None:
            return {"schema": HISTORY_SCHEMA, "current_version_id": "", "versions": [], "proposals": []}
        data = json_bytes(self._snapshot)
        if not isinstance(data, dict) or data.get("schema") != HISTORY_SCHEMA:
            raise ValueError("Unsupported draft version history schema")
        for index, version in enumerate(data["versions"], 1):
            if (version["version_id"] != f"v{index}"
                    or sha(version["content"].encode("utf-8")) != version["sha256"]):
                raise ValueError("Draft version integrity check failed.")
        if not data["versions"] or data["current_version_id"] != data["versions"][-1]["version_id"]:
            raise ValueError("Invalid current draft version.")
        return data

    def _save(self) -> None:
        try:
            raw = json.dumps(self._state, ensure_ascii=False, indent=2).encode("utf-8")
            if len(raw) > 32 * 1024 * 1024:
                raise ValueError("Draft history exceeds 32 MiB. Export and start a new history.")
            with WS.metadata_update(self._base):
                path = self._path()
                if self._snapshot != (read_record(path) if path.is_file() else None):
                    raise StaleProposalError("History changed elsewhere. Reopen the draft before editing.")
                WS.atomic_write(path, raw, base=self._base)
                self._snapshot = raw
        except Exception:
            self._state = (json_bytes(self._snapshot) if self._snapshot is not None else
                           {"schema": HISTORY_SCHEMA, "current_version_id": "", "versions": [], "proposals": []})
            raise

    @property
    def versions(self) -> list[dict]:
        return list(self._state["versions"])

    @property
    def current_version(self) -> dict | None:
        cid = self._state.get("current_version_id")
        if not cid:
            return None
        return next((v for v in self._state["versions"] if v["version_id"] == cid), None)

    def get_version(self, version_id: str) -> dict:
        for v in self._state["versions"]:
            if v["version_id"] == version_id:
                return v
        raise KeyError(f"Unknown draft version: {version_id}")

    def initialize(self, content: str, *, origin: str = "initial", note: str = "") -> dict:
        """Create version 1 if empty, or return the existing current version."""
        if self._state["versions"]:
            return self.current_version
        text = _normalize(content)
        rec = {
            "version_id": "v1",
            "parent_version_id": "",
            "sha256": sha(text.encode("utf-8")),
            "content": text,
            "origin": origin,
            "note": note,
            "proposal_id": "",
            "reviewed_draft": False,
            "needs_recheck_spans": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if digest := project_results.verify_draft(self._base, self._relative, text):
            rec["results_table_sha256"] = digest
        self._state["versions"].append(rec)
        self._state["current_version_id"] = rec["version_id"]
        self._save()
        return rec

    @property
    def pending_proposals(self) -> tuple[RevisionProposal, ...]:
        current = self.current_version
        if not current:
            return ()
        proposals = []
        for row in self._state["proposals"]:
            if row.get("status") != "pending" or row.get("base_version_id") != current["version_id"]:
                continue
            if row.get("base_sha256") != current["sha256"]:
                continue
            fields = {key: row[key] for key in RevisionProposal.__dataclass_fields__}
            fields["allowed_source_ids"] = tuple(fields["allowed_source_ids"])
            proposal = RevisionProposal(**fields)
            if (0 <= proposal.start <= proposal.end <= len(current["content"])
                    and current["content"][proposal.start:proposal.end] == proposal.original_excerpt):
                proposals.append(proposal)
        return tuple(proposals)

    def create_proposal(
        self,
        *,
        start: int,
        end: int,
        proposed_excerpt: str,
        reason: str,
        issue_id: str = "",
        allowed_source_ids: list[str] | tuple[str, ...] = (),
        origin: str = "assistant",
    ) -> RevisionProposal:
        """Create a revision proposal bound to the current version and exact character span."""
        cur = self.current_version
        if cur is None:
            raise ValueError("Initialize draft history before creating a proposal.")
        content = cur["content"]
        if not (isinstance(start, int) and isinstance(end, int) and 0 <= start <= end <= len(content)):
            raise ScopeViolationError(f"Invalid edit span [{start}, {end}] for manuscript length {len(content)}.")
        prop = RevisionProposal(
            proposal_id="prop-" + uuid4().hex[:12],
            base_version_id=cur["version_id"],
            base_sha256=cur["sha256"],
            start=start,
            end=end,
            original_excerpt=content[start:end],
            proposed_excerpt=_normalize(proposed_excerpt),
            reason=reason.strip(),
            issue_id=issue_id,
            allowed_source_ids=tuple(allowed_source_ids),
            origin=origin,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        self._state["proposals"].append({**prop.to_dict(), "status": "pending"})
        self._save()
        return prop

    def compare_proposal(self, proposal: RevisionProposal) -> dict:
        diff = compare_excerpts(proposal.original_excerpt, proposal.proposed_excerpt)
        before = self.get_version(proposal.base_version_id)["content"]
        after = before[:proposal.start] + proposal.proposed_excerpt + before[proposal.end:]
        diff["tables_changed"] = _extract_table_lines(before) != _extract_table_lines(after)
        # An operator, unit suffix or one digit may have been selected in isolation.
        diff["formulas_changed"] = _FORMULA_RE.findall(before) != _FORMULA_RE.findall(after)
        diff["citations_changed"] = _CITE_RE.findall(before) != _CITE_RE.findall(after)
        diff["measurements_locked"] = draft_science.measurements_changed(self._base, self._relative, before, after)
        if proposal.origin == project_results.ORIGIN:
            diff["approved_transfer"] = project_results.verified_transfer(
                self._base, self._relative, self.get_version(proposal.base_version_id), proposal)
        elif digest := self.get_version(proposal.base_version_id).get("results_table_sha256"):
            if project_results.table_digest(after) != digest:
                diff["measurements_locked"] = True
        diff["units_changed"] = [(m[1], m[2]) for m in _NUM_UNIT_RE.finditer(before)] != [
            (m[1], m[2]) for m in _NUM_UNIT_RE.finditer(after)]
        return diff

    def _pending(self, proposal: RevisionProposal) -> dict:
        for saved in self._state["proposals"]:
            if saved == {**proposal.to_dict(), "status": "pending"}:
                return saved
        raise StaleProposalError("Proposal is no longer pending in this history.")

    def accept_proposal(
        self,
        proposal: RevisionProposal,
        *,
        lock_tables: bool = True,
    ) -> dict:
        """Apply a scoped proposal to create a new version; block stale or table-breaking edits."""
        cur = self.current_version
        if cur is None:
            raise ValueError("No current draft version exists.")
        if cur["version_id"] != proposal.base_version_id or cur["sha256"] != proposal.base_sha256:
            raise StaleProposalError(
                "Manuscript changed after this proposal was created; regenerate or re-verify before accepting."
            )
        content = cur["content"]
        if content[proposal.start:proposal.end] != proposal.original_excerpt:
            raise StaleProposalError("Target excerpt no longer matches the current manuscript.")

        pending = self._pending(proposal)
        pilot_sources = None
        if proposal.origin.startswith("pilot:"):
            from .agent_pilot import check_proposal
            pilot_sources = check_proposal(self._base, proposal, self._relative)
        diff = self.compare_proposal(proposal)
        transfer = diff.get("approved_transfer")
        if not transfer and diff["measurements_locked"]:
            raise ScopeViolationError("Approved measurements are locked. Revisit data approval before changing them.")
        if not transfer and lock_tables and diff["tables_changed"]:
            raise ScopeViolationError(
                "Approved tables are locked during prose revision. Return to data approval to edit table values."
            )

        prefix = content[:proposal.start]
        suffix = content[proposal.end:]
        new_content = prefix + proposal.proposed_excerpt + suffix
        # Verify strictly zero changes outside [start, end].
        assert new_content[:proposal.start] == prefix
        assert new_content[proposal.start + len(proposal.proposed_excerpt):] == suffix

        next_id = f"v{len(self._state['versions']) + 1}"
        new_end = proposal.start + len(proposal.proposed_excerpt)
        rec = {
            "version_id": next_id,
            "parent_version_id": cur["version_id"],
            "sha256": sha(new_content.encode("utf-8")),
            "content": new_content,
            "origin": proposal.origin,
            "note": proposal.reason,
            "proposal_id": proposal.proposal_id,
            "reviewed_draft": False,  # Revisions never inherit whole-paper approval.
            "needs_recheck_spans": [{"start": proposal.start, "end": new_end, "reason": "revised_excerpt"}],
            "diff_summary": {k: v for k, v in diff.items() if k != "unified_diff"},
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _inherit_evidence(rec, cur)
        if transfer:
            rec["results_table_sha256"] = transfer
        if pilot_sources:
            rec["evidence_paths"] = pilot_sources
            rec["evidence_hashes"] = [item.split(":", 1)[0] for item in proposal.allowed_source_ids]
        self._state["versions"].append(rec)
        self._state["current_version_id"] = next_id
        pending.update(status="accepted", result_version_id=next_id)
        self._save()
        return rec

    def reject_proposal(self, proposal: RevisionProposal, *, reason: str = "") -> dict:
        """Record rejection without modifying the current draft version."""
        self._pending(proposal).update(status="rejected", rejection_reason=reason.strip())
        self._save()
        return self.current_version

    def edit_manually(self, *, start: int, end: int, replacement: str, note: str = "Manual edit") -> dict:
        """Convenience wrapper for a manual scoped edit that still creates a tracked version."""
        prop = self.create_proposal(
            start=start,
            end=end,
            proposed_excerpt=replacement,
            reason=note,
            origin="manual",
        )
        return self.accept_proposal(prop, lock_tables=True)

    def undo(self, *, note: str = "Undo last change") -> dict:
        """Restore the parent version as a new traceable version (append-only history)."""
        cur = self.current_version
        if cur is None or not cur.get("parent_version_id"):
            raise ValueError("Cannot undo: no parent version exists.")
        parent = self.get_version(cur["parent_version_id"])
        next_id = f"v{len(self._state['versions']) + 1}"
        rec = {
            "version_id": next_id,
            "parent_version_id": cur["version_id"],
            "restored_from_version_id": parent["version_id"],
            "sha256": parent["sha256"],
            "content": parent["content"],
            "origin": "undo",
            "note": note,
            "proposal_id": "",
            "reviewed_draft": False,
            "needs_recheck_spans": [{"start": 0, "end": len(parent["content"]), "reason": "restored_version"}],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _inherit_evidence(rec, parent)
        self._state["versions"].append(rec)
        self._state["current_version_id"] = next_id
        self._save()
        return rec


def _inherit_evidence(version, original):
    """Preserve citation order across versions without inheriting a review decision."""
    for key in ("evidence_paths", "evidence_hashes"):
        if key in original:
            version[key] = list(original[key])
    if "results_table_sha256" in original:
        version["results_table_sha256"] = original["results_table_sha256"]
