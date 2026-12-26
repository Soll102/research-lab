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
from .research_project import unlinked
from .run_budget import restore_limits

SUPPORTED_RERUN_NODES = ("writer", "reviewer")
CHANGE_KINDS = (
    "review_only",
    "rewrite",
    "prose_edit",
    "measurement_change",
    "source_change",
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
    if change_kind == "rewrite":
        return ChangeImpact(
            change_kind, ("sources", "measurements", "analysis"),
            ("manuscript", "review_findings", "review_decisions"), "writer", False, False,
        )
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
        return ["Select a recipient and verify sharing first."] if checkpoint.get("research_project") else []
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


def _usage_breakdown(prod: dict) -> dict:
    records = prod.get("receipts")
    if not isinstance(records, list):
        return {}
    return {
        "pending_requests": sum(not r["settled"] for r in records),
        "unknown_usage": sum(r["settled"] and not r["usage_complete"] for r in records),
        "known_tokens": sum(r["actual_tokens"] for r in records if r["usage_complete"]),
        "held_tokens": sum(r["reserved_tokens"] for r in records if not r["usage_complete"]),
    }


def _preview_budget(base: Path, record: dict) -> dict:
    """Use the same validated receipts as resume. Keep unknown legacy usage unknown."""
    path = "context/usage_checkpoint.json"
    latest = CS.read_json(base, path) if unlinked(base, path).is_file() else None
    prod = record.get("production_budget") or {}
    if not isinstance(prod, dict):
        raise ValueError("Invalid production budget")
    if "receipts" in prod or "schema" in prod or latest is not None:
        budget, seconds = restore_limits(record, latest)
        if budget is None:
            raise ValueError("No request receipts in the usage checkpoint.")
        prod = budget.snapshot()
        confirmed = sum(r["settled"] for r in prod["receipts"])
        slots = prod["requests"]
        if not record.get("max_run_seconds"):
            seconds = None
    else:
        confirmed = prod.get("confirmed_http_attempts")
        slots = prod.get("requests", confirmed)
        seconds = None

    cap = prod.get("max_requests", record.get("max_requests"))
    if cap is not None and record.get("max_requests", cap) != cap:
        raise ValueError("Request caps disagree.")
    for value in (confirmed, slots, cap, prod.get("actual_tokens"), prod.get("remaining_tokens")):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("Invalid budget counter.")
    if slots is not None and confirmed is not None and confirmed > slots:
        raise ValueError("Confirmed requests exceed reservations.")
    remaining = max(0, cap - slots) if cap is not None and slots is not None else None
    return {
        "max_requests": cap, "confirmed_http_attempts": confirmed,
        "reserved_requests": slots, "remaining_requests": remaining,
        "actual_tokens": prod.get("actual_tokens"), "remaining_tokens": prod.get("remaining_tokens"),
        "remaining_seconds": seconds, "usage_complete": prod.get("usage_complete") is True,
        **_usage_breakdown(prod),
    }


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
        autonomous=bool(original.get("autonomous_web", False)),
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
    if names - completed - affected:
        blockers.append("Other steps are incomplete. Resume them first to avoid expanding this rerun.")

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

    budget_info = {}
    try:
        budget_info = _preview_budget(base, original)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        blockers.append(f"Could not verify budget receipts: {exc}")
    else:
        if budget_info["remaining_requests"] is None:
            blockers.append("Request budget unknown. Verify the saved usage before rerunning.")
        elif not budget_info["remaining_requests"]:
            blockers.append("Run request limit reached (0 requests remaining).")
        if budget_info.get("pending_requests"):
            blockers.append("An earlier request has no response receipt. Resolve it before repeating a step.")
        if budget_info["remaining_tokens"] == 0:
            blockers.append("Run token limit reached.")
        if budget_info["remaining_seconds"] == 0:
            blockers.append("Run time limit reached.")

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


@dataclass(frozen=True)
class RetryPlan:
    """Pin the checkpoint, existing receipts and live permission scope without any key."""

    base: Path
    run_dir: Path
    workspace_id: str
    node: str
    recipient: str
    kept: tuple[str, ...]
    repeat: tuple[str, ...]
    materials: tuple[str, ...]
    models: tuple[str, ...]
    report_sha256: str
    scope_sha256: str
    fingerprint: str
    used: int
    remaining: int
    tokens_remaining: int
    known_tokens: int
    unknown_usage: int
    held_tokens: int
    seconds: float | None
    original_requests: int | None

    def receipt(self):
        # Only aggregate counters and digests follow the run through later resumes.
        return {"schema": 1, "node": self.node, "scope_sha256": self.scope_sha256,
                "report_sha256": self.report_sha256, "fingerprint": self.fingerprint,
                "before": self.used, "original_requests": self.original_requests,
                "known_tokens_before": self.known_tokens, "unknown_before": self.unknown_usage}


def _admitted_models(roles, node):
    from . import budget as B, model_catalog, model_policy

    override = model_catalog.available_role_plan(roles)
    choices = {}
    allowed = {}
    for role in sorted(set(override) | set(B.ROLE_MODELS)):
        enabled = []
        for mid in override.get(role) or B.ROLE_MODELS.get(role, []):
            if mid not in allowed:
                try:
                    model_policy.require_free_model(mid)
                except ValueError:
                    allowed[mid] = False
                else:
                    allowed[mid] = True
            if allowed[mid]:
                enabled.append(mid)
        choices[role] = enabled
    primary = ("reviewer",) if node == "reviewer" else ("writer", "reviewer")
    if any(not choices.get(role) for role in primary):
        raise PermissionError("No verified free model for this step. Wait or enable one in Settings.")
    return choices


def _verify_file(base, item, key):
    from .research_project import read_bytes, sha

    path = unlinked(base, item[key])
    if (not path.is_file() or path.stat().st_size != item["bytes"]
            or sha(read_bytes(path)) != item["sha256"]):
        raise ValueError(f"Source changed · {item['path']}. Review dependent claims and start a new run.")


def _live_scope(base, run, record, node, typed):
    """Validate every source, including the workspace originals behind frozen copies."""
    from . import model_policy, storage
    from .research_project import sha
    from .run_spec import workspace_identity

    if workspace_identity(base) != record["workspace_id"] or Path(record["workspace_root"]).resolve() != base:
        raise PermissionError("Open this run in its original workspace.")
    saved = record["provider"]
    scope = storage.openrouter_quota_scope()
    if not scope or (saved["kind"], saved["profile_id"], saved["recipient"]) != (
            "openrouter", "openrouter", "openrouter"):
        raise PermissionError("Select the original OpenRouter recipient and confirm the sharing scope.")
    model_policy.require_endpoint(saved["endpoint"])
    choices = _admitted_models(record["options"]["role_models"], node)
    store, stamp = SHARING_STORE.read_store(base)
    live = SHARING.branch_permissions(store, record.get("excluded_grant_ids", []))
    materials = []
    identities = []
    for item in record["state"]["local_inputs"]:
        _verify_file(base, item, "path")
        _verify_file(run, item, "snapshot")
        SHARING.require_grant(live, item["sha256"], "provider", "openrouter")
        identities.append((item["path"], item["sha256"]))
        materials.append(f"{item['path']} · {item['sha256'][:10]}")
    if typed is not None:
        SHARING.require_derivation_grant(live, "openrouter")
        identities.extend([sha(typed["project"]), sha(typed["approval"]), typed["registry"]["sha256"]])
        for item in typed["inventory"]["materials"]:
            _verify_file(base, item, "path")
            _verify_file(run, item, "snapshot")
            identities.append((item["path"], item["sha256"]))
            try:
                SHARING.require_grant(live, item["sha256"], "provider", "openrouter")
            except PermissionError:
                continue  # Local originals are not included in the provider projection.
            if item["role"] != "figure":
                materials.append(f"{item['path']} · {item['sha256'][:10]}")
        materials.append("Approved observations and permitted derived context")
    if record["options"].get("chat_context"):
        materials.append("Saved conversation context")
    if record["options"].get("seed_papers") or record["state"].get("papers"):
        materials.append("Saved references and excerpts")
    models = tuple(sorted({mid for pool in choices.values() for mid in pool}))
    return (sha([record["workspace_id"], run.name, node, scope, choices, stamp, identities,
                 record.get("excluded_grant_ids", [])]), tuple(materials), models)


def _verify_draft(run, text, expected=None):
    from .research_project import sha

    raw = text.encode("utf-8")
    path = unlinked(run, "08_report.md")
    if not raw.strip() or not path.is_file() or path.stat().st_size != len(raw) or path.read_bytes() != raw:
        raise ValueError("The draft changed. Review the edited version in Writing before continuing.")
    digest = sha(raw)
    if expected and digest != expected:
        raise ValueError("This review was confirmed for another draft.")
    return digest


def prepare_retry(run_dir, node, *, workspace_base) -> RetryPlan:
    """Approve only a reproducible saved workflow. Never load the API key here."""
    from . import research_project as P

    base = Path(workspace_base).resolve()
    run = Path(run_dir).absolute()
    if run != unlinked(base, f"runs/{run.name}") or not run.is_dir():
        raise PermissionError("This run is outside the workspace.")
    unlinked(run, "context/checkpoint.json")
    record = CS.read_json(run, "context/checkpoint.json")
    if record.get("schema") != CS.SCHEMA or record.get("workflow_version") != PROTOCOL.WORKFLOW_VERSION:
        raise ValueError("Only a checkpoint from the current workflow can be restarted.")
    if (not record.get("workspace_id") or not record.get("workspace_root")
            or Path(record["workspace_root"]).resolve() != base
            or any(k not in (record.get("options") or {}) for k in CS.OPTIONS)
            or any(k not in (record.get("state") or {}) for k in CS.STATE)):
        raise ValueError("Missing workspace or input metadata. Keep this run read-only.")
    if (record["progress"].get("pending_gates") or record.get("status") == "awaiting_approval"
            or record["progress"].get("revision_pending")):
        raise ValueError("Resolve the current decision or unfinished revision in Saved runs first.")
    preview = preview_selective_rerun(run, node, workspace_base=base, recipient="openrouter")
    if not preview["can_rerun"]:
        raise ValueError(" ".join(preview["blockers"]))
    if set(preview["rerun_nodes"]) - set(SUPPORTED_RERUN_NODES):
        raise ValueError("This graph would repeat other steps. Review the complete workflow first.")
    info = preview["budget"]
    if (info.get("pending_requests") != 0 or info["remaining_tokens"] is None
            or info["confirmed_http_attempts"] is None):
        raise ValueError("A complete request ledger is required to prevent resetting the run budget.")
    usage_path = "context/usage_checkpoint.json"
    usage = CS.read_json(run, usage_path) if unlinked(run, usage_path).is_file() else None
    typed = P.validate_project_resume(run, record)
    if typed is not None:
        binding = record["research_project"]
        if (binding.get("state_sha256") != PROTOCOL.digest(record["state"])
                or binding.get("context_sha256") != PROTOCOL.digest(record["context"])):
            raise ValueError("Saved project data changed. Start a new attempt.")
    scope, materials, models = _live_scope(base, run, record, node, typed)
    report = record["state"]["report"]
    digest = _verify_draft(run, report) if (
        node == "reviewer" or report or unlinked(run, "08_report.md").exists()) else ""
    before = info["confirmed_http_attempts"]
    progress = record["progress"]
    previous = progress.get("selective_retry") or {}
    original = previous.get("original_requests") if progress.get("retry_from") else (
        before if progress.get("phase") == "complete" else None)
    if original is not None and (type(original) is not int or not 0 <= original <= before):
        raise ValueError("The original attempt's receipt count is invalid.")
    signature = P.sha([record, usage, scope, digest, node, preview["budget"]])
    return RetryPlan(base, run, record["workspace_id"], node, "openrouter",
                     tuple(preview["retained_nodes"]), tuple(preview["rerun_nodes"]),
                     materials, models, digest, scope, signature, before,
                     info["remaining_requests"], info["remaining_tokens"], info["known_tokens"],
                     info["unknown_usage"], info["held_tokens"], info["remaining_seconds"], original)


def verify_retry(plan: RetryPlan) -> None:
    from . import workspace_branch
    if not isinstance(plan, RetryPlan):
        raise ValueError("Preview this rerun before confirming.")
    workspace_branch.writable_checkpoint(plan.run_dir)
    if prepare_retry(plan.run_dir, plan.node, workspace_base=plan.base) != plan:
        raise PermissionError("The selected run, cost, or permission changed. Preview again.")


def bind_retry_guard(crew, record, typed):
    """Fail closed even when this retry is later reopened by ordinary Resume."""
    from . import workspace as WS
    receipt = record.get("progress", {}).get("selective_retry")
    if receipt is None or getattr(crew, "review_only", False):
        return
    node = record["progress"]["retry_from"]
    if (node not in SUPPORTED_RERUN_NODES or receipt["node"] != node or receipt.get("schema") != 1
            or crew.production_budget is None or crew.production_budget.snapshot()["requests"] < receipt["before"]):
        raise PermissionError("This rerun no longer has its approved scope and budget.")
    crew.allow_run = False

    def validate():
        base = Path(crew.workspace_base).resolve()
        run = Path(crew.dir).resolve()
        if WS.active_base().resolve() != base or run != unlinked(base, f"runs/{run.name}"):
            raise PermissionError("Workspace changed. Resume in the original workspace.")
        scope, _, _ = _live_scope(base, run, record, node, typed)
        if scope != receipt["scope_sha256"]:
            raise PermissionError("Sharing, model access or source versions changed. Review again.")
        if node == "reviewer":
            _verify_draft(run, crew.report, receipt["report_sha256"])

    validate()
    crew.retry_guard = validate


def retry_usage(crew):
    """Compare confirmed HTTP requests against the first completed attempt only."""
    approval = getattr(crew, "_progress", {}).get("selective_retry")
    if not approval:
        return None
    ledger = crew.production_budget.snapshot()
    used = sum(r["settled"] for r in ledger["receipts"])
    diff = _usage_breakdown(ledger)
    extra = used - approval["before"]
    original = approval["original_requests"]
    return {"node": approval["node"], "total_http": used, "attempt_http": extra,
            "original_http": original, "difference": extra - original if original is not None else None,
            "reserved_requests": ledger["requests"], "remaining_tokens": ledger["remaining_tokens"],
            "attempt_known_tokens": diff["known_tokens"] - approval["known_tokens_before"],
            "attempt_unknown_usage": diff["unknown_usage"] - approval["unknown_before"], **diff}
