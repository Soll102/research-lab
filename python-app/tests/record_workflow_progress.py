"""Append an opt-in, aggregate-only QA receipt to the shared development log."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python-app"))
from core import atomic_io, run_record, run_summary
from core.research_project import unlinked

LOG = ROOT / "docs/WORKFLOW_PROGRESS.md"
END = "<!-- end-qa-receipts -->"


def receipt(folder: Path, label: str, revision: str) -> str:
    if not re.fullmatch(r"(?:paper|survey|qa)[0-9]{1,6}", label):
        raise ValueError("Use an anonymous QA label such as paper4, survey1 or qa12")
    if not re.fullmatch(r"[0-9a-f]{7,40}", revision):
        raise ValueError("Expected the tested Git revision")
    manifest = run_record.read_manifest(unlinked(folder, "run.json"))
    if "commit_sequence" not in manifest:
        raise ValueError("A content-bound run receipt is required")
    run_record.verify_report(folder, manifest)
    summary = run_summary.read_run_summary(
        {"run.json": manifest}, document_sha256=manifest.get("report_sha256"))
    if summary.errors:
        raise ValueError("Run metadata is inconsistent. Review it before recording progress.")
    audit = manifest.get("article_audit")
    issues = audit.get("issues") if isinstance(audit, dict) else None
    draft = summary.readiness.state if manifest.get("has_report") else "chưa có"
    counts = (summary.usage.confirmed_http_attempts, summary.usage.actual_tokens, issues)
    metrics = " | ".join(f"{n:,}".replace(",", ".") if type(n) is int and n >= 0 else "—" for n in counts)
    # Summary states are normalized enums. Never print labels, paths, prompts,
    # error messages or other free text originating in the workspace.
    marker = f"<!-- receipt-{manifest['commit_id']} -->"
    return f"| {label} | `{revision}` | {summary.execution_status} | {draft} | {metrics} | {marker}"


def append_once(row: str, log: Path = LOG) -> bool:
    data = log.read_text(encoding="utf-8")
    marker = row[row.rindex("<!-- receipt-"):]
    if marker in data:
        return False
    if data.count(END) != 1:
        raise ValueError("Expected one QA table in the workflow log")
    atomic_io.atomic_write(log, data.replace(END, row + "\n" + END).encode("utf-8"))
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("label")
    parser.add_argument("revision")
    parser.add_argument("--append", action="store_true")
    args = parser.parse_args()
    row = receipt(args.folder, args.label, args.revision)
    if args.append:
        print("Recorded" if append_once(row) else "Already recorded")
    print(row)
