"""PRIV-01: pre-send payload preview from the same selection as crew_research.

The summary shown to the user never contains raw content or credentials. Its
``payload_sha256`` pins the exact provider projection that crew_research.refresh
recomputes before every send, so a later edit, grant change or revocation blocks
the send instead of silently transmitting a different payload.
"""
from __future__ import annotations

from pathlib import Path

from . import research_project as P, research_sharing as S, sharing_store as SS


def build_send_preview(*, project: dict, inventory: dict, registry: dict, approval: dict | None,
                       base, recipient: str, call_cap: int = 0, external_search: bool = False,
                       storage: str = "", task_kind: str = "", sharing_stamp=None,
                       grants: dict | None = None, scope: str = "provider",
                       run_spec_digest: str = "") -> dict:
    """Return a secret-free preview plus the digest of the exact provider payload."""
    base = Path(base).resolve()
    if grants is not None:
        stamp = tuple(sharing_stamp) if sharing_stamp is not None else SS.store_stamp(base)
    elif sharing_stamp is None:
        grants, stamp = SS.read_store(base)
    else:
        grants = SS.require_stamp(base, sharing_stamp)
        stamp = tuple(sharing_stamp)
    contents = {
        m["sha256"]: P.read_bytes(P.unlinked(base, m["path"])).decode("utf-8-sig")
        for m in inventory["materials"] if m["role"] != "figure"
    }
    view = S.provider_projection(project, {**inventory, "contents": contents},
                                 registry, approval, grants, recipient=recipient)
    raw = P.canonical(view)
    summary = {
        "schema": 1,
        "recipient": recipient,
        "scope": scope,
        "task_kind": task_kind,
        "data_categories": sorted({
            "project_question",
            *(("raw_material:" + m["role"]) for m in view["materials"]),
            *(("approved_observation:" + row.get("kind", "row")) for row in view["observations"]),
            *(("trial_context:" + str(ctx.get("kind", "context"))) for ctx in view["trial_context"]),
        }),
        "selected_files": [
            {"id": m["id"], "role": m["role"], "sha256": m["sha256"], "bytes": len(contents.get(m["sha256"], "").encode("utf-8"))}
            for m in view["materials"]
        ],
        "derived_data": {
            "observations": len(view["observations"]),
            "trial_context": len(view["trial_context"]),
            "has_approved_results": view["has_approved_results"],
        },
        "external_search": bool(external_search),
        "call_cap": int(call_cap),
        "storage": storage,
        "sharing_stamp": [stamp[0], stamp[1]],
        "approval_sha256": P.sha(approval) if approval is not None else "",
        "project_sha256": P.sha(project),
        "run_spec_digest": run_spec_digest,
        "payload_sha256": P.sha(raw),
    }
    return summary


def for_new_run(spec, project_summary: dict | None = None) -> dict:
    """Describe the same recipient, search policy and limits that the worker will use."""
    if spec.resume_from or not spec.recipient:
        raise ValueError("A new run and recipient are required for the send preview.")
    if spec.project_file:
        if (not project_summary or not spec.payload_sha256
                or project_summary.get("payload_sha256") != spec.payload_sha256
                or project_summary.get("recipient") != spec.recipient):
            raise ValueError("Cannot verify project sharing. Review materials before starting.")
        summary = dict(project_summary)
    else:
        categories = ["research_question"]
        if spec.chat_context:
            categories.append(f"chat ({len(spec.chat_context)} characters)")
        if spec.seed_papers:
            categories.append(f"selected sources ({len(spec.seed_papers)})")
        if spec.inputs:
            categories.append("attached text")
        summary = {
            "schema": 1, "recipient": spec.recipient, "scope": "provider",
            "data_categories": categories,
            "selected_files": [{"id": item.rel, "role": item.source, "sha256": item.sha256,
                                "bytes": item.size} for item in spec.inputs],
            "derived_data": {"observations": 0, "trial_context": 0, "has_approved_results": False},
            "payload_sha256": "",
        }
    summary.update(task_kind=spec.task_kind, external_search=spec.search_mode == "web",
                   call_cap=spec.limits.requests, max_tokens=spec.limits.max_tokens,
                   max_run_seconds=spec.limits.max_run_seconds, target_words=spec.limits.words,
                   retention=spec.retention, storage=str(Path(spec.workspace_base) / "runs"),
                   run_spec_digest=spec.digest())
    return summary


def describe_preview(summary: dict) -> str:
    """Short human-readable preview text without any payload content."""
    lines = [
        "Recipient: " + summary["recipient"],
        "Scope: " + summary["scope"],
        "Data categories: " + (", ".join(summary["data_categories"]) or "none"),
        "Selected files: " + (", ".join(
            f"{f['id']} ({f['role']}, {f['sha256'][:16]}…)" for f in summary["selected_files"]
        ) or "none"),
        "Approved observations: " + str(summary["derived_data"]["observations"]),
        "Trial context entries: " + str(summary["derived_data"]["trial_context"]),
        "External search: " + ("yes" if summary["external_search"] else "no"),
        "Request cap: " + (str(summary["call_cap"]) if summary["call_cap"] else "not set"),
        "Stored in: " + (summary["storage"] or "workspace runs folder"),
    ]
    if summary.get("external_search"):
        lines.append("Search queries may be sent to external search services.")
    if summary.get("target_words"):
        lines.extend([
            f"Target: {summary['target_words']:,} words",
            f"Limits: {summary['max_tokens']:,} tokens, {summary['max_run_seconds']:,} active seconds",
            "Retention: " + summary["retention"],
        ])
    if summary.get("payload_sha256"):
        lines.append("Payload fingerprint: " + summary["payload_sha256"][:16] + "…")
    if summary.get("run_spec_digest"):
        lines.append("Run fingerprint: " + summary["run_spec_digest"][:16] + "…")
    return "\n".join(lines)
