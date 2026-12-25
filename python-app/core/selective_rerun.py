"""R4: Selective rerun planner — dry-run preview of retained vs. invalidated DAG nodes, permissions and budget.

Pure Python (no Qt, HTTP adapters, or benchmark imports).
Capabilities:
- Classify change impact (`prose_edit`, `measurement_change`, `source_change`, `review_only`,
  `recipient_or_consent_change`, `unknown`) into retained artifacts, invalidated artifacts,
  and recommended retry entry node (`reviewer` or `writer` first; never legacy `experiment`).
- Inspect a saved run checkpoint in read-only mode (`preview_selective_rerun`) using the exact
  same graph signature, node dependencies, and per-node receipt checks as `crew_state.retry_from`,
  without mutating or archiving any files on disk.
- Report retained nodes, rerun nodes, missing permissions, remaining request/token budget,
  and whether selective rerun is allowed (`can_rerun`) or blocked with explicit reasons.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import crew_protocol as PROTOCOL
from . import crew_state as CS
from . import research_sharing as SHARING
from . import sharing_store as SHARING_STORE

SUPPORTED_RERUN_NODES = ("writer", "reviewer")
CHANGE_KINDS = (
    "prose_edit",
    "measurement_change",
    "source_change",
    "review_only",
    "recipient_or_consent_change",
    "unknown",
)


@dataclass(frozen=True)
class ChangeImpact:
    change_kind: str
    retained: tuple[str, ...]
    recheck: tuple[str, ...]
    recommended_node: str  # "reviewer", "writer", or "" (requires broader/new run or re-consent)
    requires_reconsent: bool
    requires_data_reapproval: bool
    uncertainty_notice: str = ""

    def to_dict(self) -> dict:
        return {
            "change_kind": self.change_kind,
            "retained": list(self.retained),
            "recheck": list(self.recheck),
            "recommended_node": self.recommended_node,
            "requires_reconsent": self.requires_reconsent,
            "requires_data_reapproval": self.requires_data_reapproval,
            "uncertainty_notice": self.uncertainty_notice,
        }


def analyze_change_impact(change_kind: str) -> ChangeImpact:
    """Map a user change to what can be retained vs. what must be rechecked (R4 impact table)."""
    if change_kind == "prose_edit":
        return ChangeImpact(
            change_kind=change_kind,
            retained=("sources", "measurements", "unchanged_sections"),
            recheck=("revised_section_claims", "revised_section_citations", "overall_review_status"),
            recommended_node="reviewer",
            requires_reconsent=False,
            requires_data_reapproval=False,
        )
    if change_kind == "measurement_change":
        return ChangeImpact(
            change_kind=change_kind,
            retained=("unrelated_literature",),
            recheck=("data_approval", "calculations", "tables", "figures", "dependent_conclusions"),
            recommended_node="writer",
            requires_reconsent=True,
            requires_data_reapproval=True,
        )
    if change_kind == "source_change":
        return ChangeImpact(
            change_kind=change_kind,
            retained=("other_valid_sources",),
            recheck=("claims_citing_old_source", "related_synthesis", "reference_list"),
            recommended_node="writer",
            requires_reconsent=False,
            requires_data_reapproval=False,
        )
    if change_kind == "review_only":
        return ChangeImpact(
            change_kind=change_kind,
            retained=("selected_manuscript", "sources", "measurements"),
            recheck=("review_findings", "review_decisions"),
            recommended_node="reviewer",
            requires_reconsent=False,
            requires_data_reapproval=False,
        )
    if change_kind == "recipient_or_consent_change":
        return ChangeImpact(
            change_kind=change_kind,
            retained=("local_saved_artifacts",),
            recheck=("sending_stopped", "reconfirm_sharing_scope"),
            recommended_node="",
            requires_reconsent=True,
            requires_data_reapproval=False,
        )
    return ChangeImpact(
        change_kind="unknown",
        retained=(),
        recheck=("full_scope_review",),
        recommended_node="writer",
        requires_reconsent=False,
        requires_data_reapproval=False,
        uncertainty_notice=(
            "Dependencies could not be narrowed automatically. Confirm whether to expand "
            "the rerun scope to writer or start a new run."
        ),
    )


def _check_permissions_for_rerun(
    checkpoint: dict,
    workspace_base: Path | None,
    recipient: str,
) -> list[str]:
    missing: list[str] = []
    if not recipient:
        return missing
    if workspace_base is None:
        return missing
    try:
        store, _ = SHARING_STORE.read_store(workspace_base)
    except Exception as exc:  # noqa: BLE001
        return [f"sharing_store_unreadable: {exc}"]

    excluded = checkpoint.get("excluded_grant_ids") or []
    try:
        effective = SHARING.branch_permissions(store, excluded)
    except Exception as exc:  # noqa: BLE001
        return [f"sharing_store_invalid: {exc}"]

    # For typed research projects, verify active derivation permission for the recipient.
    if checkpoint.get("research_project"):
        try:
            SHARING.require_derivation_grant(effective, recipient)
        except PermissionError as exc:
            missing.append(str(exc))
    return missing


def preview_selective_rerun(
    run_dir: str | Path,
    node_name: str,
    *,
    workspace_base: str | Path | None = None,
    recipient: str = "",
) -> dict:
    """Read-only preview of a selective rerun from `writer` or `reviewer`.

    Never mutates the checkpoint, archives files, resets quota, or calls a model.
    """
    from . import crew_graph as G

    base = Path(run_dir).expanduser().resolve()
    blockers: list[str] = []

    if node_name not in SUPPORTED_RERUN_NODES:
        return {
            "can_rerun": False,
            "node_name": node_name,
            "retained_nodes": [],
            "rerun_nodes": [],
            "blockers": [f"Selective rerun in R4 supports {SUPPORTED_RERUN_NODES}; got {node_name!r}."],
            "missing_permissions": [],
            "budget": {},
        }

    try:
        original = CS.read_json(base, "context/checkpoint.json")
    except Exception as exc:  # noqa: BLE001
        return {
            "can_rerun": False,
            "node_name": node_name,
            "retained_nodes": [],
            "rerun_nodes": [],
            "blockers": [f"Could not read checkpoint: {exc}"],
            "missing_permissions": [],
            "budget": {},
        }

    options = original.get("options") or {}
    nodes = G.nodes_for_kind(
        options.get("task_kind", "research"),
        allow_code=bool(options.get("run_experiments", False)),
        research_mode=(original.get("research_project") or {}).get("mode"),
        autonomous=bool(options.get("autonomous_web", False)),
    )
    layers = G._layers(nodes)
    names = {node.name for node in nodes}
    if node_name not in names:
        blockers.append(f"Node {node_name!r} is unavailable in this run's workflow.")

    progress = original.get("progress") or {}
    signature = PROTOCOL.digest([(node.name, node.deps) for node in nodes])
    if progress.get("graph_signature") != signature:
        blockers.append("Saved DAG signature differs from the current workflow; start a new run.")

    completed = set(progress.get("completed_nodes") or [])
    if not completed <= names:
        blockers.append("Checkpoint contains unknown completed nodes.")

    affected = {node_name} if node_name in names else set()
    for layer in layers:
        for node in layer:
            if any(dep in affected for dep in node.deps):
                affected.add(node.name)
    retained = completed - affected

    receipts = (original.get("context") or {}).get("node_receipts") or {}
    for layer in layers:
        for node in layer:
            if node.name not in retained:
                continue
            receipt = receipts.get(node.name) or {}
            output = receipt.get("output")
            if (
                receipt.get("state") != "complete"
                or not isinstance(output, dict)
                or receipt.get("workflow_version") != PROTOCOL.WORKFLOW_VERSION
                or receipt.get("output_sha256") != PROTOCOL.digest(output)
                or any(dep not in retained for dep in node.deps)
            ):
                blockers.append(f"Invalid or incomplete receipt for retained node {node.name!r}.")

    for node in nodes:
        if node.name == node_name:
            missing_deps = [dep for dep in node.deps if dep not in retained]
            if missing_deps:
                blockers.append(f"Predecessor node(s) not completed/retained: {', '.join(missing_deps)}.")

    ws_root = Path(workspace_base).expanduser().resolve() if workspace_base else None
    missing_perms = _check_permissions_for_rerun(original, ws_root, recipient)
    if missing_perms:
        blockers.extend(missing_perms)

    prod = original.get("production_budget") or {}
    max_requests = original.get("max_requests") or prod.get("max_requests") or 0
    used_requests = prod.get("confirmed_http_attempts")
    if used_requests is None:
        used_requests = original.get("usage", {}).get("calls", 0)
    remaining_requests = max(0, int(max_requests) - int(used_requests)) if max_requests else None
    if remaining_requests is not None and remaining_requests <= 0:
        blockers.append("Run request limit reached (0 requests remaining); selective rerun will not reset quota.")

    budget_info = {
        "max_requests": max_requests,
        "confirmed_http_attempts": used_requests,
        "remaining_requests": remaining_requests,
        "actual_tokens": prod.get("actual_tokens"),
        "usage_complete": bool(prod.get("usage_complete", False)),
    }

    ordered_retained = [n.name for layer in layers for n in layer if n.name in retained]
    ordered_rerun = [n.name for layer in layers for n in layer if n.name in affected]

    return {
        "can_rerun": len(blockers) == 0,
        "node_name": node_name,
        "retained_nodes": ordered_retained,
        "rerun_nodes": ordered_rerun,
        "blockers": blockers,
        "missing_permissions": missing_perms,
        "budget": budget_info,
    }
