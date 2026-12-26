"""Local, version-specific bibliography bindings and editable LaTeX draft copies."""
from __future__ import annotations

from pathlib import Path
import tempfile

from . import crew_imported_citations, crew_latex, crew_metadata, crew_polish, draft_formats
from . import manuscript_reviewer, project_results, workspace
from .research_project import canonical, json_bytes, read_bytes, sha, unlinked
from .writing_assistant import DraftVersionStore


def verify(base, path, version):
    """Check both saved version history and the current approval for imported tables."""
    imported, _, _ = manuscript_reviewer.load_manuscript_and_sources(base, path)
    if path.lower().endswith(".pdf"):
        raise ValueError("Text-layer PDF is available for read-only review.")
    store = DraftVersionStore.for_manuscript(base, path, imported)
    current = store.get_version(version["version_id"])
    if current != version or sha(version["content"].encode("utf-8")) != version["sha256"]:
        raise ValueError("This version changed. Reopen the draft before exporting.")
    project_results.verify_draft(base, path, version["content"])
    return store


def _source_path(base, path, version, initial):
    identity = sha([path, initial, version["version_id"], version["sha256"]])
    return unlinked(base, f".labs-bibliography/{identity}.json")


def _load_catalog(data):
    records, fmt = crew_imported_citations.parse_material(data.decode("utf-8-sig"))
    if not fmt or not records or len(records) > 2000:
        raise ValueError("Choose a bibliography with 1–2,000 BibTeX, RIS or structured JSON records.")
    papers, known = [], set()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("Invalid bibliography record.")
        paper = crew_metadata.normalize(row)
        key = (paper.get("id") or paper.get("doi") or paper.get("title") or "").casefold()
        if not key or not paper.get("title") or key in known:
            raise ValueError("Each reference needs a title and a distinct citation identity.")
        papers.append(paper)
        known.add(key)
    return papers


def _validate_indices(text, papers):
    cited = crew_latex.indices(text)
    for index in cited:
        if not 1 <= index <= len(papers) or not papers[index - 1].get("title"):
            raise ValueError(f"Attach a bibliography with a titled entry for citation [{index}].")
    return cited


def inspect_catalog(data, version):
    papers = _load_catalog(data)
    return [(i, papers[i - 1]["title"]) for i in _validate_indices(version["content"], papers)]


def bind(base, path, version, bib_path, expected_digest):
    """Record only location and hash. A revised file must be inspected again."""
    with workspace.metadata_update(base):
        store = verify(base, path, version)
        data = read_bytes(unlinked(base, bib_path))
        if sha(data) != expected_digest:
            raise ValueError("Bibliography changed since preview.")
        referenced = inspect_catalog(data, version)
        if not referenced:
            raise ValueError("There are no numbered citations in this version.")
        target = _source_path(base, path, version, store.versions[0]["sha256"])
        record = {"schema": 1, "path": bib_path, "sha256": expected_digest, "draft": version["sha256"],
                  "version": version["version_id"], "citations": [i for i, _ in referenced]}
        workspace.atomic_write(target, canonical(record), base=base)


def _resolve(base, path, version, store):
    text = version["content"]
    indices = crew_latex.indices(text)
    parts = Path(path).parts
    is_run = len(parts) == 3 and parts[0] == "runs" and parts[-1] in draft_formats.DRAFTS.values()
    root = unlinked(base, f"runs/{parts[1]}") if is_run else unlinked(base, path).parent
    if not indices:
        return [], root, is_run
    # A catalog can follow edits that leave every citation index unchanged.
    versions = store.versions
    for prior in reversed(versions[:int(version["version_id"][1:])]):
        if crew_latex.indices(prior["content"]) != indices:
            break
        target = _source_path(base, path, prior, versions[0]["sha256"])
        if not target.exists():
            continue
        record = json_bytes(read_bytes(target))
        if (not isinstance(record, dict) or record.get("schema") != 1 or record.get("draft") != prior["sha256"]
                or record.get("version") != prior["version_id"] or record.get("citations") != indices):
            raise ValueError("Bibliography binding is invalid. Attach the intended file again.")
        data = read_bytes(unlinked(base, record["path"]))
        if sha(data) != record["sha256"]:
            raise ValueError("Bibliography changed. Inspect and attach the new version first.")
        return _load_catalog(data), root, is_run
    return draft_formats._registry(root) if is_run else [], root, is_run


def _plan(base, path, version, *, latex):
    store = verify(base, path, version)
    text = version["content"]
    papers, root, is_run = _resolve(base, path, version, store)
    cited = _validate_indices(text, papers)
    figures = {}
    if latex:
        if is_run:
            draft_formats._check_science(root, text)
        elif "<!-- labs-table:" in text:
            raise ValueError("Open the original run to verify this results table.")
        figures = dict(draft_formats._figure_hashes(root, text))
    elif not cited:
        raise ValueError("There are no numbered citations to export.")
    return papers, cited, root, figures


def blocked_reason(base, path, version, fmt):
    try:
        _plan(base, path, version, latex=fmt == "zip")
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError) as exc:
        return str(exc)
    return ""


def render(base, path, version, fmt):
    if fmt not in ("bib", "ris", "zip"):
        raise ValueError("Unsupported export format.")
    plan = _plan(base, path, version, latex=fmt == "zip")
    papers, cited, root, figures = plan
    if fmt == "zip":
        with tempfile.TemporaryDirectory(prefix="labs-tex-") as directory:
            folder = Path(directory) / "draft"
            generated = crew_latex.export_project(version["content"], papers, folder, "plain", figure_base=root)
            manifest = generated["manifest"]
            if (manifest["source_report_sha256"] != version["sha256"]
                    or manifest["source_figure_hashes"] != figures):
                raise ValueError("The source draft or a figure changed during export.")
            data = crew_latex.project_bytes(folder)
    else:
        renderer = crew_polish.to_bibtex if fmt == "bib" else crew_polish.to_ris
        data = renderer(papers, cited).encode("utf-8")
    if plan != _plan(base, path, version, latex=fmt == "zip"):
        raise ValueError("The source or bibliography changed during export.")
    return data
