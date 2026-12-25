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
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from uuid import uuid4

from . import workspace as WS
from .research_project import json_bytes, read_bytes, sha, unlinked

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
) -> dict:
    """Create a reviewable pilot plan for synthesizing approved sources into Related Work."""
    if mode not in ALLOWED_MODES:
        raise ValueError(f"Unknown agent mode: {mode!r}")
    if not isinstance(goal, str) or len(goal.strip()) < 8:
        raise ValueError("Agent goal must be at least 8 characters")
    if not source_hashes or len(source_hashes) > limits.max_sources:
        raise ValueError(f"Pilot requires 1..{limits.max_sources} approved sources")

    source_ids = tuple(sorted(source_hashes))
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
        "source_hashes": {k: source_hashes[k] for k in source_ids},
        "limits": limits.to_dict(),
        "steps": [s.to_dict() for s in steps],
        "approved": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    plan["plan_sha256"] = sha({k: v for k, v in plan.items() if k not in ("approved", "plan_sha256")})
    return plan


class BoundedAgentRunner:
    """Deterministic state-machine controller for the R5 bounded autonomous pilot."""

    def __init__(
        self,
        work_dir: str | Path,
        plan: dict,
        *,
        clock: Callable[[], float] = time.monotonic,
        stop_flag: dict | None = None,
        check_consent: Callable[[], bool] | None = None,
        read_source_hashes: Callable[[], dict[str, str]] | None = None,
    ):
        self._dir = Path(work_dir).expanduser().resolve()
        self._clock = clock
        self._stop_flag = stop_flag if stop_flag is not None else {"stop": False}
        self._check_consent = check_consent or (lambda: True)
        self._read_source_hashes = read_source_hashes or (lambda: dict(plan["source_hashes"]))
        self._state = self._load_or_init(plan)

    def _state_path(self) -> Path:
        return unlinked(self._dir, AGENT_STATE_FILE)

    def _load_or_init(self, plan: dict) -> dict:
        path = self._state_path()
        if path.is_file():
            saved = json_bytes(read_bytes(path))
            if saved.get("schema") == AGENT_SCHEMA and saved.get("plan", {}).get("plan_sha256") == plan.get("plan_sha256"):
                return saved
        state = {
            "schema": AGENT_SCHEMA,
            "plan": dict(plan),
            "status": "awaiting_plan_approval" if not plan.get("approved") else "ready",
            "stop_reason": "",
            "completed_steps": [],
            "step_outputs": {},
            "step_retries": {},
            "ambiguous_step": "",
            "requests_used": 0,
            "tokens_used": 0,
            "elapsed_seconds": 0.0,
            "open_questions": [],
            "draft_rel_path": "",
            "merged_into_main": False,
            "decisions": [],
        }
        self._save(state)
        return state

    def _save(self, state: dict | None = None) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        WS.atomic_write(
            self._state_path(),
            json.dumps(state or self._state, ensure_ascii=False, indent=2).encode("utf-8"),
        )

    @property
    def state(self) -> dict:
        return dict(self._state)

    def approve_plan(self, *, reviewer: str) -> dict:
        if not reviewer or not reviewer.strip():
            raise ValueError("Reviewer attribution is required to approve the plan")
        self._state["plan"]["approved"] = True
        self._state["status"] = "ready"
        self._state["decisions"].append(
            {
                "action": "approve_plan",
                "reviewer": reviewer.strip(),
                "plan_sha256": self._state["plan"]["plan_sha256"],
                "decided_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._save()
        return self.state

    def resolve_ambiguous_step(self, *, already_completed: bool, reviewer: str, output: dict | None = None) -> dict:
        """Explicit human resolution when a prior step ended with unknown server state."""
        step_id = self._state.get("ambiguous_step")
        if not step_id:
            return self.state
        if already_completed:
            if step_id not in self._state["completed_steps"]:
                self._state["completed_steps"].append(step_id)
            if output is not None:
                self._state["step_outputs"][step_id] = output
        self._state["ambiguous_step"] = ""
        self._state["stop_reason"] = ""
        self._state["status"] = "ready"
        self._state["decisions"].append(
            {
                "action": "resolve_ambiguous_step",
                "step_id": step_id,
                "already_completed": bool(already_completed),
                "reviewer": reviewer.strip(),
                "decided_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._save()
        return self.state

    def _preflight_step(self, elapsed_total: float) -> str:
        """Return empty string if allowed to proceed, otherwise an explicit stop_reason."""
        if not self._state["plan"].get("approved"):
            return "plan_not_approved"
        if self._state.get("ambiguous_step"):
            return "ambiguous_prior_dispatch"
        if self._stop_flag.get("stop", False):
            return "user_stopped"
        if not self._check_consent():
            return "consent_revoked"
        live_hashes = self._read_source_hashes()
        if live_hashes != self._state["plan"]["source_hashes"]:
            return "source_changed"
        limits = self._state["plan"]["limits"]
        if self._state["requests_used"] >= limits["max_requests"]:
            return "request_limit_reached"
        if self._state["tokens_used"] >= limits["max_tokens"]:
            return "token_limit_reached"
        if elapsed_total >= limits["max_seconds"]:
            return "time_limit_reached"
        return ""

    def run(
        self,
        executor: Callable[[dict, dict], dict],
        *,
        on_observe: Callable[[dict], None] | None = None,
    ) -> dict:
        """Execute remaining steps up to Review or first safety stop condition.

        `executor(step_spec, context)` must return a dict:
        - `{"status": "ok", "requests": int, "tokens": int, "output": dict, "draft_text": str (optional)}`
        - `{"status": "retryable_error", "requests": int, "tokens": int, "error": str}`
        - `{"status": "ambiguous_timeout", "requests": int, "tokens": int, "error": str}`
        - `{"status": "network_error", "requests": int, "tokens": int, "error": str}`
        Any permission/tool/source keys returned by untrusted executor output are ignored.
        """
        start_t = self._clock()
        base_elapsed = float(self._state.get("elapsed_seconds") or 0.0)
        limits = self._state["plan"]["limits"]

        for step in self._state["plan"]["steps"]:
            sid = step["step_id"]
            if sid in self._state["completed_steps"]:
                continue

            while True:
                elapsed_total = base_elapsed + max(0.0, self._clock() - start_t)
                reason = self._preflight_step(elapsed_total)
                if reason:
                    self._state["elapsed_seconds"] = elapsed_total
                    self._state["stop_reason"] = reason
                    self._state["status"] = "paused" if reason in ("user_stopped", "ambiguous_prior_dispatch", "plan_not_approved") else "stopped"
                    self._save()
                    if on_observe:
                        on_observe(self.state)
                    return self.state

                self._state["status"] = "running"
                if on_observe:
                    on_observe({**self.state, "current_step": sid})

                res = executor(step, dict(self._state["step_outputs"]))
                reqs = max(0, int(res.get("requests") or 0))
                toks = max(0, int(res.get("tokens") or 0))
                self._state["requests_used"] += reqs
                self._state["tokens_used"] += toks
                self._state["elapsed_seconds"] = base_elapsed + max(0.0, self._clock() - start_t)

                # Ignore any prompt-injection attempts in step output trying to alter permissions/limits.
                outcome = str(res.get("status") or "error")
                if outcome == "ok":
                    self._state["completed_steps"].append(sid)
                    self._state["step_outputs"][sid] = dict(res.get("output") or {})
                    if res.get("open_questions"):
                        self._state["open_questions"].extend(list(res["open_questions"]))
                    if isinstance(res.get("draft_text"), str):
                        draft_rel = "agent_draft_related_work.md"
                        WS.atomic_write(unlinked(self._dir, draft_rel), res["draft_text"].encode("utf-8"))
                        self._state["draft_rel_path"] = draft_rel
                    self._save()
                    break

                if outcome == "ambiguous_timeout":
                    # Never blind-retry when server completion is unknown.
                    self._state["ambiguous_step"] = sid
                    self._state["stop_reason"] = "ambiguous_prior_dispatch"
                    self._state["status"] = "paused"
                    self._save()
                    if on_observe:
                        on_observe(self.state)
                    return self.state

                if outcome == "network_error":
                    self._state["stop_reason"] = "network_unavailable"
                    self._state["status"] = "paused"
                    self._save()
                    if on_observe:
                        on_observe(self.state)
                    return self.state

                if outcome == "retryable_error":
                    retries_done = int(self._state["step_retries"].get(sid, 0))
                    if retries_done < limits["max_retries_per_step"]:
                        self._state["step_retries"][sid] = retries_done + 1
                        self._save()
                        continue
                    self._state["stop_reason"] = "retry_limit_reached"
                    self._state["status"] = "stopped"
                    self._save()
                    if on_observe:
                        on_observe(self.state)
                    return self.state

                self._state["stop_reason"] = f"step_failed:{outcome}"
                self._state["status"] = "stopped"
                self._save()
                if on_observe:
                    on_observe(self.state)
                return self.state

        self._state["status"] = "awaiting_review"
        self._state["stop_reason"] = "completed_for_review"
        self._save()
        if on_observe:
            on_observe(self.state)
        return self.state
