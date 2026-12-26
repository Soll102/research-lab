"""R1: AI Research Workspace — verified project discovery, source library, overview and rebuildable index.

Pure Python (no Qt, HTTP adapters, or benchmark imports).
Rules enforced:
- Projects and runs link only via verified (workspace_id, project_id) and frozen run metadata,
  never by matching filenames or folder names alone.
- Unverified or legacy runs stay in a separate read-only group.
- Every source version is fingerprinted by SHA-256; modified files keep old run links pinned
  to their frozen hash and mark needs_recheck without rewriting citations.
- Local storage presence is strictly separated from per-recipient sharing grants.
- The workspace search index is purely derived and rebuildable from canonical files on disk.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from . import research_sharing as SHARING
from . import sharing_store as SHARING_STORE
from . import workspace as WS
from .research_project import (
    canonical,
    json_bytes,
    load_project,
    material_project_sha,
    read_bytes,
    sha,
    unlinked,
    validate_project,
)
from .run_history import READ_ERRORS, read_resume_metadata, read_run_header
from .run_spec import workspace_identity

INDEX_FILE = ".labs-workspace-index.json"
NOTES_FILE = ".labs-notes.json"
INDEX_SCHEMA = 2
NOTES_SCHEMA = 1
_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")


@dataclass(frozen=True)
class ProjectRecord:
    project_id: str
    relative_path: str
    question: str
    mode: str
    project_sha256: str
    materials: tuple[dict, ...]
    venue_profile: str = ""
    cutoff: str = ""
    study_intent: str = ""

    def to_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "relative_path": self.relative_path,
            "question": self.question,
            "mode": self.mode,
            "project_sha256": self.project_sha256,
            "materials_count": len(self.materials),
            "venue_profile": self.venue_profile,
            "cutoff": self.cutoff,
            **({"study_intent": self.study_intent} if self.study_intent else {}),
        }


@dataclass(frozen=True)
class ProjectDiscovery:
    workspace_id: str
    projects: tuple[ProjectRecord, ...]
    duplicate_project_ids: tuple[str, ...]
    invalid_files: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class LinkedRunRecord:
    run_id: str
    rel_dir: str
    ts: str
    question: str
    execution_status: str
    readiness_state: str
    pending_gates: tuple[str, ...]
    open_issues: int
    confirmed_http_attempts: int | None
    actual_tokens: int | None
    usage_complete: bool
    has_report: bool
    report_sha256: str
    project_id: str
    project_sha256: str
    project_matches_current: bool
    resumable: bool
    read_only_reason: str = ""
    inventory: tuple[dict, ...] = ()  # Ephemeral, only after checking the frozen project.

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "rel_dir": self.rel_dir,
            "ts": self.ts,
            "question": self.question,
            "execution_status": self.execution_status,
            "readiness_state": self.readiness_state,
            "pending_gates": list(self.pending_gates),
            "open_issues": self.open_issues,
            "confirmed_http_attempts": self.confirmed_http_attempts,
            "actual_tokens": self.actual_tokens,
            "usage_complete": self.usage_complete,
            "has_report": self.has_report,
            "report_sha256": self.report_sha256,
            "project_id": self.project_id,
            "project_sha256": self.project_sha256,
            "project_matches_current": self.project_matches_current,
            "resumable": self.resumable,
            "read_only_reason": self.read_only_reason,
        }


@dataclass(frozen=True)
class SourceVersion:
    sha256: str
    bytes: int | None
    seen_in_runs: tuple[str, ...]
    is_current: bool
    stored_locally: bool
    granted_for_recipient: bool
    granted_recipients: tuple[str, ...]
    doi: str = ""
    format: str = ""
    verified_runs: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "sha256": self.sha256,
            "bytes": self.bytes,
            "seen_in_runs": list(self.seen_in_runs),
            "is_current": self.is_current,
            "stored_locally": self.stored_locally,
            "granted_for_recipient": self.granted_for_recipient,
            "granted_recipients": list(self.granted_recipients),
            "doi": self.doi,
            "format": self.format,
            "verified_runs": list(self.verified_runs),
        }


@dataclass(frozen=True)
class LibraryEntry:
    source_id: str
    role: str
    path: str
    format: str
    doi: str
    status: str  # "ok", "modified", "missing", "historical_only"
    needs_recheck: bool
    current_sha256: str
    versions: tuple[SourceVersion, ...]
    same_content: tuple[str, ...] = ()
    same_doi: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "role": self.role,
            "path": self.path,
            "format": self.format,
            "doi": self.doi,
            "status": self.status,
            "needs_recheck": self.needs_recheck,
            "current_sha256": self.current_sha256,
            "versions": [v.to_dict() for v in self.versions],
            "same_content": list(self.same_content),
            "same_doi": list(self.same_doi),
        }


@dataclass(frozen=True)
class ProjectOverview:
    workspace_id: str
    project: ProjectRecord
    linked_runs: tuple[LinkedRunRecord, ...]
    latest_run: LinkedRunRecord | None
    library: tuple[LibraryEntry, ...]
    open_issues_count: int
    next_action: str  # "approve_gate", "resume_run", "review_issues", "setup"
    next_action_run_id: str
    budget_summary: dict
    draft: dict

    def to_dict(self) -> dict:
        return {
            "workspace_id": self.workspace_id,
            "project": self.project.to_dict(),
            "linked_runs": [r.to_dict() for r in self.linked_runs],
            "latest_run": self.latest_run.to_dict() if self.latest_run else None,
            "library": [e.to_dict() for e in self.library],
            "open_issues_count": self.open_issues_count,
            "next_action": self.next_action,
            "next_action_run_id": self.next_action_run_id,
            "budget_summary": dict(self.budget_summary),
            "draft": dict(self.draft),
        }


def project_draft_path(relative: str, project_id: str) -> str:
    return f"notes/drafts/{project_id}-{sha([relative, project_id])[:8]}.md"


def project_draft_summary(base: Path, project: ProjectRecord) -> dict:
    from .writing_assistant import DraftVersionStore
    relative = project_draft_path(project.relative_path, project.project_id)
    try:
        path = unlinked(base, relative)
        if not path.is_file():
            return {}
        original = read_bytes(path).decode("utf-8-sig")
        current = DraftVersionStore.for_manuscript(base, relative, original).current_version
        return {"path": relative, "version_id": current["version_id"] if current else "v1",
                "sha256": current["sha256"] if current else sha(original.encode("utf-8"))}
    except READ_ERRORS + (KeyError, AttributeError):
        return {"path": relative, "error": "Check draft history"}


def _candidate_project_paths(base: Path) -> list[str]:
    candidates: list[str] = []
    root_file = base / "research_project.json"
    if root_file.exists():
        candidates.append("research_project.json")
    # The Materials editor creates research/<project-id>.json by default.
    for folder in ("research", "projects"):
        projects_dir = base / folder
        if projects_dir.is_dir() and not projects_dir.is_symlink():
            for entry in sorted(projects_dir.iterdir(), key=lambda p: p.name.lower()):
                if entry.suffix.lower() == ".json" and entry.is_file() and not entry.is_symlink():
                    candidates.append(f"{folder}/{entry.name}")
    return candidates


def discover_projects(workspace_base: str | Path) -> ProjectDiscovery:
    """Read-only discovery of schema-1 projects inside a workspace."""
    base = Path(workspace_base).expanduser().resolve()
    ws_id = workspace_identity(base)
    records: list[ProjectRecord] = []
    invalid: list[tuple[str, str]] = []
    seen_ids: dict[str, int] = {}

    for rel in _candidate_project_paths(base):
        try:
            data = load_project(base, rel)
            if data is None:
                continue
            pid = data["project_id"]
            seen_ids[pid] = seen_ids.get(pid, 0) + 1
            records.append(
                ProjectRecord(
                    project_id=pid,
                    relative_path=rel,
                    question=data["question"],
                    mode=data["mode"],
                    project_sha256=material_project_sha(data),
                    materials=tuple(data["materials"]),
                    venue_profile=str(data.get("venue_profile") or ""),
                    cutoff=str(data.get("cutoff") or ""),
                    study_intent=str(data.get("study_intent") or ""),
                )
            )
        except Exception as exc:  # noqa: BLE001
            invalid.append((rel, f"{type(exc).__name__}: {exc}"))

    duplicates = tuple(sorted(pid for pid, count in seen_ids.items() if count > 1))
    records.sort(key=lambda r: (r.project_id, r.relative_path))
    return ProjectDiscovery(
        workspace_id=ws_id,
        projects=tuple(records),
        duplicate_project_ids=duplicates,
        invalid_files=tuple(invalid),
    )


def _read_frozen_project(run_dir: Path) -> tuple[dict | None, str]:
    try:
        path = unlinked(run_dir, "research/project.json")
        if not path.is_file():
            return None, ""
        data = validate_project(json_bytes(read_bytes(path)))
        return data, material_project_sha(data)
    except READ_ERRORS + (PermissionError,):
        pass
    return None, ""


def _frozen_inventory(run_dir: Path, project: dict) -> tuple[dict, ...]:
    """Verify the recorded manifest, even if the current sources have since changed."""
    raw = json_bytes(read_bytes(unlinked(run_dir, "research/inventory.json")))
    if (not isinstance(raw, dict) or type(raw.get("schema")) is not int or raw["schema"] != 1
            or raw.get("project_sha256") != material_project_sha(project)
            or raw.pop("sha256", None) != sha(raw) or not isinstance(raw.get("materials"), list)
            or len(raw["materials"]) != len(project["materials"])):
        raise ValueError("Unverified frozen inventory.")
    for item, source in zip(raw["materials"], project["materials"]):
        snapshot = "research/materials/" + source["id"] + Path(source["path"]).suffix.lower()
        if (not isinstance(item, dict) or item.get("snapshot") != snapshot
                or type(item.get("bytes")) is not int or not 0 <= item["bytes"] <= WS.MAX_READ_BYTES
                or not isinstance(item.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
                or {k: v for k, v in item.items() if k not in {"sha256", "bytes", "snapshot"}} != source):
            raise ValueError("Frozen source does not match its project.")
    return tuple(raw["materials"])


def _checked_snapshot(run_dir: Path, item: dict) -> bytes:
    data = read_bytes(unlinked(run_dir, item["snapshot"]))
    if len(data) != item["bytes"] or sha(data) != item["sha256"]:
        raise ValueError("Saved source has changed. The original evidence cannot be verified.")
    return data


def _read_open_issues(run_dir: Path) -> int:
    try:
        path = unlinked(run_dir, "08d_article_audit.json")
        if not path.is_file():
            return 0
        data = json_bytes(read_bytes(path))
        if isinstance(data, dict) and isinstance(data.get("issues"), int):
            return max(0, data["issues"])
    except READ_ERRORS + (PermissionError,):
        pass
    return 0


def _extract_run_workspace_id(run_dir: Path, resume_meta: dict | None) -> str:
    saved_id = (resume_meta or {}).get("workspace_id")
    saved_id = saved_id.strip() if isinstance(saved_id, str) else ""
    try:
        manifest_path = unlinked(run_dir, "run.json")
        if manifest_path.is_file():
            with manifest_path.open("rb") as stream:
                raw = stream.read(128 * 1024 + 1)
            if len(raw) <= 128 * 1024:
                manifest = json_bytes(raw)
                if not isinstance(manifest, dict):
                    return ""
                ws_id = manifest.get("workspace_id")
                if isinstance(ws_id, str) and ws_id.strip():
                    return "" if saved_id and saved_id != ws_id.strip() else ws_id.strip()
    except READ_ERRORS:
        return ""
    return saved_id


def _scan_run_dirs(base: Path) -> list[Path]:
    runs_root = base / "runs"
    if not runs_root.is_dir() or runs_root.is_symlink():
        return []
    out: list[Path] = []
    for entry in sorted(runs_root.iterdir(), key=lambda p: p.name):
        if entry.is_dir() and not entry.is_symlink():
            if any((entry / name).exists() for name in ("run.json", "run_header.json", "context/resume.json", "context/checkpoint.json")):
                out.append(entry)
    return out


def link_workspace_runs(
    workspace_base: str | Path,
    discovery: ProjectDiscovery | None = None,
) -> tuple[dict[str, tuple[LinkedRunRecord, ...]], tuple[LinkedRunRecord, ...]]:
    """Link verified runs to their projects; keep unverified/legacy runs read-only."""
    base = Path(workspace_base).expanduser().resolve()
    disc = discovery or discover_projects(base)
    by_id: dict[str, ProjectRecord] = {
        p.project_id: p
        for p in disc.projects
        if p.project_id not in disc.duplicate_project_ids
    }
    linked: dict[str, list[LinkedRunRecord]] = {pid: [] for pid in by_id}
    unlinked_runs: list[LinkedRunRecord] = []

    current_hashes: dict[str, str] = {}
    for run_dir in _scan_run_dirs(base):
        rel_dir = run_dir.relative_to(base).as_posix()
        try:
            header = read_run_header(run_dir, allow_large=True, detail=True)
        except Exception:  # noqa: BLE001
            header = {}
        resume_meta = read_resume_metadata(run_dir, allow_large=False)
        frozen_proj, frozen_sha = _read_frozen_project(run_dir)
        run_ws_id = _extract_run_workspace_id(run_dir, resume_meta)

        run_id = str(header.get("run_id") or (resume_meta or {}).get("run_id") or run_dir.name)
        header_pid = str(header.get("project_id") or "")
        frozen_pid = str((frozen_proj or {}).get("project_id") or "")
        project_id = frozen_pid or header_pid

        usage = header.get("usage") if isinstance(header.get("usage"), dict) else {}
        pending = tuple(str(g) for g in (header.get("pending_gates") or ()))
        if not pending and isinstance(resume_meta, dict):
            prog = resume_meta.get("progress") if isinstance(resume_meta.get("progress"), dict) else {}
            gates = prog.get("pending_gates")
            pending = tuple(str(g) for g in gates) if isinstance(gates, list) else ()

        resumable = bool(resume_meta) and str(header.get("execution_status") or "") not in ("complete", "ok")
        open_issues = _read_open_issues(run_dir)

        read_only_reason = ""
        if not disc.workspace_id:
            read_only_reason = "workspace_missing_identity"
        elif not run_ws_id:
            read_only_reason = "run_missing_workspace_id"
        elif run_ws_id != disc.workspace_id:
            read_only_reason = "workspace_id_mismatch"
        elif not project_id:
            read_only_reason = "run_missing_project_id"
        elif project_id in disc.duplicate_project_ids:
            read_only_reason = "duplicate_project_id"
        elif project_id not in by_id:
            read_only_reason = "unknown_project_id"
        elif header_pid and frozen_pid and header_pid != frozen_pid:
            read_only_reason = "frozen_project_id_mismatch"

        inventory = ()
        if not read_only_reason:
            if not frozen_proj:
                read_only_reason = "missing_frozen_project"
            elif (resume_meta or {}).get("run_id", run_id) != run_id:
                read_only_reason = "conflicting_run_id"
            else:
                try:
                    inventory = _frozen_inventory(run_dir, frozen_proj)
                except READ_ERRORS:
                    read_only_reason = "unverified_inventory"
        current_proj = by_id.get(project_id) if not read_only_reason else None
        matches = bool(current_proj and frozen_sha == current_proj.project_sha256)
        if matches:
            for item in inventory:
                rel = item["path"]
                if rel not in current_hashes:
                    try:
                        current_hashes[rel] = sha(read_bytes(unlinked(base, rel)))
                    except READ_ERRORS:
                        current_hashes[rel] = ""
                if current_hashes[rel] != item["sha256"]:
                    matches = False
                    break
        record = LinkedRunRecord(
            run_id=run_id,
            rel_dir=rel_dir,
            ts=str(header.get("ts") or ""),
            question=str(header.get("question") or ""),
            execution_status=str(header.get("execution_status") or "unknown"),
            readiness_state=str((header.get("readiness") or {}).get("state") or "needs_review"),
            pending_gates=pending,
            open_issues=open_issues,
            confirmed_http_attempts=usage.get("confirmed_http_attempts"),
            actual_tokens=usage.get("actual_tokens"),
            usage_complete=bool(usage.get("usage_complete", False)),
            has_report=bool(header.get("has_report", False)),
            report_sha256=str(header.get("report_sha256") or ""),
            project_id=project_id,
            project_sha256=frozen_sha,
            project_matches_current=matches,
            inventory=inventory,
            resumable=resumable and not read_only_reason,
            read_only_reason=read_only_reason,
        )
        if read_only_reason:
            unlinked_runs.append(record)
        else:
            linked[project_id].append(record)

    for pid in linked:
        linked[pid].sort(key=lambda r: (r.ts, r.run_id), reverse=True)
    unlinked_runs.sort(key=lambda r: (r.ts, r.run_id), reverse=True)
    return {pid: tuple(rows) for pid, rows in linked.items()}, tuple(unlinked_runs)


def _extract_doi(data: bytes, fmt: str) -> str:
    if fmt not in ("text", "json", "jsonl"):
        return ""
    try:
        snippet = data[:65536].decode("utf-8-sig", errors="ignore")
    except Exception:  # noqa: BLE001
        return ""
    match = _DOI_RE.search(snippet)
    return match.group(1).rstrip(".,;)").lower() if match else ""


def _granted_recipients_for_hash(store: dict, digest: str) -> tuple[str, ...]:
    if not digest:
        return ()
    recipients = sorted(
        {
            g["recipient"]
            for g in store.get("grants", [])
            if g.get("scope") == "provider"
            and g.get("artifact", {}).get("sha256") == digest
            and SHARING._active(store, g)
        }
    )
    return tuple(recipients)


def build_project_library(
    workspace_base: str | Path,
    project: ProjectRecord,
    linked_runs: tuple[LinkedRunRecord, ...],
    *,
    recipient: str = "",
) -> tuple[LibraryEntry, ...]:
    """Build content-fingerprinted source library with historical versions and sharing state."""
    base = Path(workspace_base).expanduser().resolve()
    try:
        store, _ = SHARING_STORE.read_store(base)
    except Exception:  # noqa: BLE001
        store = SHARING.empty_store()

    # Track versions per source_id: sha256 -> {bytes, runs, is_current, stored_locally}
    meta: dict[str, dict] = {}
    versions_by_source: dict[str, dict[str, dict]] = {}

    for entry in project.materials:
        sid = entry["id"]
        meta[sid] = {
            "role": entry["role"],
            "path": entry["path"],
            "format": entry["format"],
            "doi": "",
            "declared": True,
            "current_sha256": "",
            "missing": False,
        }
        versions_by_source.setdefault(sid, {})
        try:
            path = unlinked(base, entry["path"])
            if path.is_file():
                raw = read_bytes(path)
                digest = sha(raw)
                meta[sid]["current_sha256"] = digest
                meta[sid]["doi"] = _extract_doi(raw, entry["format"])
                versions_by_source[sid][digest] = {
                    "bytes": len(raw),
                    "runs": [],
                    "is_current": True,
                    "stored_locally": True,
                    "doi": meta[sid]["doi"],
                    "format": entry["format"],
                    "verified": [],
                }
            else:
                meta[sid]["missing"] = True
        except Exception:  # noqa: BLE001
            meta[sid]["missing"] = True

    # Collect historical frozen versions across verified runs of this project.
    for run in linked_runs:
        run_dir = unlinked(base, run.rel_dir)
        for item in run.inventory:
            sid = item["id"]
            digest = item["sha256"]
            if sid not in meta:
                meta[sid] = {
                    "role": str(item.get("role") or "reference"),
                    "path": str(item.get("path") or ""),
                    "format": str(item.get("format") or "text"),
                    "doi": "",
                    "declared": False,
                    "current_sha256": "",
                    "missing": False,
                }
            bucket = versions_by_source.setdefault(sid, {})
            rec = bucket.setdefault(digest, {
                "bytes": item["bytes"], "runs": [], "is_current": digest == meta[sid]["current_sha256"],
                "stored_locally": False, "verified": [], "format": item["format"], "doi": "",
            })
            try:
                data = _checked_snapshot(run_dir, item)
            except READ_ERRORS:
                pass
            else:
                rec["stored_locally"] = True
                rec["verified"].append(run.run_id)
                rec["doi"] = _extract_doi(data, item["format"])
                if not meta[sid]["declared"] and not meta[sid]["doi"]:
                    meta[sid]["doi"] = rec["doi"]
            if run.run_id not in rec["runs"]:
                rec["runs"].append(run.run_id)

    entries: list[LibraryEntry] = []
    for sid in sorted(meta):
        info = meta[sid]
        v_map = versions_by_source.get(sid, {})
        version_objs: list[SourceVersion] = []
        for digest in sorted(v_map, key=lambda h: (not v_map[h]["is_current"], h)):
            v = v_map[digest]
            recipients = _granted_recipients_for_hash(store, digest)
            version_objs.append(
                SourceVersion(
                    sha256=digest,
                    bytes=v["bytes"],
                    seen_in_runs=tuple(sorted(v["runs"])),
                    is_current=bool(v["is_current"]),
                    stored_locally=bool(v["stored_locally"]),
                    granted_for_recipient=bool(recipient and recipient in recipients),
                    granted_recipients=recipients,
                    verified_runs=tuple(sorted(v["verified"])),
                    format=v["format"],
                    doi=v["doi"],
                )
            )

        historical_hashes = {v.sha256 for v in version_objs if v.seen_in_runs}
        current_sha = info["current_sha256"]
        if not info["declared"]:
            status = "historical_only"
            needs_recheck = False
        elif info["missing"]:
            status = "missing"
            needs_recheck = True
        elif historical_hashes and current_sha not in historical_hashes:
            status = "modified"
            needs_recheck = True
        else:
            status = "ok"
            needs_recheck = False

        if any(set(v.seen_in_runs) != set(v.verified_runs) for v in version_objs):
            needs_recheck = True
        entries.append(
            LibraryEntry(
                source_id=sid,
                role=info["role"],
                path=info["path"],
                format=info["format"],
                doi=info["doi"],
                status=status,
                needs_recheck=needs_recheck,
                current_sha256=current_sha,
                versions=tuple(version_objs),
            )
        )
    # Keep each source identity for citations. Only annotate duplicates, never merge their notes.
    by_content: dict[str, set[str]] = {}
    by_doi: dict[str, set[str]] = {}
    for entry in entries:
        if entry.current_sha256:
            by_content.setdefault(entry.current_sha256, set()).add(entry.source_id)
        if entry.doi:
            by_doi.setdefault(entry.doi, set()).add(entry.source_id)
    grouped = []
    for entry in entries:
        identical = by_content.get(entry.current_sha256, set()) - {entry.source_id}
        related = by_doi.get(entry.doi, set()) - identical - {entry.source_id}
        grouped.append(replace(entry, same_content=tuple(sorted(identical)), same_doi=tuple(sorted(related))))
    return tuple(grouped)


def read_library_version(base: Path, workspace_id: str, project_id: str, source_id: str,
                         digest: str, *, current: bool) -> tuple[bytes, str]:
    """Resolve from authoritative files, never a path supplied by the workspace index."""
    base = Path(base).resolve()
    discovery = discover_projects(base)
    if discovery.workspace_id != workspace_id or project_id in discovery.duplicate_project_ids:
        raise ValueError("Workspace or project changed. Refresh the library.")
    project = next((p for p in discovery.projects if p.project_id == project_id), None)
    if not project:
        raise ValueError("Project is no longer available.")
    if current:
        entry = next((e for e in project.materials if e["id"] == source_id), None)
        if entry:
            data = read_bytes(unlinked(base, entry["path"]))
            if sha(data) == digest:
                return data, entry["format"]
        raise ValueError("The current file changed. Refresh the library.")
    linked, _ = link_workspace_runs(base, discovery)
    for run in linked.get(project_id, ()):
        for item in run.inventory:
            if item["id"] == source_id and item["sha256"] == digest:
                try:
                    return _checked_snapshot(unlinked(base, run.rel_dir), item), item["format"]
                except READ_ERRORS:
                    continue
    raise ValueError("Saved version missing or changed. The original evidence cannot be verified.")


def build_project_overview(
    workspace_base: str | Path,
    project: ProjectRecord,
    linked_runs: tuple[LinkedRunRecord, ...],
    *,
    recipient: str = "",
) -> ProjectOverview:
    """Assemble the R1 project overview with prioritized next action and budget status."""
    base = Path(workspace_base).expanduser().resolve()
    ws_id = workspace_identity(base)
    library = build_project_library(base, project, linked_runs, recipient=recipient)
    latest = linked_runs[0] if linked_runs else None

    gate_run = next((r for r in linked_runs if r.pending_gates), None)
    resumable_run = next((r for r in linked_runs if r.resumable), None)
    if gate_run is not None:
        next_action, next_run_id = "approve_gate", gate_run.run_id
    elif resumable_run is not None:
        next_action, next_run_id = "resume_run", resumable_run.run_id
    elif latest is not None and (latest.open_issues > 0 or latest.readiness_state == "needs_review"):
        next_action, next_run_id = "review_issues", latest.run_id
    else:
        next_action, next_run_id = "setup", ""

    if latest is not None:
        budget_summary = {
            "confirmed_http_attempts": latest.confirmed_http_attempts,
            "actual_tokens": latest.actual_tokens,
            "usage_complete": latest.usage_complete,
        }
        open_issues = latest.open_issues
    else:
        budget_summary = {
            "confirmed_http_attempts": 0,
            "actual_tokens": 0,
            "usage_complete": True,
        }
        open_issues = 0

    return ProjectOverview(
        workspace_id=ws_id,
        project=project,
        linked_runs=linked_runs,
        latest_run=latest,
        library=library,
        open_issues_count=open_issues,
        next_action=next_action,
        next_action_run_id=next_run_id,
        budget_summary=budget_summary,
        draft=project_draft_summary(base, project),
    )


def rebuild_workspace_index(
    workspace_base: str | Path,
    *,
    recipient: str = "",
    write_cache: bool = True,
) -> dict:
    """Rebuild the purely derived workspace index from canonical files on disk."""
    base = Path(workspace_base).expanduser().resolve()
    discovery = discover_projects(base)
    linked_map, unlinked_runs = link_workspace_runs(base, discovery)

    overviews: dict[str, dict] = {}
    for proj in discovery.projects:
        if proj.project_id in discovery.duplicate_project_ids:
            continue
        ov = build_project_overview(
            base,
            proj,
            linked_map.get(proj.project_id, ()),
            recipient=recipient,
        )
        overviews[proj.project_id] = ov.to_dict()

    payload = {
        "schema": INDEX_SCHEMA,
        "recipient": recipient,
        "workspace_id": discovery.workspace_id,
        "duplicate_project_ids": list(discovery.duplicate_project_ids),
        "invalid_files": [{"path": p, "error": err} for p, err in discovery.invalid_files],
        "projects": overviews,
        "unlinked_read_only": [r.to_dict() for r in unlinked_runs],
    }
    payload["sha256"] = sha(payload)

    if write_cache:
        WS.atomic_write(unlinked(base, INDEX_FILE), canonical(payload), base=base)
    return payload


def load_workspace_index(workspace_base: str | Path, *, recipient: str = "") -> dict:
    """Never let a valid cache checksum mask edits or revoked grants on disk."""
    base = Path(workspace_base).expanduser().resolve()
    current = rebuild_workspace_index(base, recipient=recipient, write_cache=False)
    try:
        path = unlinked(base, INDEX_FILE)
        raw = canonical(current)
        if not path.is_file() or read_bytes(path) != raw:
            WS.atomic_write(path, raw, base=base)
    except READ_ERRORS:
        # Search is also available in a read-only workspace, or with a damaged cache.
        pass
    return current


def save_project_note(
    workspace_base: str | Path,
    *,
    project_id: str,
    target_kind: str,
    target_id: str,
    version_sha256: str,
    text: str,
    expected_workspace_id: str = "",
) -> dict:
    """Persist a local note bound to (workspace_id, project_id, target, version_sha256)."""
    base = Path(workspace_base).expanduser().resolve()
    ws_id = workspace_identity(base)
    if not ws_id:
        raise ValueError("Workspace identity is required before saving notes.")
    if not project_id or not target_kind or not target_id or not version_sha256:
        raise ValueError("Project, target and version hash are required for notes.")
    body = text.strip()
    if not body:
        raise ValueError("Note text cannot be empty.")

    record = {
        "id": uuid4().hex,
        "workspace_id": ws_id,
        "project_id": project_id,
        "target_kind": target_kind,
        "target_id": target_id,
        "version_sha256": version_sha256,
        "text": body,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with WS.metadata_update(base):
        if (expected_workspace_id and ws_id != expected_workspace_id) or workspace_identity(base) != ws_id:
            raise ValueError("Workspace changed. Reopen the library.")
        notes = load_project_notes(base, strict=True)
        envelope = {"schema": NOTES_SCHEMA, "workspace_id": ws_id, "notes": [*notes, record]}
        raw = canonical(envelope)
        if len(raw) > WS.MAX_READ_BYTES:
            raise ValueError("Note history is full.")
        WS.atomic_write(unlinked(base, NOTES_FILE), raw, base=base)
    return record


def load_project_notes(
    workspace_base: str | Path,
    *,
    project_id: str | None = None,
    version_sha256: str | None = None,
    strict: bool = False,
) -> list[dict]:
    """Read local notes matching the current workspace identity (and optional project/version)."""
    base = Path(workspace_base).expanduser().resolve()
    ws_id = workspace_identity(base)
    try:
        path = unlinked(base, NOTES_FILE)
        if not path.is_file():
            return []
        envelope = json_bytes(read_bytes(path))
        if (
            not isinstance(envelope, dict)
            or envelope.get("schema") != NOTES_SCHEMA
            or (ws_id and envelope.get("workspace_id") != ws_id)
            or not isinstance(envelope.get("notes"), list)
            or any(not isinstance(n, dict) or n.get("workspace_id") != ws_id for n in envelope["notes"])
        ):
            raise ValueError("Note history is invalid or belongs to another workspace.")
        rows = [n for n in envelope["notes"] if isinstance(n, dict) and (not ws_id or n.get("workspace_id") == ws_id)]
        if project_id is not None:
            rows = [n for n in rows if n.get("project_id") == project_id]
        if version_sha256 is not None:
            rows = [n for n in rows if n.get("version_sha256") == version_sha256]
        return rows
    except (OSError, ValueError, TypeError):
        if strict:
            raise
        return []
