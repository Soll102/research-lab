"""Durable long-run state. JSON only; never serialize credentials or callbacks.

A checkpoint is committed after each DAG node and each revision step. Writing
has its own per-part checkpoint, so resuming a writer does not pay for old parts.
Completed peers in an interrupted parallel layer are reused; unfinished nodes may run again.
"""
from __future__ import annotations

import hashlib
import json
import copy
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import workspace as WS, crew_protocol as PROTOCOL, run_spec as RS

SCHEMA = 1
MAX_STATE_BYTES = 32 * 1024 * 1024
# All projections belong to one finished attempt. The live usage checkpoint
# remains cumulative, including reservations that have not settled.
ATTEMPT_FILES = frozenset({
    "context/checkpoint.json", "context/resume.json", "run.json", "run_header.json",
    "run_diagnostics.json", "readiness.json", "10_usage.json", "10_usage.md",
    "REPRODUCE.md", "peer_review.json", "source_use.json", "lab_observational_assessment.json",
})
OPTIONS = ("question", "task_kind", "timeout_s", "max_papers", "power", "power_cap",
           "power_step_timeout", "chat_context", "seed_papers", "want_reasoning",
           "deep", "deep_report", "budget_mode", "run_experiments", "long_run",
           "article_words", "context_chars", "section_words", "role_models")
STATE = ("ts", "run_id", "papers", "literature", "proposal", "code", "results",
         "analysis", "review", "report", "ideas", "data_text", "evidence",
         "reviewer_feedback", "warnings", "cjk_found", "local_inputs", "local_context",
         "experiment_workdir", "calls", "tokens", "tokens_in", "tokens_out",
         "reasoning_tokens", "models_used")


USAGE = ("calls", "tokens", "tokens_in", "tokens_out", "reasoning_tokens", "models_used")


def enabled(crew) -> bool:
    return any(getattr(crew, key, False) for key in ("long_run", "autonomous_web", "gates_required"))


def run_deadline(crew) -> float | None:
    """Restore only unspent active seconds. Time away from the app is free."""
    if not crew.max_run_seconds:
        return None
    return time.monotonic() + getattr(crew, "_resume_remaining_seconds", crew.max_run_seconds)


def _time_receipt(crew) -> dict:
    limit = getattr(crew, "max_run_seconds", 0)
    if not limit:
        return {}
    deadline = getattr(crew, "_run_deadline", None)
    # retry_from may checkpoint a restored crew before its clock restarts.
    remaining = (getattr(crew, "_resume_remaining_seconds", limit) if deadline is None
                 else max(0.0, min(limit, deadline - time.monotonic())))
    return {"remaining_run_seconds": remaining}


def _needs_review(ctx: dict) -> bool:
    # Structural validation can pass while the evidence still has known gaps.
    return (ctx.get("validation_passed") is False
            or (ctx.get("readiness") or {}).get("state") == "needs_review")


def save_usage(crew) -> None:
    if enabled(crew):
        # Caller holds the crew lock; a late response cannot overwrite a newer count.
        record = {key: getattr(crew, key) for key in USAGE}
        record.update(_time_receipt(crew))
        if getattr(crew, "production_budget", None) is not None:
            record["production_budget"] = crew.production_budget.snapshot()
        crew._write("context/usage_checkpoint.json", json.dumps(
            record, ensure_ascii=False, indent=2))


def read_json(base: Path, name: str) -> dict:
    p = WS._jail(name, base=base)
    with p.open("rb") as f:
        raw = f.read(MAX_STATE_BYTES + 1)
    if len(raw) > MAX_STATE_BYTES:
        raise ValueError(f"Saved state is too large: {name}")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid saved state: {name}")
    return data


def checkpoint(crew, ctx: dict, *, _write=None, **progress) -> None:
    if not enabled(crew):
        return
    workspace_id = getattr(crew, "_checkpoint_workspace_id", "")
    if workspace_id:
        if RS.workspace_identity(crew.workspace_base) != workspace_id:
            raise PermissionError("Workspace identity changed. Reopen the original workspace.")
    elif getattr(crew, "workspace_base", None):
        workspace_id = RS.initialize_workspace_identity(crew.workspace_base)
        crew._checkpoint_workspace_id = workspace_id
    current = dict(getattr(crew, "_progress", {}))
    current.update(progress)
    crew._progress = current
    record = {
        "schema": SCHEMA,
        "workflow_version": PROTOCOL.WORKFLOW_VERSION,
        "status": ("needs_review" if current.get("phase") == "complete" and _needs_review(ctx)
                   else "complete" if current.get("phase") == "complete"
                   else "awaiting_approval" if current.get("pending_gates") and getattr(crew, "gates_required", False)
                   else "paused"),
        "workspace_root": str(crew.workspace_base),
        "workspace_id": workspace_id,
        "options": {key: getattr(crew, key) for key in OPTIONS},
        "research_cutoff": getattr(crew, "research_cutoff", None),
        "state": {key: getattr(crew, key) for key in STATE},
        "context": ctx, "progress": current,
        "article_quality": getattr(crew, "article_quality", False),
        "editorial_profile": getattr(crew, "editorial_profile", "default"),
        "retention": getattr(crew, "retention", "minimal"),
        "requested_article_words": getattr(crew, "requested_article_words", crew.article_words),
        "autonomous_web": getattr(crew, "autonomous_web", False),
        "semi_autonomous": getattr(crew, "semi_autonomous", False),
        "gates_required": getattr(crew, "gates_required", False),
        "provider": crew.provider_config.public(),
        "revision_request": getattr(crew, "revision_request", {}),
        "article_audit": getattr(crew, "article_audit", None),
        "max_run_seconds": getattr(crew, "max_run_seconds", 0),
        **_time_receipt(crew),
        "max_requests": crew.max_requests,
        "production_budget": (crew.production_budget.snapshot()
                              if getattr(crew, "production_budget", None) is not None else None),
    }
    from .research_project import project_checkpoint
    typed=project_checkpoint(crew)
    if typed is not None:
        record['research_project']=typed
        if getattr(crew, "_excluded_grant_ids", ()):
            record["excluded_grant_ids"] = list(crew._excluded_grant_ids)
        record['research_project']['state_sha256']=PROTOCOL.digest(record['state'])
        record['research_project']['context_sha256']=PROTOCOL.digest(record['context'])
    write = _write or crew._write
    write("context/checkpoint.json", json.dumps(record, ensure_ascii=False, indent=2))
    # The GUI reads only this small marker, not a potentially 32 MB source record.
    write("context/resume.json", json.dumps({
        "schema": SCHEMA, "status": record["status"],
        "workspace_id": record.get("workspace_id", ""),
        "workspace_root": record["workspace_root"],
        "workflow_version": PROTOCOL.WORKFLOW_VERSION,
        "question": crew.question, "task_kind": crew.task_kind,
        "semi_autonomous": record["semi_autonomous"], "gates_required": record["gates_required"],
        "progress": current, "calls": crew.calls,
        "run_experiments": crew.run_experiments,
        "max_requests": crew.max_requests,
        # Session allowance is not the immutable, run-wide request limit.
        # Keep the GUI marker small; full receipts stay in the checkpoints.
        "production_budget": ({k: record["production_budget"][k] for k in ("requests", "max_requests")}
                              if record["production_budget"] is not None else None),
        "power_step_timeout": crew.power_step_timeout,
    }, ensure_ascii=False, indent=2))


def final_review_only(record) -> bool:
    """Recognize only a saved, pending human decision with no revision to run."""
    if not isinstance(record, dict):
        return False
    progress = record.get("progress")
    return (record.get("status") == "awaiting_approval" and record.get("gates_required") is True
            and isinstance(progress, dict) and progress.get("phase") == "final_gate"
            and progress.get("pending_gates") == ["quality"] and not progress.get("revision_pending"))


def resume(run_dir: str | Path, api_key: str, *, allow_run: bool = False,
           should_stop=None, log=None, gate=None, max_requests: int = 0,
           power_step_timeout: int = 900, allow_completed: bool = False,
           semi_autonomous: bool = False, expected_workspace_id: str = "", review_only: bool = False):
    """Rehydrate only known data fields. Execution permission is NEVER restored.

    max_requests is a fresh session allowance; total call/token counters survive.
    Validate the frozen inputs before changing anything in the existing run.
    """
    return _rehydrate(run_dir, api_key, replacement=None, allow_run=allow_run, should_stop=should_stop,
                      log=log, gate=gate, max_requests=max_requests, power_step_timeout=power_step_timeout,
                      allow_completed=allow_completed, semi_autonomous=semi_autonomous,
                      expected_workspace_id=expected_workspace_id, review_only=review_only)


def _rehydrate(run_dir, api_key, *, replacement, allow_run=False, should_stop=None, log=None, gate=None,
               max_requests=0, power_step_timeout=900, allow_completed=False, semi_autonomous=False,
               expected_workspace_id="", review_only=False):
    from .crew import Crew
    from . import crew_protocol as PROTOCOL

    base = Path(run_dir).resolve()
    record = read_json(base, "context/checkpoint.json")
    if record.get("workflow_version") != PROTOCOL.WORKFLOW_VERSION:
        raise ValueError("This checkpoint uses an older research workflow. Keep the draft and start a new run.")
    review_retry = ((record.get("progress") or {}).get("phase") == "complete"
                    and _needs_review(record.get("context") or {})
                    and bool((record.get("state") or {}).get("report")))
    if record.get("schema") != SCHEMA or (record.get("status") == "complete" and not review_retry and not allow_completed):
        raise ValueError("This run has no resumable checkpoint (or is already complete).")
    if review_retry:
        record["status"] = "needs_review"
    options, state = record.get("options"), record.get("state")
    if not isinstance(options, dict) or not isinstance(state, dict):
        raise ValueError("Incomplete checkpoint; start a new run instead.")
    if not all(key in options for key in OPTIONS) or not all(key in state for key in STATE):
        raise ValueError("Checkpoint is missing required fields.")
    from . import providers
    saved_provider = record.get("provider")
    if review_only:
        if not final_review_only(record):
            raise ValueError("The saved review step changed. Refresh Saved runs.")
        from .research_project import unlinked
        draft = state.get("report")
        if (not isinstance(draft, str) or not draft.strip()
                or unlinked(base, "08_report.md").read_bytes() != draft.encode("utf-8")):
            raise ValueError("The saved draft is missing or has changed. Reopen it before reviewing.")
        # Use only the public receipt. Do not open the credential store for a local decision.
        provider = providers.review_config(saved_provider)
        api_key, allow_run = "", False
    else:
        provider = providers.current_config()
    if saved_provider is None:
        if provider.kind != "openrouter":
            raise ValueError("This older checkpoint uses OpenRouter. Select OpenRouter before resuming.")
    elif (saved_provider.get("kind"), saved_provider.get("endpoint"), saved_provider.get("profile_id")) != (
            provider.kind, provider.endpoint, provider.profile_id):
        raise ValueError("Select this run's original provider profile and endpoint before resuming.")
    workspace = Path(record["workspace_root"]).resolve()
    if not workspace.is_dir():
        raise FileNotFoundError("The original workspace is unavailable; restore it before resuming.")
    saved_id = record.get("workspace_id")
    if not saved_id:
        raise PermissionError("This legacy checkpoint has no workspace_id; open read-only until reconciled.")
    if ((expected_workspace_id and saved_id != expected_workspace_id)
            or RS.workspace_identity(workspace) != saved_id):
        raise PermissionError("Checkpoint belongs to another workspace; open read-only or restore as a new run.")
    from .research_project import validate_project_resume
    typed=validate_project_resume(base,record)
    if typed is not None:
        binding=record['research_project']
        if binding.get('state_sha256')!=PROTOCOL.digest(state) or binding.get('context_sha256')!=PROTOCOL.digest(record.get('context')):
            raise ValueError('Typed research state/context changed')
    for item in state["local_inputs"]:
        p = WS._jail(item["snapshot"], base=base)
        with p.open("rb") as f:
            data = f.read(WS.MAX_READ_BYTES + 1)
        if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Input snapshot changed: {item['snapshot']}. Start a new run.")
    kwargs = {key: options[key] for key in OPTIONS}
    retired_models = []
    if not review_only and provider.kind == "openrouter" and isinstance(kwargs.get("role_models"), dict):
        from .model_catalog import available_role_plan
        saved_plan = kwargs["role_models"]
        kwargs["role_models"] = available_role_plan(saved_plan)
        retired_models = sorted({mid for role, models in saved_plan.items() for mid in models
                                 if mid not in kwargs["role_models"].get(role, [])})
    if typed is not None:
        kwargs.update(project_file=typed['project_file'],research_mode=typed['mode'])
        if typed['mode']!='new_experiment': allow_run=False
    kwargs["power_step_timeout"] = power_step_timeout
    kwargs["article_quality"] = bool(record.get("article_quality", False))
    # Optional so checkpoints from before editorial profiles remain readable.
    kwargs["editorial_profile"] = record.get("editorial_profile", "default")
    # A checkpoint alone must never switch on raw prompt logging.
    from . import privacy_retention as PR
    if record.get("retention") == "full_log" and PR.retention_for(base).raw_prompt_allowed:
        kwargs["retention"] = "full_log"
    kwargs["article_words"] = record.get("requested_article_words", kwargs["article_words"])
    kwargs["autonomous_web"] = bool(record.get("autonomous_web", False))
    # A current preference can add human review, but cannot remove a saved
    # requirement or silently approve an unanswered gate.
    kwargs["semi_autonomous"] = bool(record.get("semi_autonomous", False) or semi_autonomous)
    kwargs["research_cutoff"] = record.get("research_cutoff")
    kwargs["max_run_seconds"] = int(record.get("max_run_seconds", 0))
    from .run_budget import restore_limits
    usage = (read_json(base, "context/usage_checkpoint.json")
             if WS._jail("context/usage_checkpoint.json", base=base).is_file() else None)
    budget, remaining = restore_limits(record, usage)
    if budget is not None:
        kwargs["production_budget"] = budget
    crew = Crew(api_key=api_key, out_dir=base, workspace_base=workspace,
                allow_run=allow_run, should_stop=should_stop, log=log, gate=gate,
                max_requests=max_requests, review_provider=provider if review_only else None,
                initialize_run_metadata=not review_only, **kwargs)
    crew._checkpoint_workspace_id = saved_id
    crew._resume_remaining_seconds = remaining
    crew.gates_required = crew.gates_required or bool(record.get("gates_required", False))
    if saved_provider and provider.kind == "custom":
        from dataclasses import replace
        crew.provider_config = replace(provider, model=saved_provider["model"],
            models={row["id"]: providers.model_record(row) for row in saved_provider["models"].values()},
            token_parameter=saved_provider["token_parameter"])
    for key in STATE:
        if key == "papers":
            from . import crew_tools as T
            setattr(crew, key, [T.normalize_paper(p) for p in state[key]])
        else:
            setattr(crew, key, state[key])
    # Preserve the copied receipt until the first new save, then publish under
    # the branch identity, never under the source run's history key.
    if record.get("branch_id") == base.name and base.name.startswith("branch-"):
        crew.run_id = base.name
    if usage:
        for key in USAGE:
            if key in usage:
                setattr(crew, key, usage[key])
    crew.revision_request = record.get("revision_request") or {}
    if typed is not None:
        crew.research_project=typed['project']; crew.material_inventory=typed['inventory']
        crew._excluded_grant_ids = tuple(record.get("excluded_grant_ids", []))
        crew.results_registry=typed['registry']; crew.research_approval=typed['approval']
        crew._research_original_grants=typed['sharing']
        crew.research_grants=typed.get('generated_sharing',typed['sharing'])
        if 'venue' in typed:crew.venue_profile=typed['venue']
        if 'manuscript_contract' in typed:crew.manuscript_contract=typed['manuscript_contract']
        from . import crew_research
        crew_research.refresh(crew)
    crew.article_audit = record.get("article_audit")
    crew.research_protocol = (record.get("context") or {}).get("research_protocol")
    crew._resume_checkpoint = record
    crew._progress = record.get("progress") or {}
    if replacement is not None:
        # Starting a new confirmed attempt replaces the old scope. Ordinary
        # Resume must always apply the saved guard, even after sharing changes.
        from .selective_rerun import bind_retry_guard, verify_retry
        verify_retry(replacement)
        crew._check_stop()
        guard_record = {**record, "progress": {"retry_from": replacement.node,
                                               "selective_retry": replacement.receipt()}}
        bind_retry_guard(crew, guard_record, typed)
    elif crew._progress.get("selective_retry") and not review_only:
        from .selective_rerun import bind_retry_guard
        bind_retry_guard(crew, record, typed)
    crew._log("resume", "Resumed saved research state", ok=True,
              note="Completed nodes and writing parts reused; execution requires current permission.")
    if retired_models:
        crew._log("resume", "Removed unavailable models from saved roles", ok=True,
                  note=", ".join(retired_models))
    return crew


def _publish_retry_file(staged: Path, target: Path) -> None:
    """Publish without replacing a file another application may have created."""
    if os.name == "nt":
        staged.rename(target)
    else:
        os.link(staged, target)
        staged.unlink()


def retry_from(run_dir: str | Path, node_name: str, api_key: str, *, retry_plan=None, **resume_kwargs):
    """Explicitly retry design or execution, preserving discovery and prior evidence.

    Only incomplete current-workflow runs with valid per-node receipts are
    supported. This never restores execution permission: resume's current
    allow_run argument applies. All invalidated artifacts are archived before
    their active copies and checkpoints are replaced.
    """
    from . import crew_graph as G

    if node_name not in {"design", "experiment", "writer", "reviewer"}:
        raise ValueError("Retry supports design, experiment, writer or reviewer")
    base = Path(run_dir).resolve()
    if retry_plan is not None:
        from .selective_rerun import verify_retry
        if base != retry_plan.run_dir or node_name != retry_plan.node or resume_kwargs.get("review_only"):
            raise ValueError("Wrong attempt for this rerun confirmation.")
        verify_retry(retry_plan)
        resume_kwargs["allow_run"] = False
    original = read_json(base, "context/checkpoint.json")
    options = original.get("options") or {}
    nodes = G.nodes_for_kind(options.get("task_kind", "research"),
                            allow_code=bool(options.get("run_experiments", False)),
                            research_mode=(original.get('research_project') or {}).get('mode'),
                            autonomous=bool(original.get("autonomous_web", False)))
    layers = G._layers(nodes)
    names = {node.name for node in nodes}
    if node_name not in names:
        raise ValueError(f"Retry node {node_name} is unavailable in this run")
    progress = original.get("progress") or {}
    signature = PROTOCOL.digest([(node.name, node.deps) for node in nodes])
    if progress.get("graph_signature") != signature:
        raise ValueError("Saved DAG differs from this workflow; start a new run")
    completed = set(progress.get("completed_nodes") or [])
    if not completed <= names:
        raise ValueError("Checkpoint contains unknown completed nodes")
    affected = {node_name}
    for layer in layers:
        for node in layer:
            if any(dep in affected for dep in node.deps):
                affected.add(node.name)
    retained = completed - affected
    receipts = (original.get("context") or {}).get("node_receipts") or {}
    context = {"question": options.get("question", "")}
    retained_receipts = {}
    for layer in layers:
        for node in layer:
            if node.name not in retained:
                continue
            receipt = receipts.get(node.name) or {}
            output = receipt.get("output")
            if (receipt.get("state") != "complete" or not isinstance(output, dict)
                    or receipt.get("workflow_version") != PROTOCOL.WORKFLOW_VERSION
                    or receipt.get("output_sha256") != PROTOCOL.digest(output)
                    or any(dep not in retained for dep in node.deps)):
                raise ValueError(f"Cannot retain invalid or incomplete receipt: {node.name}")
            context.update(copy.deepcopy(output))
            retained_receipts[node.name] = copy.deepcopy(receipt)
    if any(dep not in retained for node in nodes if node.name == node_name for dep in node.deps):
        raise ValueError("Retry requires completed predecessor nodes")
    context["node_receipts"] = retained_receipts
    if (original.get("context") or {}).get("human_decisions"):
        context["human_decisions"] = copy.deepcopy(original["context"]["human_decisions"])
    if options.get("chat_context"):
        context["has_chat_context"] = True
    # Rehydration validates schema, workflow, input bytes and current permissions
    # before the archive or any active artifact is changed.
    crew = _rehydrate(base, api_key, replacement=retry_plan,
                      allow_completed=node_name in {"writer", "reviewer"}, **resume_kwargs)
    if not enabled(crew):
        raise ValueError("Retry requires a checkpointed long run")
    report_bytes = None
    if node_name == "reviewer":
        if (base / "08_report.md").is_symlink():
            raise ValueError("Review retry cannot retain a linked article")
        report_path = WS._jail("08_report.md", base=base)
        report_bytes = report_path.read_bytes()
        if not crew.report or WS.read_text("08_report.md", base=base) != crew.report:
            raise ValueError("Current report differs from its checkpoint; preserve it and reconcile before review retry")
        context["report"] = crew.report

    def invalidated_artifact(relative):
        if node_name!='reviewer' and relative in {'research/contributions.json','research/manuscript_contract.json'}:
            return True
        if relative in ATTEMPT_FILES:
            return True
        if node_name == "reviewer":
            return (relative == "context/revision_checkpoint.json" or relative.startswith("context/revisions/")
                    or relative in {"08g_article_review.json", "08d_article_audit.json", "08d_claim_assignment.json",
                        "08f_validation.json", "08e_revision_summary.json", "08_revision_draft.md"})
        if relative.startswith("context/"):
            return relative in {"context/writing_checkpoint.json", "context/revision_checkpoint.json",
                                "context/research.json", "context/coverage.json", "context/article_ledger.md",
                                "context/writing_evidence.json"} \
                or relative.startswith(("context/drafts/", "context/revisions/",
                                        "context/section_cleanup/", "context/section_rejected/",
                                        "context/article_audits/"))
        if "/" in relative:
            return False
        if node_name == "writer":
            return relative.startswith("08") or relative == "07_review.md"
        if relative.startswith(("04", "05", "06", "08", "figure.", "stats.")):
            return True
        if relative in {"07_review.md", "execution_manifest.json"}:
            return True
        if "design" in affected and (relative.startswith(("03a", "03b")) or relative in {
                "research_protocol.json", "roadmap.json", "03_proposal.md"}):
            return True
        return "idea" in affected and relative == "ideas.md"

    files = []
    for path in sorted(base.rglob("*")):
        relative = path.relative_to(base).as_posix()
        if not path.is_file() or not invalidated_artifact(relative):
            continue
        if path.is_symlink() or WS._jail(relative, base=base) != path.absolute():
            raise ValueError(f"Retry cannot archive linked artifacts: {relative}")
        files.append((relative, path))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid4().hex[:8]
    archive_rel = f"context/retries/{stamp}"
    archive = WS._jail(archive_rel, base=base)
    archive.mkdir(parents=True, exist_ok=False)
    archived = []
    for relative, source in files:
        data = source.read_bytes()
        target = WS._jail(relative, base=archive)
        WS.atomic_write(target, data)
        archived.append({"path": relative, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    if report_bytes is not None:
        WS.atomic_write(archive / "08_report.md", report_bytes)
        archived.append({"path":"08_report.md", "bytes":len(report_bytes),
                         "sha256":hashlib.sha256(report_bytes).hexdigest(), "retained_active":True})
    manifest = {"schema": 1, "created_utc": datetime.now(timezone.utc).isoformat(), "retry_from": node_name,
                "invalidated_nodes": sorted(affected), "retained_nodes": sorted(retained),
                "prior_experiment_workdir": crew.experiment_workdir, "files": archived,
                "status": "prepared", "scope": "Prior attempt artifacts; not the active retry results."}
    if node_name == "reviewer":
        manifest["prior_revision_rounds"] = int(progress.get("prior_revision_rounds",0))+int(progress.get("revise_rounds",0))
        manifest["base_report_sha256"] = PROTOCOL.digest(crew.report)
    WS.atomic_write(archive / "manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
    # Preflight is read-only. In particular, an external edit detected here
    # must never be "rolled back" from the older archived copy.
    expected = {item["path"]: item["sha256"] for item in archived}
    for relative, path in files:
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected[relative]:
            raise ValueError(f"Artifact changed while preparing retry: {relative}")
    if retry_plan is not None:
        verify_retry(retry_plan)
        crew._check_stop()

    withdrawn = {}
    published = {}

    def publish(relative, text):
        target = WS._jail(relative, base=base)
        data = text.encode("utf-8")
        staged = archive / f".new-{len(published)}"
        WS.atomic_write(staged, data)
        _publish_retry_file(staged, target)
        published[target] = data

    try:
        # Move first, then verify the exact file we removed. A concurrent edit
        # between preflight and removal is recoverable even if its bytes changed.
        for index, (relative, path) in enumerate(files):
            staged = archive / f".prior-{index}"
            path.rename(staged)
            withdrawn[path] = staged
            if staged.is_symlink() or hashlib.sha256(staged.read_bytes()).hexdigest() != expected[relative]:
                raise ValueError(f"Artifact changed while preparing retry: {relative}")
        if report_bytes is not None and WS._jail("08_report.md", base=base).read_bytes() != report_bytes:
            raise ValueError("Current article changed while preparing the review cycle")
        if node_name != "reviewer":
            crew.report = ""
        if node_name not in {"writer", "reviewer"}:
            crew.code, crew.results, crew.analysis = "", {}, ""
            crew.experiment_workdir = ""
        crew.review, crew.reviewer_feedback = "", ""
        crew.revision_request, crew.article_audit, crew.validation = {}, None, {}
        crew.warnings, crew.cjk_found = [], False
        crew.research_protocol = context.get("research_protocol")
        if "design" in affected:
            crew.proposal = ""
        else:
            crew.proposal = G.spec_text(context.get("roadmap") or {})
            method_review = (crew.research_protocol or {}).get("method_review")
            if node_name in {"writer", "reviewer"}:
                crew.review = context.get("result_review") or ""
            elif method_review:
                crew.review = json.dumps(method_review, ensure_ascii=False)
                publish("07_review.md", crew.review)
        if "idea" in affected:
            crew.ideas = ""
        completed_layer = -1
        for index, layer in enumerate(layers):
            if not all(node.name in retained for node in layer):
                break
            completed_layer = index
        crew._progress = {}
        cycle = {}
        if node_name == "reviewer":
            cycle = {"review_cycle":int(progress.get("review_cycle",0))+1,
                     "prior_revision_rounds":int(progress.get("prior_revision_rounds",0))+int(progress.get("revise_rounds",0)),
                     "base_report_sha256":PROTOCOL.digest(crew.report),
                     "prior_review_archive":archive_rel}
        if retry_plan is not None:
            cycle["selective_retry"] = retry_plan.receipt()
        checkpoint(crew, context, _write=publish, completed_layer=completed_layer, phase="layers", pending_gates=[],
                   completed_nodes=sorted(retained), graph_signature=signature, retry_from=node_name,
                   retry_archive=archive_rel, revise_rounds=0, revision_pending="", **cycle)
        manifest["status"] = "committed"
        WS.atomic_write(archive / "manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
    except Exception:
        for path, data in published.items():
            if not path.is_symlink() and path.is_file() and path.read_bytes() == data:
                path.unlink()
        for path, staged in withdrawn.items():
            try:
                _publish_retry_file(staged, path)
            except FileExistsError:
                # Preserve both the newer edit and the withdrawn file in this
                # uncommitted archive. Keep restoring the other originals.
                continue
        raise
    for staged in withdrawn.values():
        try:
            staged.unlink()
        except OSError:
            # A locked staging copy in the archive cannot undo the commit.
            continue
    crew._resume_checkpoint = read_json(base, "context/checkpoint.json")
    crew._graph_context = context
    crew.retry_archive = str(archive)
    crew._log("retry", f"Retrying from {node_name}", ok=True,
              note=f"Retained {len(retained)} completed nodes; previous artifacts archived.")
    return crew
