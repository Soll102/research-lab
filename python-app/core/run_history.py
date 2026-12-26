"""Small read-only projections for browsing Labs runs.

The header is an optional cache. It cannot authorize a resume, approve a
report, change the budget, or serve as the source for a repaired index.
"""
from __future__ import annotations

import json
import stat
from pathlib import Path

from .research_project import canonical, json_bytes, sha, unlinked
from .run_record import IDENTITY_FIELDS, read_manifest, validate_manifest
from .run_summary import SUMMARY_VERSION, read_run_summary

HEADER_LIMIT = 16 * 1024
INLINE_LIMIT = 128 * 1024
RESUME_LIMIT = 64 * 1024
STATE_LIMIT = 32 * 1024 * 1024
LABEL_LIMIT = 256
# A 32,000 character project question can require six bytes per JSON escape.
QUESTION_BYTES_LIMIT = 6 * 32000 + 2
_QUESTION_FIELD = b'\n  "question": '
READ_ERRORS = (OSError, ValueError, TypeError, RecursionError, OverflowError)


def _small_record(path: Path, limit: int) -> dict:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds its size limit")
    record = json_bytes(data)
    if not isinstance(record, dict):
        raise ValueError(f"Invalid {path.name}")
    return record


def read_resume_metadata(run_dir, *, allow_large=True) -> dict | None:
    """Use the small marker first. Older runs may only have a full checkpoint."""
    if not run_dir:
        return None
    for name, limit in (("resume.json", RESUME_LIMIT), ("checkpoint.json", STATE_LIMIT)):
        try:
            path = unlinked(Path(run_dir), "context/" + name)
            size = path.stat().st_size
            if size > limit or (not allow_large and size > INLINE_LIMIT):
                continue
            value = _small_record(path, limit if allow_large else min(limit, INLINE_LIMIT))
            if type(value.get("schema")) is int and value["schema"] == 1:
                return value
        except READ_ERRORS:
            continue
    return None


def _label(question: str) -> tuple[str, bool]:
    text = " ".join(question.split())
    if len(text) <= LABEL_LIMIT:
        return text, False
    return text[:LABEL_LIMIT - 1] + "…", True


def _project(manifest: dict, *, detail=False, for_search=False) -> dict:
    summary = read_run_summary({"run.json": manifest}, document_sha256=manifest.get("report_sha256"))
    usage = summary.usage
    question = summary.question or ""
    label, shortened = _label(question)
    result = {
        "schema": 1, "summary_version": SUMMARY_VERSION,
        "run_id": summary.run_id, "attempt_id": summary.attempt_id, "commit_id": summary.commit_id,
        "question": question if detail else label, "question_truncated": shortened and not detail,
        "task_kind": summary.task_kind, "workflow": summary.workflow, "ts": summary.ts,
        "project_id": manifest.get("project_id"), "status": summary.status,
        "execution_status": summary.execution_status, "has_report": manifest.get("has_report") is True,
        "readiness": {"state": summary.readiness.state},
        "pending_gates": list(summary.pending_gates),
        "usage": {
            "confirmed_http_attempts": usage.confirmed_http_attempts,
            "reserved_requests": usage.reserved_requests,
            "actual_tokens": usage.actual_tokens,
            "usage_complete": usage.usage_complete,
        },
    }
    if detail:
        result["dir"] = manifest.get("dir")
        result["report_sha256"] = manifest.get("report_sha256")
    elif for_search and shortened:
        result["search_question"] = question
    return result


def serialize_manifest(manifest: dict) -> str:
    # A bounded prefix lets the list reject a different attempt without loading
    # any steps. The content digest is independent of JSON key order.
    identity = {key: manifest[key] for key in IDENTITY_FIELDS}
    if "question" in manifest:
        identity["question"] = manifest["question"]
    return json.dumps({**identity, **manifest}, ensure_ascii=False, indent=2, allow_nan=False)


def build_header(base: Path, manifest: dict) -> str:
    header = _project(manifest)
    if header["question_truncated"] and isinstance(manifest.get("question"), str):
        # Keep the full text in run.json only. Store the exact JSON string extent
        # so a catalog refresh never needs to scan for the end of the question.
        encoded = json.dumps(manifest["question"], ensure_ascii=False).encode("utf8")
        if len(encoded) <= QUESTION_BYTES_LIMIT:
            header.update(question_bytes=len(encoded), question_sha256=sha(encoded))
    stat = (base / "run.json").stat()
    header.update(manifest_bytes=stat.st_size, manifest_mtime_ns=stat.st_mtime_ns)
    data = canonical({**header, "sha256": sha(header)})
    if len(data) > HEADER_LIMIT:
        raise ValueError("run_header.json exceeds 16 KiB")
    return data.decode("utf-8")


def _read_search_question(source, header):
    length = header.get("question_bytes")
    if type(length) is not int or not 2 <= length <= QUESTION_BYTES_LIMIT:
        return None
    data = source.read(length)
    if len(data) != length or sha(data) != header.get("question_sha256"):
        return None
    question = json_bytes(data)
    if isinstance(question, str) and _label(question) == (header.get("question"), True):
        return question
    return None


def _regular_file_stat(path):
    """Only for fixed catalog filenames immediately inside a verified directory."""
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise PermissionError("Expected a regular, unlinked run file")
    return info


def _current_header(marker, marker_info) -> dict | None:
    try:
        path = marker.with_name("run_header.json")
        if _regular_file_stat(path).st_size > HEADER_LIMIT:
            return None
        header = _small_record(path, HEADER_LIMIT)
        digest = header.pop("sha256", None)
        if ("search_question" in header or digest != sha(header)
                or type(header.get("schema")) is not int or header["schema"] != 1
                or type(header.get("summary_version")) is not int or header["summary_version"] != SUMMARY_VERSION
                or any(not isinstance(header.get(k), str) or not header[k] for k in IDENTITY_FIELDS)):
            return None
        if (marker_info.st_size != header.get("manifest_bytes")
                or marker_info.st_mtime_ns != header.get("manifest_mtime_ns")):
            return None
        # Only the flat, string-valued identity fields are needed here. Using
        # separators avoids constructing an indented encoder for every row.
        identity = json.dumps({k: header[k] for k in IDENTITY_FIELDS},
                              ensure_ascii=False, separators=(",\n  ", ": "))
        prefix = ("{\n  " + identity[1:-1] + ",").encode("utf-8")
        if len(prefix) > 1024:
            return None
        need_question = header.get("question_truncated") and "question_bytes" in header
        if need_question:
            # Verify the field name together with the identity before reading
            # the question. Never prefetch the rest of the manifest.
            prefix += _QUESTION_FIELD
        with marker.open("rb", buffering=0) as source:
            if source.read(len(prefix)) != prefix:
                return None
            if need_question:
                question = _read_search_question(source, header)
                if question is None:
                    return None
                header["search_question"] = question
        return header
    except READ_ERRORS:
        return None


def _checkpoint_header(base: Path, allow_large: bool, detail: bool) -> dict:
    record = read_resume_metadata(base, allow_large=allow_large)
    if record is None:
        if not allow_large and (base / "context/checkpoint.json").is_file():
            return {"deferred": True}
        return {"problem": "No readable run or checkpoint metadata."}
    options = record.get("options") or {}
    progress = record.get("progress") or {}
    if not isinstance(options, dict) or not isinstance(progress, dict):
        return {"problem": "Invalid checkpoint metadata."}
    return _project({"question": record.get("question") or options.get("question"),
                     "task_kind": record.get("task_kind") or options.get("task_kind"),
                     "status": record.get("status"), "pending_gates": progress.get("pending_gates")},
                    detail=detail, for_search=True)


def read_run_header(run_dir, *, allow_large=False, detail=False) -> dict:
    """Return only display fields. Use allow_large or detail on a background worker."""
    base = Path(run_dir).absolute()
    try:
        # Resolve all ancestors once per run. Fixed leaf names cannot traverse
        # directories, and lstat rejects links and Windows reparse points.
        if base.resolve(strict=True) != base:
            raise PermissionError("Linked run directory")
        marker = base / "run.json"
        try:
            marker_info = _regular_file_stat(marker)
        except FileNotFoundError:
            return _checkpoint_header(base, allow_large or detail, detail)
        if not detail:
            header = _current_header(marker, marker_info)
            # An older header may only have a shortened label. Resolve its
            # full search text on the worker, keeping the on-disk header intact.
            if header is not None and not (allow_large and needs_question(header)):
                return header
        size = marker_info.st_size
        if size > STATE_LIMIT:
            return {"problem": "run.json exceeds 32 MiB. Open the results folder to inspect it."}
        if size > INLINE_LIMIT and not (allow_large or detail):
            return {"deferred": True}
        if size > INLINE_LIMIT:
            manifest = read_manifest(marker)
        else:
            manifest = _small_record(marker, INLINE_LIMIT)
            validate_manifest(manifest)
        projection = _project(manifest, detail=detail, for_search=True)
        if "commit_sequence" in manifest and not detail:
            projection["header_pending"] = True
        return projection
    except (RuntimeError, *READ_ERRORS) as exc:
        return {"problem": f"Cannot read saved run: {exc}"}


def catalog_paths(roots, *, limit=None, cancel=None):
    """Return a stable listing, or None if a foreground scan would span pages."""
    from .workspace import saved_run_dirs
    paths = set()
    for root in roots:
        for path in saved_run_dirs(root):
            if cancel is not None and cancel.is_set():
                return []
            paths.add(path)
            if limit is not None and len(paths) > limit:
                return None
    return sorted(paths, key=lambda p: (p.name.partition("-")[2], str(p)), reverse=True)


def load_catalog(roots, cancel):
    """Read a fresh snapshot on a worker. Queue only four batches, even for large workspaces."""
    from concurrent.futures import ThreadPoolExecutor

    paths = catalog_paths(roots, cancel=cancel)
    if not paths or cancel.is_set():
        return {}
    workers = min(4, len(paths))

    def read_batch(offset):
        result = {}
        for index in range(offset, len(paths), workers):
            if cancel.is_set():
                break
            path = paths[index]
            result[path] = read_run_header(path)
        return result

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="labs-history") as pool:
        batches = list(pool.map(read_batch, range(workers)))
    if cancel.is_set():
        return {}
    return {str(path): batches[i % workers][path] for i, path in enumerate(paths)}


def needs_question(header):
    return header.get("question_truncated") and not header.get("search_question")


def same_attempt(expected, actual):
    return all(not expected.get(key) or actual.get(key) == expected[key] for key in IDENTITY_FIELDS)


def complete_catalog(pending, cancel):
    """Read legacy or missing projections off the UI thread, one manifest at a time."""
    results = {}
    for path, expected in pending.items():
        if cancel.is_set():
            break
        header = read_run_header(path, allow_large=True)
        if not header.get("problem") and not same_attempt(expected, header):
            header = {"problem": "Saved run changed. Refresh the list."}
        results[path] = header
    return results
