"""Read-only verification of frozen benchmark generation and attempt records."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
import platform
from pathlib import Path, PurePosixPath
import re

PRODUCTION_FIELDS = frozenset({"model", "words", "requests", "max_tokens", "step_seconds", "minutes",
                              "research_cutoff", "budget_mode", "section_words", "max_papers"})
MAX_BYTES = 32 * 1024 * 1024


def identity_sha256(identity: dict) -> str:
    return hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf8")).hexdigest()


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generation_identity(app: Path, harness: Path, production_config: dict) -> dict:
    unknown = set(production_config) - PRODUCTION_FIELDS
    if unknown:
        raise ValueError("Unknown production config fields; credentials and evaluator settings are excluded")
    dependencies = {}
    for name in ("requests", "PySide6", "Markdown", "Pygments", "python-dotenv"):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = None
    return {"schema": 1, "core": {p.name: file_sha(p) for p in sorted((Path(app) / "core").glob("*.py"))},
            "harness": {"name": Path(harness).name, "sha256": file_sha(Path(harness))},
            "environment": {"python": platform.python_version(), "implementation": platform.python_implementation(),
                            "dependencies": dependencies},
            "production_config": json.loads(json.dumps(production_config, allow_nan=False))}


def safe_path(root: Path, relative: str) -> Path:
    if (not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative
            or relative.startswith("/") or any(p in ("", ".", "..") for p in relative.split("/"))):
        raise ValueError("Unsafe artifact path")
    parts = PurePosixPath(relative).parts
    path = root
    for part in parts:
        path = path / part
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("Linked artifact path")
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Artifact escapes run root")
    return path


def read_json(root: Path, relative: str):
    path = safe_path(root, relative)
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Artifact exceeds read limit")
        return json.loads(data.decode("utf-8-sig"), parse_constant=lambda x: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"Invalid {relative}: {exc}") from exc


def preflight_run(root: Path, *, allow_legacy=False) -> dict:
    """Verify every scored row before a caller can write or access credentials.

    This detects inconsistent/tampered artifacts; hashes are not signatures and
    cannot authenticate a bundle deliberately rewritten in its entirety.
    Historical code identities remain valid for descriptive inspection. Resume
    additionally compares the generation identity against the current runtime.
    """
    root = Path(root).absolute()
    if root.is_symlink() or (hasattr(root, "is_junction") and root.is_junction()):
        raise ValueError("Linked run root")
    result = read_json(root, "results.json")
    if not isinstance(result, dict) or not isinstance(result.get("manifest"), dict):
        raise ValueError("Results need a manifest")
    manifest = result["manifest"]
    if manifest.get('track') not in ('writing', 'discovery', 'pipeline'):
        raise ValueError('Invalid benchmark track')
    schema = manifest.get("schema")
    if schema not in (1, 2) or type(schema) is not int or (schema != 2 and not allow_legacy):
        raise ValueError("Legacy provenance requires explicit read-only/descriptive inspection")
    if read_json(root, "manifest.json") != manifest:
        raise ValueError("Saved manifests disagree")
    from .benchmark import dataset, digest
    # Validate paths before dataset() opens them.
    for name in ("cases.json", "corpus.json"):
        safe_path(root, "inputs/" + name)
        read_json(root, "inputs/" + name)
    try:
        suite, _, dataset_hashes = dataset(root / "inputs")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid frozen dataset schema") from exc
    if dataset_hashes != manifest.get("dataset"):
        raise ValueError("Frozen dataset hashes changed")
    selected = manifest.get("case_ids")
    known = {c["id"] for c in suite["cases"]}
    if (not isinstance(selected, list) or not selected or any(not isinstance(c, str) for c in selected)
            or len(selected) != len(set(selected)) or not set(selected) <= known):
        raise ValueError("Unknown or duplicate selected case IDs")
    rows = result.get("cases")
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("Invalid result rows")
    ids = [r.get("id") for r in rows]
    if any(not isinstance(s, str) for s in ids) or len(ids) != len(set(ids)) or not set(ids) <= set(selected):
        raise ValueError("Duplicate, unknown or unselected result IDs")
    if ids != [s for s in selected if s in ids]:
        raise ValueError("Result order differs from selected order")
    pending = [s for s in selected if s not in ids]
    if schema == 2:
        if manifest.get("suite_status") not in ("in_progress", "complete"):
            raise ValueError("Suite status is missing")
        if pending and manifest["suite_status"] == "complete":
            raise ValueError("Complete suite is missing scored rows")
        generation = manifest.get("generation")
        if not isinstance(generation, dict) or identity_sha256(generation) != manifest.get("generation_sha256"):
            raise ValueError("Generation identity hash mismatch")
        if not isinstance(manifest.get('production_config'), dict):
            raise ValueError('Invalid production config')
        if generation.get("production_config") != manifest.get("production_config"):
            raise ValueError("Production config identity mismatch")
        if set(manifest.get("production_config", {})) - PRODUCTION_FIELDS:
            raise ValueError("Unknown production config fields")
        for key in ('max_tokens', 'requests'):
            if type(manifest['production_config'].get(key)) is not int or manifest['production_config'][key] <= 0:
                raise ValueError('Invalid production config cap: ' + key)
    for row in rows:
        sid = row["id"]
        if not re.fullmatch(r"[a-z0-9-]+", sid):
            raise ValueError("Unsafe case ID")
        base = f"cases/{sid}"
        report_path = safe_path(root, base + "/benchmark_report.md")
        if not report_path.is_file() or report_path.stat().st_size > MAX_BYTES:
            raise ValueError(f"Invalid report for {sid}")
        report = report_path.read_text(encoding="utf8")
        if digest(report) != row.get("report_sha256"):
            raise ValueError(f"Assessed report changed: {sid}")
        papers = read_json(root, base + "/benchmark_papers.json")
        if not isinstance(papers, list) or any(not isinstance(p, dict) or not isinstance(p.get("id"), str) for p in papers):
            raise ValueError("Invalid source registry")
        if len({p["id"] for p in papers}) != len(papers):
            raise ValueError("Duplicate source registry identities")
        if digest(json.dumps(papers, sort_keys=True, ensure_ascii=False)) != row.get("papers_sha256"):
            raise ValueError(f"Assessed registry changed: {sid}")
        if schema == 1:
            continue
        if row.get("generation_sha256") != manifest["generation_sha256"]:
            raise ValueError("Mixed generation identity")
        relative = row.get("attempt_rel")
        attempt = safe_path(root, relative)
        if relative != base and (attempt.parent != root / base or not attempt.name.startswith("attempt-")):
            raise ValueError("Attempt must belong to the scored case")
        receipt = row.get("execution_receipt")
        if (not isinstance(receipt, dict) or receipt.get("schema") != 1
                or identity_sha256(receipt) != row.get("execution_receipt_sha256")):
            raise ValueError("Invalid execution receipt hash")
        for field, value in (("case_id", sid), ("generation_sha256", manifest["generation_sha256"]),
                             ("attempt_rel", relative), ("report_sha256", row["report_sha256"]),
                             ("papers_sha256", row["papers_sha256"])):
            if receipt.get(field) != value:
                raise ValueError("Execution receipt binding mismatch: " + field)
        if read_json(root, relative + "/execution_receipt.json") != receipt:
            raise ValueError("Frozen attempt receipt changed")
        if 'elapsed_seconds' in receipt:
            elapsed = receipt['elapsed_seconds']
            if (type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0
                    or row.get('elapsed_seconds') != elapsed):
                raise ValueError("Invalid or inconsistent production elapsed time")
        metrics = row.get("metrics")
        if not isinstance(metrics, dict) or metrics.get("status") != receipt.get("status"):
            raise ValueError("Scored status differs from frozen attempt")
        if manifest["track"] == "pipeline":
            if metrics.get("execution_status") != receipt.get("execution_status"):
                raise ValueError("Scored execution differs from frozen attempt")
            if metrics.get("completed") and receipt.get("execution_status") != "complete":
                raise ValueError("Failed/unknown execution cannot become completed")
        from core.run_budget import RunBudget
        usage = row.get("production_usage")
        RunBudget.restore(usage, deadline=None)
        if (usage["max_tokens"], usage["max_requests"]) != (manifest["production_config"]["max_tokens"],
                                                          manifest["production_config"]["requests"]):
            raise ValueError("Production caps differ from generation config")
        if usage != receipt.get("production_usage"):
            raise ValueError("Production usage differs from frozen receipt")
    return {**result, "_preflight": {"schema": schema, "generation_verified": schema == 2,
                                    "pending_case_ids": pending, "legacy_execution": "unknown" if schema == 1 else None}}
