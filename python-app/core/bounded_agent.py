"""R5: Bounded Autonomous Research Agent pilot controller (Plan -> Run -> Observe -> Recover -> Review).

Pure Python (no Qt, HTTP adapters, or benchmark imports).
Pilot defaults (per R5 roadmap):
- max_sources = 10 (no outside web search enabled in pilot)
- max_requests = 20 (including retries)
- max_tokens = required explicit positive cap
- max_seconds = 1800 (30 minutes)
- max_revision_rounds = 2
- max_retries_per_step = 1

Safety invariants:
- No step executes until the user approves the explicit Plan.
- Before every step/dispatch, re-verifies source content hashes, sharing consent,
  request/token/time budget, and stop flag.
- If a prior step ended with an ambiguous dispatch (e.g. network drop/timeout where
  server completion is unknown), recovery refuses blind duplicate dispatch and pauses
  for human decision.
- Downloaded or local source text can never escalate permissions, add tools, or expand
  the allowed source set.
- Delivers output into a separate draft artifact, never overwriting the main manuscript.
"""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from . import workspace as WS
from .research_project import json_bytes, read_bytes, read_record, relative_path, sha, unlinked
from .run_budget import RunBudget

AGENT_STATE_FILE = ".labs-bounded-agent.json"
AGENT_SCHEMA = 1
ALLOWED_MODES = ("manual", "assisted", "semi_autonomous", "bounded_autonomous")
ALLOWED_TOOLS = ("read_approved_sources", "build_evidence_matrix", "draft_section", "check_locally")


@dataclass(frozen=True)
class AgentLimits:
    max_sources: int = 10
    max_requests: int = 20
    max_tokens: int = 100000
    max_seconds: int = 1800
    max_revision_rounds: int = 2
    max_retries_per_step: int = 1

    def __post_init__(self):
        if type(self.max_sources) is not int or not 1 <= self.max_sources <= 10:
            raise ValueError("Pilot max_sources must be an integer in 1..10")
        if type(self.max_requests) is not int or not 1 <= self.max_requests <= 20:
            raise ValueError("Pilot max_requests must be an integer in 1..20")
        if type(self.max_tokens) is not int or self.max_tokens <= 0:
            raise ValueError("An explicit positive max_tokens cap is required before running")
        if type(self.max_seconds) is not int or not 1 <= self.max_seconds <= 1800:
            raise ValueError("Pilot max_seconds must be an integer in 1..1800")
        if type(self.max_revision_rounds) is not int or not 0 <= self.max_revision_rounds <= 2:
            raise ValueError("Pilot max_revision_rounds must be in 0..2")
        if type(self.max_retries_per_step) is not int or not 0 <= self.max_retries_per_step <= 1:
            raise ValueError("Pilot max_retries_per_step must be 0 or 1")

    def to_dict(self) -> dict:
        return {
            "max_sources": self.max_sources,
            "max_requests": self.max_requests,
            "max_tokens": self.max_tokens,
            "max_seconds": self.max_seconds,
            "max_revision_rounds": self.max_revision_rounds,
            "max_retries_per_step": self.max_retries_per_step,
        }


@dataclass(frozen=True)
class AgentStepSpec:
    step_id: str
    title: str
    tool: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    done_criteria: str
    stop_conditions: tuple[str, ...]

    def __post_init__(self):
        if self.tool not in ALLOWED_TOOLS:
            raise ValueError(f"Tool {self.tool!r} is not permitted in R5 pilot (allowed: {ALLOWED_TOOLS})")

    def to_dict(self) -> dict:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "tool": self.tool,
            "inputs": list(self.inputs),
            "outputs": list(self.outputs),
            "done_criteria": self.done_criteria,
            "stop_conditions": list(self.stop_conditions),
        }


def build_pilot_plan(
    goal: str,
    source_hashes: dict[str, str],
    *,
    limits: AgentLimits,
    mode: str = "bounded_autonomous",
    workspace_id: str = "",
    recipient: str = "",
    model: str = "",
    project: dict | None = None,
) -> dict:
    """Create a reviewable pilot plan for synthesizing approved sources into Related Work."""
    if mode not in ALLOWED_MODES:
        raise ValueError(f"Unknown agent mode: {mode!r}")
    if not isinstance(goal, str) or len(goal.strip()) < 8:
        raise ValueError("Agent goal must be at least 8 characters")
    if not source_hashes or len(source_hashes) > limits.max_sources:
        raise ValueError(f"Pilot requires 1..{limits.max_sources} approved sources")

    if (any(not isinstance(key, str) or not key.strip() or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest) for key, digest in source_hashes.items())
            or len(set(source_hashes.values())) != len(source_hashes)):
        raise ValueError("Choose distinct, versioned pilot sources.")
    if (recipient not in ("", "openrouter") or bool(recipient) != bool(model)
            or (model and (not model.endswith(":free") or not workspace_id))):
        raise ValueError("Only a local plan or a workspace-bound free OpenRouter plan is supported.")
    source_ids = tuple(sorted(source_hashes, key=lambda name: (len(name.split(":")[0]), name)))
    steps = (
        AgentStepSpec(
            step_id="extract_findings",
            title="Extract claims and results from approved sources",
            tool="read_approved_sources",
            inputs=source_ids,
            outputs=("extracted_findings.json",),
            done_criteria="Each approved source has structured findings bound to its SHA-256.",
            stop_conditions=("source_changed", "consent_revoked", "budget_exhausted", "user_stop"),
        ),
        AgentStepSpec(
            step_id="build_matrix",
            title="Build agreement and contradiction evidence table",
            tool="build_evidence_matrix",
            inputs=("extracted_findings.json",),
            outputs=("evidence_matrix.json",),
            done_criteria="Agreements, contradictions and open questions are tabulated with source IDs.",
            stop_conditions=("source_changed", "consent_revoked", "budget_exhausted", "user_stop"),
        ),
        AgentStepSpec(
            step_id="draft_related_work",
            title="Draft separate Related Work section for review",
            tool="draft_section",
            inputs=("evidence_matrix.json",),
            outputs=("draft_related_work.md",),
            done_criteria="Separate draft file written without modifying the main manuscript.",
            stop_conditions=("source_changed", "consent_revoked", "budget_exhausted", "user_stop"),
        ),
        AgentStepSpec(
            step_id="local_check",
            title="Run local citation and unit verification",
            tool="check_locally",
            inputs=("draft_related_work.md",),
            outputs=("review_summary.json",),
            done_criteria="Local check completes and pauses at Review for human import decision.",
            stop_conditions=("source_changed", "user_stop"),
        ),
    )
    plan = {
        "schema": AGENT_SCHEMA,
        "plan_id": "plan-" + uuid4().hex[:12],
        "mode": mode,
        "goal": goal.strip(),
        "outside_web_search": False,
        "workspace_id": workspace_id,
        "recipient": recipient,
        "model": model,
        "source_hashes": {k: source_hashes[k] for k in source_ids},
        "limits": limits.to_dict(),
        "steps": [s.to_dict() for s in steps],
        "approved": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    # Standalone and earlier pilots have no project. Keep their approved plan hash unchanged.
    if project is not None:
        if (not isinstance(project, dict) or set(project) != {"path", "sha256"}
                or not re.fullmatch(r"[0-9a-f]{64}", project["sha256"])):
            raise ValueError("Invalid pilot project.")
        relative_path(project["path"])
        plan["project"] = dict(project)
    plan["plan_sha256"] = sha({k: v for k, v in plan.items() if k not in ("approved", "plan_sha256")})
    return plan


def validate_plan(plan: dict):
    """Accept only the fixed tools, step order, output paths and no-search contract."""
    if (not isinstance(plan, dict) or not re.fullmatch(r"plan-[0-9a-f]{12}", plan.get("plan_id", ""))
            or type(plan.get("approved")) is not bool or not isinstance(plan.get("created_at"), str)):
        raise ValueError("Invalid pilot plan.")
    expected = build_pilot_plan(
        plan["goal"], plan["source_hashes"], limits=AgentLimits(**plan["limits"]), mode=plan["mode"],
        workspace_id=plan.get("workspace_id", ""), recipient=plan.get("recipient", ""), model=plan.get("model", ""),
        project=plan.get("project"),
    )
    for key in ("plan_id", "created_at", "approved"):
        expected[key] = plan[key]
    expected["plan_sha256"] = sha({k: v for k, v in expected.items() if k not in ("approved", "plan_sha256")})
    if expected != plan:
        raise ValueError("The plan or its permitted steps changed. Build a new plan.")


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _amount(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid usage counter in pilot.")
    return value


class BoundedAgentRunner:
    """Durable, serial Plan → Run → Review controller shared by local and AI pilots."""

    def __init__(self, work_dir, plan, *, clock: Callable[[], float] = time.monotonic,
                 stop_flag=None, check_consent=None, read_source_hashes=None):
        validate_plan(plan)
        self._dir = Path(work_dir).expanduser().absolute()
        self._clock = clock
        self._stop_flag = stop_flag if stop_flag is not None else {}
        self._check_consent = check_consent or (lambda: True)
        hashes = deepcopy(plan["source_hashes"])
        self._read_source_hashes = read_source_hashes or (lambda: hashes)
        self._snapshot = None
        self._state = self._load_or_init(deepcopy(plan))
        self._started = None
        self._base_elapsed = 0.0
        self._observe = None

    def _state_path(self):
        return unlinked(self._dir, AGENT_STATE_FILE)

    @property
    def state(self):
        return deepcopy(self._state)

    def _load_or_init(self, plan):
        path = self._state_path()
        if not path.is_file():
            plan["approved"] = False
            state = {
                "schema": AGENT_SCHEMA, "plan": plan, "status": "awaiting_plan_approval", "stop_reason": "",
                "completed_steps": [], "step_outputs": {}, "step_retries": {}, "active_step": "",
                "ambiguous_step": "", "pending_dispatch": "", "requests_used": 0, "tokens_used": 0,
                "elapsed_seconds": 0.0, "open_questions": [], "draft_rel_path": "", "artifacts": {},
                "merged_into_main": False, "decisions": [], "revision_rounds": 0,
            }
            self._save(state)
            return state
        self._snapshot = read_record(path)
        saved = json_bytes(self._snapshot)
        if (not isinstance(saved, dict) or saved.get("schema") != AGENT_SCHEMA
                or saved.pop("state_sha256", None) != sha(saved)):
            raise ValueError("Pilot state changed or predates safe recovery. Keep its draft and create a new plan.")
        validate_plan(saved["plan"])
        if saved["plan"]["plan_sha256"] != plan["plan_sha256"]:
            raise ValueError("A different plan is already saved in this directory.")
        if saved["plan"]["approved"] != any(
                d.get("action") == "approve_plan" and d.get("plan_sha256") == plan["plan_sha256"]
                and d.get("reviewer", "").strip() for d in saved["decisions"]):
            raise ValueError("The saved plan has no matching approval.")
        order = [s["step_id"] for s in plan["steps"]]
        done = saved["completed_steps"]
        if (done != order[:len(done)] or set(done) != set(saved["step_outputs"])
                or any(saved.get(k) and saved[k] not in order[len(done):len(done) + 1]
                       for k in ("active_step", "ambiguous_step"))):
            raise ValueError("Pilot steps no longer match the approved plan.")
        limits = plan["limits"]
        for name in ("requests_used", "tokens_used", "revision_rounds"):
            _amount(saved[name])
        if (not math.isfinite(saved["elapsed_seconds"]) or saved["elapsed_seconds"] < 0
                or saved["revision_rounds"] > limits["max_revision_rounds"]
                or any(name not in order or _amount(n) > limits["max_retries_per_step"]
                       for name, n in saved["step_retries"].items())):
            raise ValueError("Invalid pilot counters.")
        if saved.get("production_budget"):
            ledger = RunBudget.restore(saved["production_budget"], deadline=None)
            snap = ledger.snapshot()
            if (ledger.max_requests != limits["max_requests"] or ledger.max_tokens != limits["max_tokens"]
                    or snap["requests"] != saved["requests_used"]
                    or ledger.max_tokens - snap["remaining_tokens"] != saved["tokens_used"]):
                raise ValueError("Saved request receipts differ from this plan's limits or usage.")
        self._validate_artifacts(saved)
        if "pending_result" in saved:
            self._pending_step(saved)
        self._pause_interrupted(saved)
        return saved

    @staticmethod
    def _pause_interrupted(state):
        """Use the same conservative recovery after a write failure and a restart."""
        if state["status"] == "running":
            state.update(status="paused", stop_reason="interrupted")
            if state["pending_dispatch"]:
                state.update(ambiguous_step=state["active_step"], stop_reason="ambiguous_prior_dispatch")

    def _validate_artifacts(self, state):
        for rel, digest in state["artifacts"].items():
            if rel not in {s["outputs"][0] for s in state["plan"]["steps"]}:
                raise ValueError("Unexpected pilot artifact.")
            path = unlinked(self._dir, rel)
            if not path.is_file() or sha(read_record(path)) != digest:
                raise ValueError(f"Saved pilot output changed · {rel}. Keep the edited file and start a new plan.")

    def assert_current(self):
        path = self._state_path()
        if (read_record(path) if path.exists() else None) != self._snapshot:
            raise ValueError("Saved pilot changed in another window. Reopen it before continuing.")
        self._validate_artifacts(self._state)

    def _publish_output(self, rel, data):
        """Publish once, or verify the exact bytes left by an interrupted commit."""
        target = unlinked(self._dir, rel)
        if not target.exists():
            with tempfile.TemporaryDirectory(prefix=".ws-pilot-", dir=self._dir) as directory:
                staged = Path(directory) / rel
                WS.atomic_write(staged, data, base=self._dir)
                try:
                    if os.name == "nt":
                        staged.rename(target)
                    else:
                        os.link(staged, target)
                except FileExistsError:
                    pass  # A concurrent writer won. Check its output without replacing it.
        if read_record(unlinked(self._dir, rel)) != data:
            raise ValueError(f"File already exists · {rel}. Your edits were preserved.")

    def _save(self, state, *, artifact=None):
        """Publish the candidate in memory only after its checkpoint is durable."""
        data = json.dumps({**state, "state_sha256": sha(state)}, ensure_ascii=False,
                          allow_nan=False, indent=2).encode()
        if len(data) > 32 * 1024 * 1024:
            raise ValueError("Pilot state is too large.")
        path = self._state_path()
        self._dir.mkdir(parents=True, exist_ok=True)
        with WS.metadata_update(self._dir):
            if (read_record(path) if path.exists() else None) != self._snapshot:
                raise ValueError("Saved pilot changed in another window. Reopen it before continuing.")
            if artifact:
                self._validate_artifacts(self._state)
                self._publish_output(*artifact)
            WS.atomic_write(path, data, base=self._dir)
            self._snapshot = data
            self._state = state

    def approve_plan(self, *, reviewer):
        self.assert_current()
        if self._state["plan"]["approved"]:
            raise ValueError("This plan has already been approved.")
        if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 120:
            raise ValueError("Enter a name to approve the plan.")
        if self._read_source_hashes() != self._state["plan"]["source_hashes"]:
            raise ValueError("Source changed. Build a new plan before approval.")
        state = self.state
        state["plan"]["approved"] = True
        state.update(status="ready", stop_reason="")
        state["decisions"].append({"action": "approve_plan", "reviewer": reviewer.strip(),
                                   "plan_sha256": state["plan"]["plan_sha256"], "decided_at": _stamp()})
        self._save(state)
        return self.state

    def resolve_ambiguous_step(self, *, already_completed: bool, reviewer: str, output: dict | None = None):
        """A retry needs an attributable decision and uses the original retry allowance."""
        self.assert_current()
        sid = self._state["ambiguous_step"]
        if not sid:
            return self.state
        if type(already_completed) is not bool or not reviewer.strip() or len(reviewer) > 120:
            raise ValueError("Enter the name of the person who verified the previous request.")
        state = self.state
        if already_completed:
            if not isinstance(output, dict) or state["plan"].get("recipient"):
                raise ValueError("A verified output is required. The model pilot cannot invent a missing reply.")
            state["completed_steps"].append(sid)
            state["step_outputs"][sid] = deepcopy(output)
        elif not self._use_retry(state, sid):
            return self._halt(state, "retry_limit_reached")
        if state.get("production_budget"):
            ledger = RunBudget.restore(state["production_budget"], deadline=None)
            for row in ledger.snapshot()["receipts"]:
                if not row["settled"]:
                    ledger.settle(row["request_id"], None)
            state["production_budget"] = ledger.snapshot()
        state["decisions"].append({
            "action": "resolve_ambiguous_step", "step_id": sid, "already_completed": already_completed,
            "reviewer": reviewer.strip(), "decided_at": _stamp(), "request_id": state["pending_dispatch"],
        })
        state.update(ambiguous_step="", pending_dispatch="", active_step="", stop_reason="", status="ready")
        self._save(state)
        return self.state

    @staticmethod
    def _use_retry(state, sid):
        retries = state["step_retries"]
        if retries.get(sid, 0) >= state["plan"]["limits"]["max_retries_per_step"]:
            return False
        retries[sid] = retries.get(sid, 0) + 1
        return True

    def _tick(self, state):
        if self._started is not None:
            state["elapsed_seconds"] = self._base_elapsed + max(0.0, self._clock() - self._started)

    def _notify(self):
        if self._observe:
            self._observe({**self.state, "current_step": self._state["active_step"]})

    def _halt(self, state, reason, status="stopped"):
        self._tick(state)
        state.update(stop_reason=reason, status=status)
        self._save(state)
        self._notify()
        return self.state

    def _preflight(self, state, *, local=False):
        if not state["plan"]["approved"]:
            return "plan_not_approved"
        if state["ambiguous_step"]:
            return "ambiguous_prior_dispatch"
        if self._stop_flag.get("stop"):
            return "user_stopped"
        if self._stop_flag.get("pause"):
            return "user_paused"
        limits = state["plan"]["limits"]
        if state["elapsed_seconds"] >= limits["max_seconds"]:
            return "time_limit_reached"
        if not self._check_consent():
            return "consent_revoked"
        if self._read_source_hashes() != state["plan"]["source_hashes"]:
            return "source_changed"
        if not local and state["requests_used"] >= limits["max_requests"]:
            return "request_limit_reached"
        if not local and state["tokens_used"] >= limits["max_tokens"]:
            return "token_limit_reached"
        return ""

    def record_budget(self, ledger, request_id):
        """Persist the exact transport ledger before HTTP, at settlement and on cancellation."""
        limits = self._state["plan"]["limits"]
        if (not self._state["active_step"] or self._state["status"] != "running"
                or ledger.max_requests != limits["max_requests"] or ledger.max_tokens != limits["max_tokens"]):
            raise ValueError("No matching approved pilot budget.")
        state = self.state
        self._tick(state)
        snap = ledger.snapshot()
        state.update(production_budget=snap, requests_used=snap["requests"],
                     tokens_used=ledger.max_tokens - snap["remaining_tokens"],
                     pending_dispatch=request_id)
        self._save(state)
        self._notify()

    def record_revision(self, draft, findings):
        """Keep the previous candidate if a repair is interrupted."""
        if self._state["active_step"] != "draft_related_work":
            raise ValueError("Only the drafting step can revise a suggestion.")
        if self._state["revision_rounds"] >= self._state["plan"]["limits"]["max_revision_rounds"]:
            raise ValueError("The approved revision limit has been reached.")
        state = self.state
        state["revision_rounds"] += 1
        state.setdefault("prior_drafts", []).append(
            {"content": draft, "sha256": sha(draft.encode()), "checks": deepcopy(findings)})
        state["pending_dispatch"] = ""
        self._tick(state)
        self._save(state)
        self._notify()

    @staticmethod
    def _pending_step(state):
        steps = state["plan"]["steps"]
        index = len(state["completed_steps"])
        result = state["pending_result"]
        if (not state["plan"]["approved"] or index >= len(steps)
                or not isinstance(result, dict) or not isinstance(result.get("output"), dict)
                or not isinstance(result.get("open_questions"), list)
                or result.get("step_id") != steps[index]["step_id"]
                or state["active_step"] != result["step_id"] or state["ambiguous_step"]
                or state["pending_dispatch"] or state["status"] not in {"running", "paused"}
                or steps[index]["outputs"][0] in state["artifacts"]
                or ("draft_text" in result and (result["step_id"] != "draft_related_work"
                                                or not isinstance(result["draft_text"], str)))):
            raise ValueError("Pending pilot output does not match the approved step.")
        return steps[index]

    def _commit_step(self, state, step, res):
        """Journal the reply before publishing its output, without advancing the step."""
        output = deepcopy(res.get("output") or {})
        if not isinstance(output, dict):
            raise ValueError("Invalid step output.")
        result = {"step_id": step["step_id"], "output": output,
                  "open_questions": deepcopy(list(res.get("open_questions") or []))}
        if step["step_id"] == "draft_related_work" and isinstance(res.get("draft_text"), str):
            result["draft_text"] = res["draft_text"]
        state["pending_result"] = result
        self._save(state)
        self._finish_pending()

    def _finish_pending(self):
        """Replay only local publication. The executor must never be called for this result."""
        state = self.state
        step = self._pending_step(state)
        result = state.pop("pending_result")
        sid = step["step_id"]
        output = result["output"]
        rel = step["outputs"][0]
        if "draft_text" in result:
            data = result["draft_text"].encode("utf-8")
            state["draft_rel_path"] = rel
            artifact = (rel, data)
        elif rel.endswith(".json"):
            artifact = (rel, json.dumps(output, allow_nan=False, ensure_ascii=False, indent=2).encode("utf-8"))
        else:
            artifact = None
        if artifact:
            state["artifacts"][rel] = sha(artifact[1])
        state["completed_steps"].append(sid)
        state["step_outputs"][sid] = output
        state["open_questions"].extend(result["open_questions"])
        state["active_step"] = ""
        self._save(state, artifact=artifact)
        self._notify()

    def run(self, executor, *, on_observe=None, tracked=False):
        """Advance until the next decision. A tracked adapter persists real HTTP receipts."""
        self.assert_current()
        if self._state["status"] in {"awaiting_review", "stopped"}:
            return self.state
        self._observe = on_observe
        self._started = self._clock()
        self._base_elapsed = self._state["elapsed_seconds"]
        try:
            if "pending_result" in self._state:
                self._finish_pending()
            return self._advance(executor, tracked)
        finally:
            self._pause_interrupted(self._state)
            self._started = self._observe = None

    def _advance(self, executor, tracked):
        limits = self._state["plan"]["limits"]
        for step in self._state["plan"]["steps"]:
            sid = step["step_id"]
            if sid in self._state["completed_steps"]:
                continue
            while True:
                state = self.state
                self._tick(state)
                self.assert_current()
                reason = self._preflight(state, local=tracked and sid in {"extract_findings", "local_check"})
                if reason:
                    return self._halt(state, reason, "paused" if reason in {
                        "plan_not_approved", "user_stopped", "user_paused", "ambiguous_prior_dispatch",
                        "network_unavailable", "daily_quota_exhausted"} else "stopped")
                rel = step["outputs"][0]
                if unlinked(self._dir, rel).exists():
                    raise ValueError(f"File already exists · {rel}. Your edits were preserved.")
                state.update(status="running", stop_reason="", active_step=sid,
                             pending_dispatch="" if tracked else "unconfirmed")
                self._save(state)
                self._notify()
                try:
                    res = executor(deepcopy(step), deepcopy(state["step_outputs"]))
                except Exception:
                    state = self.state
                    if state["pending_dispatch"]:
                        state["ambiguous_step"] = sid
                        return self._halt(state, "ambiguous_prior_dispatch", "paused")
                    self._halt(state, "step_failed")
                    raise
                # A tracked executor may have persisted newer receipts or a revision.
                state = self.state
                self._tick(state)
                if not tracked:
                    state["requests_used"] += _amount(res.get("requests", 0))
                    state["tokens_used"] += _amount(res.get("tokens", 0))
                outcome = res.get("status")
                if outcome == "ambiguous_timeout" or res.get("ambiguous") is True:
                    state["ambiguous_step"] = sid
                    return self._halt(state, res.get("reason") or "ambiguous_prior_dispatch", "paused")
                state["pending_dispatch"] = ""
                if state["elapsed_seconds"] >= limits["max_seconds"]:
                    return self._halt(state, "time_limit_reached")
                if state["requests_used"] > limits["max_requests"]:
                    return self._halt(state, "request_limit_reached")
                if state["tokens_used"] > limits["max_tokens"]:
                    return self._halt(state, "token_limit_reached")
                if outcome == "ok":
                    self._commit_step(state, step, res)
                    break
                if outcome == "retryable_error":
                    if not self._use_retry(state, sid):
                        return self._halt(state, "retry_limit_reached")
                    self._save(state)
                    continue
                if outcome == "network_error":
                    return self._halt(state, "network_unavailable", "paused")
                if outcome in {"paused", "stopped"}:
                    if res.get("counts_as_retry") and not self._use_retry(state, sid):
                        return self._halt(state, "retry_limit_reached")
                    return self._halt(state, str(res.get("reason") or "step_failed"), outcome)
                return self._halt(state, "step_failed")
        return self._halt(self.state, "completed_for_review", "awaiting_review")
