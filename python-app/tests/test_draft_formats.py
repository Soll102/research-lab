"""Local selected-draft exports preserve the run and never invoke a provider."""
import json
from pathlib import Path
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import draft_formats as formats


@pytest.fixture
def run(tmp_path):
    folder = tmp_path / "runs" / "run-example"
    folder.mkdir(parents=True)
    papers = [{"title": "First source", "abstract": "private body"},
              {"title": "Second source", "authors": ["B. Author"], "year": 2023}]
    (folder / "01_papers.json").write_text(json.dumps(papers), encoding="utf8")
    (folder / "08_report.md").write_bytes(b"# Original\r\n\r\nPreface [1].\r\n")
    (folder / "08_report_polished.md").write_bytes(b"# Revised\n\n## Results\n\nChange [2, Table 1].\n")
    return folder


@pytest.mark.parametrize("version,expected,absent", [
    ("original", "First source", "Second source"), ("revised", "Second source", "First source")])
@pytest.mark.parametrize("key", ["bib_path", "ris_path", "tex_path"])
def test_direct_export_uses_only_selected_draft_and_cited_metadata(run, version, expected, absent, key):
    before = {p.name: p.read_bytes() for p in run.iterdir()}
    report = (run / formats.DRAFTS[version]).read_text(encoding="utf8")
    plan = formats.prepare(run, version, report, key)
    target = run.parents[1] / ("copy" + formats.SUFFIXES[key])
    formats.save(plan, report, target)
    if key == "tex_path":
        with zipfile.ZipFile(target) as source:
            assert set(source.namelist()) == {"main.tex", "references.bib", "manifest.json"}
            text = source.read("references.bib").decode()
            article = source.read("main.tex").decode()
            assert version.title() in article and r"\cite" in article
            assert "private body" not in article
    else:
        text = target.read_text(encoding="utf8")
    assert expected in text and absent not in text and "private body" not in text
    assert {p.name: p.read_bytes() for p in run.iterdir()} == before


@pytest.mark.parametrize("template,style", [("cvpr", "cvpr.sty"), ("iclr", "iclr2026_conference.sty")])
def test_source_archive_has_referenced_figures_and_styles_without_run_files(run, template, style):
    report = "# Figures\n\n![Example](example.png)\n"
    (run / "08_report.md").write_bytes(report.encode())
    (run / "example.png").write_bytes(b"test figure")
    (run / "unrelated.jpg").write_bytes(b"not requested")
    plan = formats.prepare(run, "original", report, "tex_path", template)
    assert len(plan.figures) == 1
    with zipfile.ZipFile(formats.save(plan, report, run.parents[1] / "local.zip")) as archive:
        assert style in archive.namelist() and "unrelated.jpg" not in archive.namelist()
        assert not archive.read("references.bib").strip()
        assert sum(name.startswith("figures/") for name in archive.namelist()) == 1
    (run / "example.png").write_bytes(b"other figure")
    with pytest.raises(ValueError, match="changed"):
        formats.save(plan, report, run.parents[1] / "other.zip")


@pytest.mark.parametrize("invalid", ["[0]", "[3]", "[1, XYZ]", "[4-1]", "No sources"])
def test_missing_or_unresolved_citations_do_not_produce_a_partial_bibliography(run, invalid):
    (run / "08_report.md").write_bytes(invalid.encode())
    with pytest.raises(ValueError):
        formats.prepare(run, "original", invalid, "bib_path")


def test_stale_sources_and_destinations_within_run_are_blocked(run):
    report = (run / "08_report.md").read_text(encoding="utf8")
    plan = formats.prepare(run, "original", report, "bib_path")
    with pytest.raises(PermissionError):
        formats.save(plan, report, run / "09_bibliography.bib")
    target = run.parents[1] / "copy.bib"
    target.write_bytes(b"Existing file")
    (run / "01_papers.json").write_text('[{"title":"Substitution"}]', encoding="utf8")
    with pytest.raises(ValueError, match="changed"):
        formats.save(plan, report, target)
    (run / "08_report.md").write_text("Replaced", encoding="utf8")
    with pytest.raises(ValueError, match="changed"):
        formats.save(plan, report, target)
    assert target.read_bytes() == b"Existing file"


def test_no_contract_or_escaping_image_does_not_generate_silent_output(run):
    for report in ("<!-- labs-table:results:start -->", "![image](../private.png)"):
        (run / "08_report.md").write_bytes(report.encode())
        with pytest.raises((ValueError, PermissionError)):
            formats.prepare(run, "original", report, "tex_path")


def test_only_rendered_figures_are_included_in_project(run):
    report = ("# Draft\n\n~~~md\n![Example](private.pdf)\n## References\n[98]\n~~~\n"
              "`![Example](private.pdf)`\n> ![Example](private.pdf)\n"
              "<!--\n![Example](private.pdf)\n-->\n"
              "## 3. References\n![Example](private.pdf)\n[99]\n"
              "## Appendix\n![Plot](plot.png)\nText [2].\n")
    (run / "08_report.md").write_bytes(report.encode())
    (run / "private.pdf").write_bytes(b"private file")
    (run / "plot.png").write_bytes(b"displayed image")
    plan = formats.prepare(run, "original", report, "tex_path")
    assert [name for name, _ in plan.figures] == ["plot.png"]
    assert plan.cited == (2,)
    with zipfile.ZipFile(formats.save(plan, report, run.parents[1] / "draft.zip")) as archive:
        assert [archive.read(p) for p in archive.namelist() if p.startswith("figures/")] == [b"displayed image"]
        tex = archive.read("main.tex").decode()
        assert tex.count(r"\includegraphics") == 1
        assert r"\begin{verbatim}" in tex and "[98]" in tex and "[99]" not in tex


def test_inline_figure_needs_its_own_line_before_export(run):
    report = "Inline ![Plot](plot.png) within prose."
    (run / "08_report.md").write_bytes(report.encode())
    (run / "plot.png").write_bytes(b"demo")
    with pytest.raises(ValueError, match="own line"):
        formats.prepare(run, "original", report, "tex_path")
