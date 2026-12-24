"""Local copies of the selected Labs draft. No model, compiler or run writes."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace

from . import crew_latex, crew_polish, crew_report_contract
from .atomic_io import atomic_write
from .research_project import json_bytes, read_bytes, read_record, sha, unlinked


DRAFTS = {"original": "08_report.md", "revised": "08_report_polished.md"}
SUFFIXES = {"bib_path": ".bib", "ris_path": ".ris", "tex_path": ".zip"}


@dataclass(frozen=True)
class ExportPlan:
    run: Path
    version: str
    key: str
    template: str
    report_hash: str
    source_hash: str
    cited: tuple[int, ...]
    figures: tuple[tuple[str, str], ...]


def _registry(run):
    def read(name, default):
        path = unlinked(run, name)
        return json_bytes(read_record(path)) if path.exists() else default

    papers = read("01_papers.json", [])
    if not isinstance(papers, list):
        raise ValueError("Invalid saved paper registry.")
    inputs = read("00_workspace_inputs.json", []) if unlinked(run, crew_report_contract.FILE).exists() else []
    proxy = SimpleNamespace(dir=run, papers=papers, local_inputs=inputs)
    return crew_report_contract.registry(proxy)


def _check_science(run, report):
    from .research_export import _science
    from .research_figures import validate_figure

    contract_path = unlinked(run, "research/manuscript_contract.json")
    if not contract_path.exists():
        if "<!-- labs-table:" in report:
            raise ValueError("Missing the original results table contract.")
        return None
    contract = json_bytes(read_record(contract_path))
    registry = json_bytes(read_record(unlinked(run, "research/registry.json")))
    approval = json_bytes(read_record(unlinked(run, "research/approval.json")))
    _science(report, registry, approval, contract)
    for figure in contract.get("figures", {}).values():
        if not validate_figure(figure, registry, run)["valid"]:
            raise ValueError("Figure data could not be verified.")
    return contract["sha256"]


def _figure_hashes(run, report):
    paths = sorted(set(re.findall(r"!\[[^\]]*\]\(([^)]+)\)", report)))
    if len(paths) > 64:
        raise ValueError("Too many figures for a local source project.")
    total = 0
    for name in paths:
        path = unlinked(run, name)
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".pdf"} or not path.is_file():
            raise ValueError("Figures must be saved images or PDFs inside the run.")
        data = read_bytes(path)
        total += len(data)
        if total > 32 * 1024 * 1024:
            raise ValueError("Figure files exceed 32 MiB.")
        yield name, sha(data)


def _snapshot(run, version, report, key, template):
    if key not in SUFFIXES or version not in DRAFTS or not report.strip():
        raise ValueError("Select a saved draft and an export format.")
    run = Path(run).absolute()
    current = read_bytes(unlinked(run, DRAFTS[version])).decode("utf8")
    if current.replace("\r\n", "\n").replace("\r", "\n") != report:
        raise ValueError("Draft changed. Reopen the run before exporting.")
    papers = _registry(run)
    cited = tuple(crew_latex.indices(report))
    for index in cited:
        if not 1 <= index <= len(papers) or not papers[index - 1].get("title"):
            raise ValueError(f"Citation [{index}] has no matching titled source in this run.")
    figures, science = (), None
    if key == "tex_path":
        if template not in ("plain", "iclr", "cvpr"):
            raise ValueError("Choose Plain, ICLR or CVPR for a local LaTeX project.")
        science = _check_science(run, report)
        figures = tuple(_figure_hashes(run, report))
    elif not cited:
        raise ValueError("This draft has no numbered publication citations to export.")
    plan = ExportPlan(run, version, key, template, sha(current.encode("utf8")),
                      sha([papers, science]), cited, figures)
    return plan, papers


def prepare(run, version, report, key, template="plain"):
    return _snapshot(run, version, report, key, template)[0]


def destination(run, target, suffix):
    path = Path(target).absolute()
    if path.suffix.lower() != suffix:
        raise ValueError(f"Choose a file ending in {suffix}.")
    path = unlinked(path.parent, path.name)
    run = Path(run).resolve()
    protected = run.parent if run.parent.name in {"runs", "crew"} else run
    if path.is_relative_to(protected):
        raise PermissionError("Save the export outside the saved runs folder.")
    return path


def save(plan, report, target):
    """Recheck inputs after the native file dialog, then publish one complete copy."""
    fresh, papers = _snapshot(plan.run, plan.version, report, plan.key, plan.template)
    if fresh != plan:
        raise ValueError("Draft sources or figures changed. Reopen the run before exporting.")
    path = destination(plan.run, target, SUFFIXES[plan.key])
    if plan.key == "tex_path":
        with tempfile.TemporaryDirectory(prefix="labs-draft-") as temp:
            folder = Path(temp) / "project"
            project = crew_latex.export_project(report, papers, folder, plan.template, figure_base=plan.run)
            if project["manifest"]["source_figure_hashes"] != dict(plan.figures):
                raise ValueError("A figure changed while preparing the source project.")
            package = Path(temp) / "draft.zip"
            crew_latex.package_project(folder, package)
            data = package.read_bytes()
    else:
        render = crew_polish.to_bibtex if plan.key == "bib_path" else crew_polish.to_ris
        data = render(papers, plan.cited).encode("utf8")
    return atomic_write(path, data)
