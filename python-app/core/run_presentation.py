"""Plain text shared by the live Labs status and saved run views."""
from __future__ import annotations

from dataclasses import dataclass

from .run_summary import read_run_summary


@dataclass(frozen=True)
class Completion:
    state: str
    message: str
    timeline: str
    progress: str
    waiting: bool = False


def usage_text(record: dict) -> str:
    """Raw workflow counters are not receipts, even when they contain zero."""
    if "production_usage" in record or "usage" not in record:
        usage = read_run_summary({"run.json": record}).usage
        sent, reserved, tokens = usage.confirmed_http_attempts, usage.reserved_requests, usage.actual_tokens
    else:
        usage = record.get("usage") or {}
        sent, reserved = usage.get("confirmed_http_attempts"), usage.get("reserved_requests")
        tokens = usage.get("actual_tokens") if usage.get("usage_complete") is True else None
    parts = [f"{sent:,} confirmed HTTP" if type(sent) is int else "HTTP unknown"]
    if type(reserved) is int and (sent is None or reserved > sent):
        parts.append(f"{reserved:,} reserved")
    parts.append(f"{tokens:,} tokens" if type(tokens) is int else "tokens unknown")
    return " · ".join(parts)


_EXECUTION_LABELS = {
    "running": "Running",
    "paused": "Paused",
    "interrupted": "Interrupted",
    "stopped": "Stopped",
    "timeout": "Timed out",
    "cancelled": "Cancelled",
    "canceled": "Cancelled",
    "error": "Failed",
    "failed": "Failed",
    "save_failed": "Save failed",
    "rejected": "Rejected",
    "permission_denied": "Permission denied",
    "unavailable": "Unavailable",
}


def status_label(record: dict) -> str:
    """One text label shared by Runs list items, filters and selection details.

    Execution state and manuscript review stay separate inside RunSummary; this
    short label gives both without implying scientific approval or publication.
    """
    if not isinstance(record, dict) or not record or record.get("problem"):
        return "Status unavailable"
    execution, status = record.get("execution_status"), record.get("status")
    gates = record.get("pending_gates") or []
    # A resumable checkpoint can retain a gate even when its execution has
    # stopped or failed. Do not mistake a saved gate for an active wait.
    effective = execution if execution not in (None, "", "unknown") else status
    if effective == "awaiting_approval":
        return "Awaiting approval"
    if effective == "complete" or effective in ("ok", "needs_review"):
        return "Complete · reviewed" if status == "ok" and not gates else "Complete · needs review"
    if not effective:
        return "Status unknown"
    return _EXECUTION_LABELS.get(str(effective), str(effective).replace("_", " ").capitalize())


_GATE_TITLES = {
    "research_plan": "Research direction",
    "literature": "Literature screening",
    "plan": "Plan & synthesis",
    "quality": "Final draft review",
}


def pending_gate_label(record: dict) -> str:
    """Describe the next saved review gate separately from execution status."""
    if not isinstance(record, dict) or record.get("problem"):
        return ""
    gates = record.get("pending_gates")
    if not isinstance(gates, (list, tuple)) or not gates:
        return ""
    title = _GATE_TITLES.get(gates[0]) if isinstance(gates[0], str) else None
    return f"{title} gate pending" if title else "Review gate pending"


def _review_notes(record: dict) -> list[str]:
    notes = []
    if record.get("verdict"):
        note = f"reviewer: {record['verdict']}"
        if record.get("revise_rounds"):
            note += f" after {record['revise_rounds']} revise rounds"
        notes.append(note)
    audit = record.get("article_audit")
    if audit:
        notes.append(f"claim audit: {audit.get('assessed', 0)} selected claims, "
                     f"{audit.get('issues', 0)} issues ({audit.get('status', 'not_assessed')})")
    if record.get("revision_blocked"):
        notes.append("narrower revision scope needed")
    return notes


def completion(record: dict, *, at_limit: bool, limit_notice: str) -> Completion:
    """Keep execution, manuscript review and persistence failures distinct."""
    status, execution = record.get("status"), record.get("execution_status")
    blocked = status == "awaiting_approval" and at_limit and record.get("pending_gates") != ["quality"]
    usage = usage_text(record)
    if record.get("save_failed") or status == "save_failed":
        reason = str(record.get("save_error") or "Check the results folder and available disk space.")[:240]
        return Completion("error", "The run result could not be saved. Check the results folder.",
                          f"{reason} · {usage}", "error")
    if execution in ("error", "timeout") or status == "error":
        message = limit_notice if at_limit else "The run failed. Check progress and any saved files."
        reason = str(record.get("error") or message)[:240]
        return Completion("error", message, f"{reason} · {usage}", "error")
    if blocked:
        return Completion("warning", limit_notice, f"{limit_notice} {usage}", "paused")
    if status == "awaiting_approval":
        message = "Awaiting your approval — open Saved runs → Resume."
        return Completion("warning", message, f"Human approval required · {usage}", "paused", waiting=True)
    if status == "rejected":
        return Completion("warning", "Rejected at a review gate.", f"Rejected at a gate · {usage}", "paused")
    if status in ("ok", "needs_review"):
        reviewed = status == "ok" and record.get("validation_passed") is True
        title = "Reviewed draft" if reviewed else "Draft needs review"
        notes = " · ".join([title, usage, *_review_notes(record)])
        if reviewed:
            return Completion("success", "Reviewed draft (original). Independently verify claims before publication.",
                              notes, "succeeded")
        if execution == "complete":
            return Completion("warning", "Run complete. Draft needs review.", notes, "succeeded")
        return Completion("warning", "Draft needs review. Check run progress.", notes, "paused")
    reason = str(record.get("error") or "Research task stopped.")[:240]
    return Completion("warning", "Research task stopped.", f"{reason} · {usage}", "paused")
