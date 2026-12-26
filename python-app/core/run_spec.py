"""UI-01: immutable RunSpec contract from preview to CrewWorker.

Prepared once for the displayed setup, verified again before the worker starts,
and never enriched with credentials. Pure stdlib: no Qt, HTTP, benchmark or
default profile reads at import time.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

RUN_SPEC_VERSION = 1
WORKFLOW_TASK_KINDS = {
    "literature_synthesis": "survey",
    "paper_from_existing_results": "paper",
}
TASK_KIND_WORKFLOWS = {value: key for key, value in WORKFLOW_TASK_KINDS.items()}
APPROVAL_GATES = ("research_plan", "literature", "plan", "quality")
WORD_TARGETS = (3000, 6000, 12000)
MIN_REQUESTS, MAX_REQUESTS = 1, 400
RETENTION_POLICIES = ("minimal", "full_log")
INPUT_SOURCES = ("workspace", "material")


class RunSpecError(ValueError):
    """The displayed preview is not a valid run contract."""


class RunSpecChanged(RunSpecError):
    """Displayed or on-disk inputs changed after the preview was prepared."""


def fingerprint_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


IDENTITY_FILE = ".labs-workspace"


def new_workspace_identity() -> str:
    return "ws-v2-" + uuid4().hex


def identity_bytes(identity: str) -> bytes:
    if not isinstance(identity, str) or not re.fullmatch(r"ws-v2-[0-9a-f]{32}", identity):
        raise RunSpecError("Invalid workspace identity. Restore the original workspace metadata.")
    return canonical_json({"schema": 1, "workspace_id": identity}).encode("utf8")


def workspace_identity(base: Path | str) -> str:
    """Read a workspace marker without initializing or repairing the directory."""
    path = Path(base).expanduser().resolve() / IDENTITY_FILE
    # Windows may briefly deny readers access between publishing the name
    # and releasing the rename handle. Denial never means an absent identity.
    for attempt in range(5):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise RunSpecError("Linked workspace identity file.")
        try:
            with path.open("rb") as stream:
                raw = stream.read(513)
            break
        except FileNotFoundError:
            return ""
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.004 * (2 ** attempt))
    try:
        record = json.loads(raw)
        if (len(raw) > 512 or not isinstance(record, dict) or type(record.get("schema")) is not int
                or record["schema"] != 1 or set(record) != {"schema", "workspace_id"}):
            raise ValueError
        identity = record["workspace_id"]
        identity_bytes(identity)
        return identity
    except (ValueError, RecursionError) as exc:
        raise RunSpecError("Invalid workspace metadata. Restore the original identity file.") from exc


def initialize_workspace_identity(base: Path | str) -> str:
    """Publish one complete marker exclusively, even for concurrent first writers."""
    root = Path(base).expanduser().resolve()
    current = workspace_identity(root)
    if current:
        return current
    identity = new_workspace_identity()
    with tempfile.TemporaryDirectory(prefix=".ws-init-", dir=root) as folder:
        staged = Path(folder) / IDENTITY_FILE
        with staged.open("xb") as stream:
            stream.write(identity_bytes(identity))
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if os.name == "nt":
                staged.rename(root / IDENTITY_FILE)
            else:
                os.link(staged, root / IDENTITY_FILE)
        except FileExistsError:
            current = workspace_identity(root)
            if not current:
                raise RunSpecError("Workspace identity changed during initialization.")
            return current
    return identity


def fingerprint_inputs(base: Path | str, rels, *, source: str = "workspace") -> tuple:
    """Pin each workspace-relative input's bytes so a later edit invalidates the preview."""
    if source not in INPUT_SOURCES:
        raise RunSpecError(f"Unknown input source: {source}")
    root = Path(base).expanduser().resolve()
    out = []
    for value in rels:
        rel = str(value).replace("\\", "/")
        if not rel or Path(rel).is_absolute() or ":" in rel or ".." in rel.split("/"):
            raise RunSpecError(f"Not a workspace-relative input: {value}")
        path = (root / rel).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise RunSpecError(f"Input file is missing: {rel}")
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
        out.append(InputFingerprint(rel=rel, sha256=digest.hexdigest(),
                                    size=size, source=source))
    return tuple(out)


@dataclass(frozen=True)
class InputFingerprint:
    rel: str
    sha256: str
    size: int
    source: str = "workspace"

    def __post_init__(self):
        if not isinstance(self.rel, str) or not self.rel or ".." in self.rel.split("/"):
            raise RunSpecError(f"Invalid input path: {self.rel!r}")
        if not isinstance(self.sha256, str) or len(self.sha256) != 64:
            raise RunSpecError(f"Invalid input digest for {self.rel}")
        if type(self.size) is not int or self.size < 0:
            raise RunSpecError(f"Invalid input size for {self.rel}")
        if self.source not in INPUT_SOURCES:
            raise RunSpecError(f"Unknown input source: {self.source}")


@dataclass(frozen=True)
class RunLimits:
    words: int
    requests: int
    max_tokens: int = 1000000
    max_run_seconds: int = 1200
    power_step_timeout: int = 180

    def __post_init__(self):
        if type(self.words) is not int or self.words not in WORD_TARGETS:
            raise RunSpecError(f"Invalid word target: {self.words!r}")
        if type(self.requests) is not int or not MIN_REQUESTS <= self.requests <= MAX_REQUESTS:
            raise RunSpecError(
                f"Invalid request limit: {self.requests!r}. "
                f"Choose an integer between {MIN_REQUESTS} and {MAX_REQUESTS}."
            )
        if type(self.max_tokens) is not int or self.max_tokens <= 0:
            raise RunSpecError("Invalid token limit")
        if type(self.max_run_seconds) is not int or self.max_run_seconds <= 0:
            raise RunSpecError("Invalid time limit")
        if type(self.power_step_timeout) is not int or self.power_step_timeout <= 0:
            raise RunSpecError("Invalid step timeout")


@dataclass(frozen=True)
class RunSpec:
    """One immutable contract for a run preview; Start uses exactly this object."""

    spec_version: int
    workspace_id: str
    workspace_base: str
    workflow: str
    task_kind: str
    question: str
    limits: RunLimits
    project_id: str = ""
    project_file: str = ""
    project_version: str = ""
    inputs: tuple = ()
    approval_sha256: str = ""
    sharing_sha256: str = ""
    payload_sha256: str = ""
    recipient: str = ""
    chat_context: str = ""
    seed_papers_json: str = "[]"
    search_mode: str = "web"
    role_models: tuple = ()
    gates: tuple = APPROVAL_GATES
    retention: str = "minimal"
    resume_from: str = ""
    run_experiments: bool = False
    allow_run: bool = False

    def __post_init__(self):
        object.__setattr__(self, "inputs", tuple(self.inputs))
        object.__setattr__(self, "gates", tuple(self.gates))
        if self.role_models is None:
            role_models = ()
        elif isinstance(self.role_models, dict):
            role_models = tuple(
                (str(role), tuple(str(model) for model in models))
                for role, models in self.role_models.items()
            )
        else:
            role_models = tuple(
                (str(role), tuple(str(model) for model in models))
                for role, models in self.role_models
            )
        object.__setattr__(self, "role_models", role_models)
        if any(not isinstance(item, InputFingerprint) for item in self.inputs):
            raise RunSpecError("Every input must carry a content fingerprint")
        if self.spec_version != RUN_SPEC_VERSION:
            raise RunSpecError(f"Unsupported RunSpec version: {self.spec_version!r}")
        if not self.workspace_id or not self.workspace_base:
            raise RunSpecError("A RunSpec needs a workspace identity")
        if self.resume_from:
            if self.task_kind not in (*WORKFLOW_TASK_KINDS.values(), "research"):
                raise RunSpecError(f"Unknown resumed task kind: {self.task_kind!r}")
            if not self.question.strip():
                raise RunSpecError("Resumed run has no saved question")
        else:
            if self.workflow not in WORKFLOW_TASK_KINDS:
                raise RunSpecError(f"Unknown workflow: {self.workflow!r}")
            if self.task_kind != WORKFLOW_TASK_KINDS[self.workflow]:
                raise RunSpecError("Workflow and task kind disagree")
            if len(self.question.strip()) < 8:
                raise RunSpecError("Enter a research question and scope (at least 8 characters).")
            if self.gates != APPROVAL_GATES:
                raise RunSpecError("All four approval gates must remain enabled")
        if self.search_mode not in ("web", "none"):
            raise RunSpecError(f"Unknown search mode: {self.search_mode!r}")
        if self.search_mode == "web" and self.task_kind == "paper":
            raise RunSpecError("Write-from-results runs do not search outside sources")
        if self.run_experiments or self.allow_run:
            raise RunSpecError("Labs v1 runs do not execute experiment code")
        if self.retention not in RETENTION_POLICIES:
            raise RunSpecError(f"Unknown retention policy: {self.retention!r}")
        if not isinstance(self.limits, RunLimits):
            raise RunSpecError("RunSpec needs validated limits")
        try:
            seeds = json.loads(self.seed_papers_json)
        except (TypeError, ValueError) as exc:
            raise RunSpecError("Invalid chat seed papers") from exc
        if not isinstance(seeds, list):
            raise RunSpecError("Chat seed papers must be a list")
        object.__setattr__(self, "seed_papers_json", canonical_json(seeds))

    @property
    def seed_papers(self) -> list:
        return json.loads(self.seed_papers_json)

    @property
    def input_rels(self) -> list[str]:
        return [item.rel for item in self.inputs]

    @property
    def research_mode(self) -> str | None:
        """Only a linked project supplies research_mode to CrewWorker."""
        return self.workflow if self.project_file else None

    @property
    def role_models_dict(self) -> dict[str, list[str]]:
        return {role: list(models) for role, models in self.role_models}

    def to_dict(self) -> dict:
        return {
            "spec_version": self.spec_version,
            "workspace_id": self.workspace_id,
            "workspace_base": self.workspace_base,
            "workflow": self.workflow,
            "task_kind": self.task_kind,
            "question": self.question,
            "limits": {
                "words": self.limits.words,
                "requests": self.limits.requests,
                "max_tokens": self.limits.max_tokens,
                "max_run_seconds": self.limits.max_run_seconds,
                "power_step_timeout": self.limits.power_step_timeout,
            },
            "project_id": self.project_id,
            "project_file": self.project_file,
            "project_version": self.project_version,
            "inputs": [{"rel": item.rel, "sha256": item.sha256, "size": item.size,
                        "source": item.source} for item in self.inputs],
            "approval_sha256": self.approval_sha256,
            "sharing_sha256": self.sharing_sha256,
            "payload_sha256": self.payload_sha256,
            "recipient": self.recipient,
            "chat_context": self.chat_context,
            "seed_papers": self.seed_papers,
            "search_mode": self.search_mode,
            "role_models": self.role_models_dict,
            "gates": list(self.gates),
            "retention": self.retention,
            "resume_from": self.resume_from,
            "run_experiments": self.run_experiments,
            "allow_run": self.allow_run,
        }

    def digest(self) -> str:
        return fingerprint_bytes(canonical_json(self.to_dict()).encode("utf-8"))

    def changed_reason(self, current: RunSpec) -> str | None:
        """Compare two contracts field by field to explain an invalidated preview."""
        if self is current or self.digest() == current.digest():
            return None
        before, after = self.to_dict(), current.to_dict()
        for key in before:
            if before[key] != after[key]:
                return key
        return "unknown"


def build_run_spec(*, workspace_base, workflow: str, question: str,
                   words: int, requests: int,
                   workspace_files=(), project=None, project_file: str = "",
                   project_version: str = "", material_paths=(),
                   approval_sha256: str = "", sharing_sha256: str = "",
                   payload_sha256: str = "", recipient: str = "", chat_context: str = "", seed_papers=(),
                   role_models=None, resume_from: str = "",
                   resume_task_kind: str = "", resume_gates=APPROVAL_GATES,
                   max_tokens: int = 1000000, max_run_seconds: int = 1200,
                   power_step_timeout: int = 180, retention: str = "minimal") -> RunSpec:
    """Build the contract once from the displayed setup and pinned inputs."""
    if seed_papers is not None and not isinstance(seed_papers, (list, tuple)):
        raise RunSpecError("Chat seed papers must be a list")
    limits = RunLimits(words=words, requests=requests, max_tokens=max_tokens,
                       max_run_seconds=max_run_seconds,
                       power_step_timeout=power_step_timeout)
    base = str(Path(workspace_base).expanduser().resolve()) if workspace_base else ""
    if resume_from:
        task_kind = resume_task_kind or "research"
        workflow = TASK_KIND_WORKFLOWS.get(task_kind, workflow or "literature_synthesis")
        gates = tuple(resume_gates)
        search_mode = "web" if task_kind != "paper" else "none"
    else:
        if workflow not in WORKFLOW_TASK_KINDS:
            raise RunSpecError(f"Unknown workflow: {workflow!r}")
        task_kind = WORKFLOW_TASK_KINDS[workflow]
        gates = APPROVAL_GATES
        search_mode = "web" if task_kind == "survey" else "none"
    inputs = (fingerprint_inputs(base, material_paths, source="material")
              if project else fingerprint_inputs(base, workspace_files, source="workspace"))
    return RunSpec(
        spec_version=RUN_SPEC_VERSION,
        workspace_id=(workspace_identity(base) if resume_from else initialize_workspace_identity(base)) if base else "",
        workspace_base=base,
        workflow=workflow,
        task_kind=task_kind,
        question=question,
        limits=limits,
        project_id=str(project.get("project_id") or "") if project else "",
        project_file=project_file,
        project_version=project_version,
        inputs=inputs,
        approval_sha256=approval_sha256,
        sharing_sha256=sharing_sha256,
        payload_sha256=payload_sha256,
        recipient=recipient,
        chat_context=chat_context or "",
        seed_papers_json=canonical_json(list(seed_papers or [])),
        search_mode=search_mode,
        role_models=role_models or {},
        gates=gates,
        retention=retention,
        resume_from=resume_from or "",
    )
