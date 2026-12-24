"""Conference style integrity, bibliography, tables and protected export paths."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_latex as L, crew_polish as P

PAPERS = [{"title": "A Paper", "authors": ["Alice Author"], "published": "2022-01-01"}]
REPORT = "# A comparison\n\n## Abstract\n\nA study [1].\n\n## 1. Introduction\n\nText [1].\n\n| Method | Value |\n|---|---|\n| A | $x^2$ |\n\n## References\n\n[1] A Paper."


@pytest.mark.parametrize("template,style", [("cvpr", "cvpr.sty"), ("iclr", "iclr2026_conference.sty")])
def test_official_styles_and_actual_bibliography_are_exported(tmp_path, template, style):
    result = L.export_project(REPORT, PAPERS, tmp_path / "paper", template)
    base = Path(result["project"])
    assert (base / style).is_file() and "A Paper" in (base / "references.bib").read_text()
    tex = (base / "main.tex").read_text()
    assert "\\section{Introduction}" in tex and "\\begin{tabularx}" in tex
    assert "$x^2$" in tex and "\\begin{abstract}" in tex and "\\cite{" in tex
    assert "NewsReports" not in tex and "\\section{References}" not in tex
    assert "source_urls" not in tex


def test_export_never_overwrites_an_existing_user_document(tmp_path):
    (tmp_path / "main.tex").write_text("User document")
    with pytest.raises(ValueError, match="existing sources"):
        L.export_project(REPORT, PAPERS, tmp_path)
    assert (tmp_path / "main.tex").read_text() == "User document"


@pytest.mark.parametrize("style", ["cvpr", "iclr", "plain"])
def test_wide_short_comparison_preserves_every_field_and_value(style):
    def row(values):
        return "| " + " | ".join(values) + " |\n"

    header = [f"Field {i}" for i in range(9)]
    table = row(header) + row(["---"] * 9)
    table += row([f"A{i}" for i in range(9)]) + row([f"B{i}" for i in range(9)])
    tex = L.document(table, [], style)
    assert r"\begin{tabularx}{\linewidth}{XXX}" in tex
    assert (r"\begin{table*}" in tex) == (style == "cvpr")
    for i in range(9):
        assert tex.count(r"\textbf{" + header[i] + f"}} & A{i} & B{i}") == 1
    tall = L.document(table + row(header) * 3, [], style)
    assert r"\begin{tabularx}{\linewidth}{XXXXXXXXX}" in tall


def test_unknown_citations_and_file_commands_fail_closed():
    with pytest.raises(ValueError, match="out-of-range"):
        L.document("# T\n\nText [99].", PAPERS)
    with pytest.raises(ValueError, match="Unsafe TeX"):
        L.document("# T\n\n$\\input{secret}$", [])


def test_export_references_share_audit_ranges_locators_and_preserve_appendices():
    papers = [{"title": f"Source {i}"} for i in range(1, 6)]
    report = ("# Sample\n\nPreface [1].\n\n## Methods\n\nFindings [2–3] and [3, Table 1].\n"
              "Use `array[99]` as code.\n\n## 5. References\n\n[5] Not cited.\n\n"
              "## Appendix\n\nFollow-up [4].")
    assert L.indices(report) == [1, 2, 3, 4]
    tex = L.document(report, papers)
    assert "Not cited" not in tex
    assert r"\cite{anon-n-d--2,anon-n-d--3}" in tex
    assert r"\cite[Table 1]{anon-n-d--3}" in tex
    assert r"Follow-up \cite{anon-n-d--4}" in tex


def test_comments_hide_only_their_own_text_and_sources():
    report = "Keep <!-- note [9]\n![Hidden](private.pdf)\n-->this [1].\n<!-- note -->Last line."
    assert L.indices(report) == [1]
    assert L.figure_paths(report) == []
    tex = L.document(report, PAPERS)
    assert "Keep " in tex and "this " in tex and "Last line." in tex
    assert "Hidden" not in tex
    with pytest.raises(ValueError, match="Unclosed"):
        L.document("<!-- missing end\nText", [])


def test_bibliography_fields_cannot_split_entries_or_inject_tex():
    papers = [{"title": "Study\nER  - \nTY  - JOUR", "authors": ["A\nAU  - B"],
               "doi": "10.1/x}", "url": r"https://example.org/}\input{private}", "year": 2023}]
    bib, ris = P.to_bibtex(papers, [1]), P.to_ris(papers, [1])
    assert "year = {2023}" in bib and r"\input{" not in bib
    assert ris.count("\nER  - ") == 1 and ris.count("\nAU  - ") == 1
    assert "PY  - 2023" in ris


def test_compile_does_not_accept_a_pdf_when_the_process_failed(tmp_path, monkeypatch):
    import subprocess
    from core import research_export
    project = tmp_path / "project"
    L.export_project(REPORT, PAPERS, project)
    calls = []

    def compile(base, profile, digest, **kwargs):
        calls.append((base, profile, digest))
        (project / "main.pdf").write_bytes(b"old or partial PDF")
        return {"status": "failed", "pdf": None, "error": "LaTeX Error: failed"}

    monkeypatch.setattr(research_export, "compile_draft", compile)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Host compiler must not run"))
    digest = "sha256:" + "a" * 64
    result = L.compile_project(project, image_digest=digest)
    assert len(calls) == 1 and calls[0][0] == project and calls[0][2] == digest
    assert result["status"] == "error" and result["isolated_status"] == "failed" and result["pdf"] is None


def test_conference_choice_is_connected_to_the_public_exporter():
    assert "\\usepackage[review]{cvpr}" in P.to_latex(REPORT, PAPERS, [1], template="cvpr")
    assert "iclr2026_conference" in P.to_latex(REPORT, PAPERS, [1], template="iclr")


def test_project_zip_contains_sources_without_unrelated_runtime_files(tmp_path):
    import zipfile
    project = tmp_path / "project"
    L.export_project(REPORT, PAPERS, project)
    (project / "private_prompt.txt").write_text("Not a generated source")
    L.package_project(project, tmp_path / "paper.zip")
    with zipfile.ZipFile(tmp_path / "paper.zip") as archive:
        names = set(archive.namelist())
    assert {"main.tex", "references.bib", "cvpr.sty", "manifest.json"} <= names
    assert "private_prompt.txt" not in names


def test_project_zip_rejects_changed_generated_source(tmp_path):
    project = tmp_path / "project"
    L.export_project(REPORT, PAPERS, project)
    (project / "main.tex").write_text("Changed after generation")
    with pytest.raises(ValueError, match="changed"):
        L.package_project(project, tmp_path / "paper.zip")


def test_source_zip_reuses_verified_bytes_and_checks_receipt(tmp_path, monkeypatch):
    import io
    import zipfile
    from core import research_project as project_io
    project = tmp_path / "project"
    L.export_project(REPORT, PAPERS, project)
    main = project / "main.tex"
    original = main.read_bytes()
    manifest = project / "manifest.json"
    expected = project_io.sha(manifest.read_bytes())
    read = project_io.read_record

    def read_then_change(path):
        data = read(path)
        if path == main:
            main.write_bytes(b"new version")
        return data

    monkeypatch.setattr(project_io, "read_record", read_then_change)
    data = L.project_bytes(project, expected_manifest_sha256=expected)
    assert main.read_bytes() != original
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read("main.tex") == original
    manifest.write_bytes(manifest.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="manifest changed"):
        L.project_bytes(project, expected_manifest_sha256=expected)
