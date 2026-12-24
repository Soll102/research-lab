"""PRIV-02: retention inventory, non-destructive cleanup and allowlisted support bundle.

Pure stdlib: no Qt, HTTP, benchmark or default profile reads at import time.
Nothing is deleted automatically. Cleanup previews only unreferenced temporary
request logs, rechecks their digest and references on confirmation, and keeps
anything uncertain. Support bundles carry allowlisted fields only.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

RETENTION_VERSION = 1
RETENTION_MODES = ("minimal", "full_log")
DEFAULT_RETENTION_MODE = "minimal"
RETENTION_TTL_DAYS = {"minimal": 7, "full_log": 30}
POLICY_FILE = "context/retention.json"
METADATA_LIMIT = 2 * 1024 * 1024
MAX_INVENTORY_BYTES = 128 * 1024 * 1024
MAX_INVENTORY_FILES = 2000

KEEP_REASON_ATTACHMENT = (
    "Source attachment copy inside this run; unchecking does not delete the source file")
KEEP_REASON_REVIEW = "Material review snapshot tied to approval or sharing grants"
KEEP_REASON_INPUT = "Frozen input snapshot required for resume and evidence verification"
KEEP_REASON_CONTEXT = "Workspace or chat context required to reproduce and resume this run"
KEEP_REASON_REQUEST = "Full request log retained under full_log mode"
KEEP_REASON_CHECKPOINT = "Checkpoint required for resume; still contains state and context"
KEEP_REASON_STEPS = "run.json step content required for history and receipts"
KEEP_REASON_REVISION = "Revision history retained for manuscript comparison"
KEEP_REASON_EXPORT = "Export or approved evidence artifact retained for review"
KEEP_REASON_POLICY = "Retention or provider metadata"
KEEP_REASON_UNKNOWN = "Unrecognized artifact; kept conservatively"
KEEP_REASON_ELIGIBLE = "Unreferenced temporary prompt log eligible for cleanup (minimal mode)"

# Categories that are never eligible for cleanup, on any policy.
CATEGORIES = (
    "attachment", "material_review", "input_snapshot", "workspace_context",
    "request_log", "checkpoint", "run_manifest", "revision_history",
    "export", "policy", "other",
)

SUPPORT_BUNDLE_SCHEMA = 1
SUPPORT_BUNDLE_FIELDS = (
    "schema", "kind", "app_version", "generated_date", "retention_mode",
    "error_codes", "counts", "surrogate_ids",
)
ALLOWED_COUNT_KEYS = (
    "runs", "steps", "calls", "tokens", "attachments", "material_reviews",
    "input_snapshots", "request_logs", "checkpoints", "exports",
    "cleanup_deleted", "cleanup_skipped", "grants", "revocations",
)
ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,31}$")
SURROGATE_ID_RE = re.compile(r"^id-[0-9a-f]{16}$")


class RetentionError(ValueError):
    """An invalid policy, bundle, or unsafe cleanup request."""


def _bounded_text(path: Path, limit: int = METADATA_LIMIT) -> tuple[str, bool]:
    """Read bounded UTF-8 text; report truncation so callers can stay conservative."""
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError:
        return "", True
    truncated = len(data) > limit
    return data[:limit].decode("utf-8", errors="replace"), truncated


def _bounded_digest(path: Path) -> str:
    """SHA-256 of a file, or an empty string when too large or unreadable."""
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as stream:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_INVENTORY_BYTES:
                    return ""
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


@dataclass(frozen=True)
class RetentionPolicy:
    """The explicit retention choice for one run; no retroactive effect."""

    mode: str = DEFAULT_RETENTION_MODE
    ttl_days: int = RETENTION_TTL_DAYS[DEFAULT_RETENTION_MODE]
    expires_at: str = ""

    def __post_init__(self):
        if self.mode not in RETENTION_MODES:
            raise RetentionError(f"Unknown retention mode: {self.mode!r}")
        if type(self.ttl_days) is not int or self.ttl_days <= 0:
            raise RetentionError("Invalid retention period")
        if self.expires_at:
            try:
                date.fromisoformat(self.expires_at)
            except ValueError as exc:
                raise RetentionError("Invalid retention expiry date") from exc

    @property
    def raw_prompt_allowed(self) -> bool:
        return self.mode == "full_log"

    @property
    def kept_summary(self) -> str:
        base = ("Request prompt logs are omitted." if self.mode == "minimal"
                else "Full request prompt logs are kept for debugging.")
        return (base + " Checkpoints, run.json step content, frozen inputs and approved "
                "evidence are still stored for resume, receipts and review.")

    def to_dict(self) -> dict:
        return {
            "schema": RETENTION_VERSION,
            "mode": self.mode,
            "ttl_days": self.ttl_days,
            "expires_at": self.expires_at,
            "raw_prompt_allowed": self.raw_prompt_allowed,
            "kept_summary": self.kept_summary,
        }


def retention_for(run_dir: str | Path) -> RetentionPolicy:
    """Read a run's policy; legacy runs get the default without retroactive deletion."""
    path = Path(run_dir).resolve() / POLICY_FILE
    if path.is_file():
        text, truncated = _bounded_text(path)
        if not truncated:
            try:
                stored = json.loads(text)
            except ValueError:
                stored = None
            if (isinstance(stored, dict) and stored.get("schema") == RETENTION_VERSION
                    and stored.get("mode") in RETENTION_MODES):
                try:
                    return RetentionPolicy(
                        mode=stored["mode"],
                        ttl_days=int(stored.get("ttl_days") or RETENTION_TTL_DAYS[stored["mode"]]),
                        expires_at=str(stored.get("expires_at") or ""),
                    )
                except (TypeError, ValueError, OverflowError):
                    pass
    return RetentionPolicy()


def write_retention_policy(run_dir: str | Path, mode: str = DEFAULT_RETENTION_MODE,
                           *, created_on: date | None = None,
                           overwrite: bool = False) -> RetentionPolicy:
    """Record a new run's retention choice; never silently rewrite an existing run."""
    policy = RetentionPolicy(
        mode=mode, ttl_days=RETENTION_TTL_DAYS[mode],
        expires_at=((created_on or date.today()) + timedelta(days=RETENTION_TTL_DAYS[mode])).isoformat(),
    )
    from . import workspace as WS
    path = Path(run_dir).resolve() / POLICY_FILE
    if path.is_file() and not overwrite:
        return retention_for(run_dir)
    WS.atomic_write(path, json.dumps(policy.to_dict(), ensure_ascii=False, indent=2).encode("utf-8"))
    return policy


@dataclass(frozen=True)
class RetentionItem:
    """One stored artifact with its location, references, reason and cleanup state."""

    rel: str
    bytes: int
    path_safe: bool
    references: tuple[str, ...]
    keep_reason: str
    eligible: bool
    recheck_digest: str
    category: str

    def to_dict(self) -> dict:
        return {
            "rel": self.rel, "bytes": self.bytes, "path_safe": self.path_safe,
            "references": list(self.references), "keep_reason": self.keep_reason,
            "eligible": self.eligible, "recheck_digest": self.recheck_digest,
            "category": self.category,
        }


def classify(rel: str) -> tuple[str, str]:
    """Return (category, default keep reason) for a run-relative path."""
    normalized = str(rel).replace("\\", "/")
    name = Path(normalized).name
    if normalized.startswith("notes/attached/"):
        return "attachment", KEEP_REASON_ATTACHMENT
    if name.startswith("material-review-"):
        return "material_review", KEEP_REASON_REVIEW
    if normalized.startswith("inputs/"):
        return "input_snapshot", KEEP_REASON_INPUT
    if normalized in ("00_workspace_inputs.json", "00_workspace_context.md",
                      "00_workspace_context_coverage.json"):
        return "workspace_context", KEEP_REASON_CONTEXT
    if normalized.startswith("context/request-") and normalized.endswith(".json"):
        return "request_log", KEEP_REASON_REQUEST
    if normalized in ("context/checkpoint.json", "context/resume.json"):
        return "checkpoint", KEEP_REASON_CHECKPOINT
    if normalized in ("run.json", "run_header.json"):
        return "run_manifest", KEEP_REASON_STEPS
    if (normalized.startswith("context/revision-") or normalized.startswith("revisions/")
            or normalized.startswith("context/history-")):
        return "revision_history", KEEP_REASON_REVISION
    if (normalized.startswith("research/") or normalized.startswith("exports/")
            or Path(normalized).suffix.lower() in (".zip", ".pdf", ".docx")):
        return "export", KEEP_REASON_EXPORT
    if normalized == POLICY_FILE or normalized == "context/provider.json":
        return "policy", KEEP_REASON_POLICY
    return "other", KEEP_REASON_UNKNOWN


def _metadata_sources(run_dir: Path, workspace_base: Path | None) -> list[tuple[str, str]]:
    """Bounded metadata scanned for references; truncation is reported separately."""
    names = ("run.json", "run_header.json", POLICY_FILE,
             "00_workspace_inputs.json", "context/checkpoint.json", "context/resume.json")
    sources = []
    for name in names:
        path = run_dir / name
        if path.is_file():
            text, truncated = _bounded_text(path)
            sources.append((name, text + ("\n[TRUNCATED]" if truncated else "")))
    if workspace_base is not None:
        sharing = Path(workspace_base).resolve() / "research_sharing.json"
        if sharing.is_file():
            text, truncated = _bounded_text(sharing)
            sources.append(("workspace/research_sharing.json", text + ("\n[TRUNCATED]" if truncated else "")))
    return sources


def inventory_run(run_dir: str | Path, workspace_base: str | Path | None = None) -> list[RetentionItem]:
    """List stored artifacts with references and keep reasons; never modifies files."""
    root = Path(run_dir).resolve()
    if not root.is_dir():
        return []
    policy = retention_for(root)
    sources = _metadata_sources(root, Path(workspace_base).resolve() if workspace_base else None)
    items = []
    for path in sorted(root.rglob("*")):
        if len(items) >= MAX_INVENTORY_FILES:
            break
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            continue
        if any(part.startswith(".ws-") or part == ".locks" for part in Path(rel).parts):
            continue
        category, reason = classify(rel)
        digest = _bounded_digest(path)
        try:
            size = path.stat().st_size
        except OSError:
            continue
        name = Path(rel).name
        tokens = [rel]
        if digest:
            tokens.append(digest)
        if len(name) >= 10 and name not in ("run_header.json", "checkpoint.json"):
            tokens.append(name)
        references = tuple(
            source_name for source_name, text in sources
            if any(token and token in text for token in tokens)
        )
        path_safe = (bool(rel) and not Path(rel).is_absolute() and ".." not in Path(rel).parts
                     and path.resolve().is_relative_to(root))
        eligible = bool(
            path_safe and digest and not references
            and category == "request_log" and policy.mode == "minimal"
            and size <= MAX_INVENTORY_BYTES
        )
        if references:
            reason = "Referenced by " + ", ".join(references) + "; kept"
        elif eligible:
            reason = KEEP_REASON_ELIGIBLE
        items.append(RetentionItem(
            rel=rel, bytes=size, path_safe=path_safe, references=references,
            keep_reason=reason, eligible=eligible, recheck_digest=digest,
            category=category,
        ))
    return items


def preview_cleanup(items) -> list[RetentionItem]:
    """Return only artifacts that are currently eligible for cleanup."""
    return [item for item in items if item.eligible and item.path_safe]


def execute_cleanup(items, confirmed_digests, *, run_dir: str | Path,
                    workspace_base: str | Path | None = None) -> dict:
    """Delete only explicitly confirmed, rechecked, unreferenced temporary artifacts."""
    root = Path(run_dir).resolve()
    if not root.is_dir():
        raise RetentionError("Run folder is missing")
    allowed = {item.rel: item for item in preview_cleanup(
        inventory_run(root, workspace_base=workspace_base))}
    confirmed = set(confirmed_digests or ())
    deleted, skipped = [], []
    for item in items:
        rel = str(getattr(item, "rel", ""))
        fresh = allowed.get(rel)
        if fresh is None:
            skipped.append({"rel": rel, "reason": "no longer eligible or reference changed"})
            continue
        digest = str(getattr(item, "recheck_digest", ""))
        if not digest or digest not in confirmed or digest != fresh.recheck_digest:
            skipped.append({"rel": rel, "reason": "digest not confirmed or changed"})
            continue
        category, _ = classify(rel)
        if category != "request_log":
            skipped.append({"rel": rel, "reason": "category is not eligible for cleanup"})
            continue
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            skipped.append({"rel": rel, "reason": "unsafe or missing target"})
            continue
        target.unlink()
        allowed.pop(rel, None)
        deleted.append(rel)
    return {"deleted": deleted, "skipped": skipped, "rechecked": True}


def describe_inventory(items, policy: RetentionPolicy | None = None) -> str:
    """Human-readable, content-free inventory summary."""
    policy = policy or RetentionPolicy()
    lines = [f"Retention: {policy.mode} · keep {policy.ttl_days} days"
             + (f" (until {policy.expires_at})" if policy.expires_at else " (legacy run)")
             + " · no automatic deletion.", policy.kept_summary, ""]
    for item in items:
        refs = ", ".join(item.references) if item.references else "none"
        tag = "CLEANUP CANDIDATE" if item.eligible else "KEEP"
        lines.append(f"[{tag}] {item.rel} · {item.bytes:,} B · refs: {refs} · {item.keep_reason}")
    return "\n".join(lines)


def surrogate_id(value) -> str:
    """Non-reversible, stable identifier that never carries a real path or question."""
    return "id-" + hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def error_codes_from_run(run_dir: str | Path) -> tuple[str, ...]:
    """Extract only allowlisted error codes; discard all free-form message text."""
    path = Path(run_dir).resolve() / "run.json"
    if not path.is_file():
        return ()
    text, truncated = _bounded_text(path)
    if truncated:
        return ()
    try:
        record = json.loads(text)
    except ValueError:
        return ()
    if not isinstance(record, dict):
        return ()
    codes = set()
    for key in ("error", "error_code", "status", "persistence_status"):
        value = record.get(key)
        if isinstance(value, str):
            for token in re.findall(r"[A-Za-z0-9_-]+", value):
                if ERROR_CODE_RE.match(token):
                    codes.add(token)
    return tuple(sorted(codes))


def counts_from_items(items, *, deleted: int = 0, skipped: int = 0) -> dict[str, int]:
    """Derive allowlisted integer counts from an inventory; never include content."""
    counts = {key: 0 for key in ALLOWED_COUNT_KEYS}
    for item in items:
        key = item.category + "s" if item.category != "input_snapshot" else "input_snapshots"
        if key in counts:
            counts[key] += 1
    counts["cleanup_deleted"] = int(deleted)
    counts["cleanup_skipped"] = int(skipped)
    return counts


def build_support_bundle(*, app_version: str = "1.0.0",
                         retention_mode: str = DEFAULT_RETENTION_MODE,
                         error_codes=(), counts=None, surrogate_ids=(),
                         generated_date: str | None = None) -> dict:
    """Build a local-only support bundle from allowlisted fields."""
    if retention_mode not in RETENTION_MODES:
        raise RetentionError(f"Unknown retention mode: {retention_mode!r}")
    if not isinstance(app_version, str) or not re.match(r"^[0-9][0-9A-Za-z._-]{0,31}$", app_version):
        raise RetentionError("Invalid app version")
    day = str(generated_date or date.today().isoformat())
    try:
        date.fromisoformat(day)
    except ValueError as exc:
        raise RetentionError("Invalid generated date") from exc
    codes = set()
    for code in error_codes or ():
        if isinstance(code, str):
            token = code.strip().upper()
            if ERROR_CODE_RE.match(token):
                codes.add(token)
    safe_counts = {}
    for key, value in (counts or {}).items():
        if key in ALLOWED_COUNT_KEYS and type(value) is int and value >= 0:
            safe_counts[key] = value
    ids = set()
    for value in surrogate_ids or ():
        if isinstance(value, str) and SURROGATE_ID_RE.match(value):
            ids.add(value)
        elif value is not None:
            ids.add(surrogate_id(value))
    return {
        "schema": SUPPORT_BUNDLE_SCHEMA,
        "kind": "support_bundle",
        "app_version": app_version,
        "generated_date": day,
        "retention_mode": retention_mode,
        "error_codes": sorted(codes),
        "counts": dict(sorted(safe_counts.items())),
        "surrogate_ids": sorted(ids),
    }


def describe_support_bundle(bundle: dict) -> str:
    """Preview an allowlisted bundle without exposing content or paths."""
    clean = build_support_bundle(
        app_version=bundle.get("app_version", "1.0.0"),
        retention_mode=bundle.get("retention_mode", DEFAULT_RETENTION_MODE),
        error_codes=bundle.get("error_codes", ()),
        counts=bundle.get("counts", {}),
        surrogate_ids=bundle.get("surrogate_ids", ()),
        generated_date=bundle.get("generated_date"),
    )
    return json.dumps(clean, ensure_ascii=False, indent=2)


def export_support_bundle(bundle: dict, destination: str | Path) -> Path:
    """Write a local bundle; never sends it anywhere and never writes free text."""
    target = Path(destination).expanduser().resolve()
    if target.suffix.lower() != ".json":
        raise RetentionError("Support bundle must be exported as a .json file")
    if target.exists():
        raise RetentionError("Choose a fresh support bundle destination")
    clean = build_support_bundle(
        app_version=bundle.get("app_version", "1.0.0"),
        retention_mode=bundle.get("retention_mode", DEFAULT_RETENTION_MODE),
        error_codes=bundle.get("error_codes", ()),
        counts=bundle.get("counts", {}),
        surrogate_ids=bundle.get("surrogate_ids", ()),
        generated_date=bundle.get("generated_date"),
    )
    from . import atomic_io
    atomic_io.atomic_write(target, (json.dumps(clean, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return target
