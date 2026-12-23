"""Regression coverage for approved imported citations and empty registries."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research_fixtures import project_fixture


def _approved_crew(base, sources=()):
    from core.crew import Crew
    from core import crew_research, research_results as RESULTS, research_sharing as SHARING

    project = project_fixture(base)
    for index, (name, content, suffix) in enumerate(sources, 1):
        rel = f"{name}{suffix}"
        (base / rel).write_text(content, encoding="utf-8")
        project["materials"].append({"id": name, "role": "reference", "path": rel})
    (base / "research_project.json").write_text(json.dumps(project), encoding="utf-8")
    crew = Crew(project["question"], "offline-fixture", out_dir=base / "run", workspace_base=base,
                project_file="research_project.json", research_mode="paper_from_existing_results",
                run_experiments=False, allow_run=False, task_kind="paper", long_run=True,
                article_quality=True)
    crew._prepare_research_project()
    approval = RESULTS.approve_registry(
        crew.results_registry, ["latency-1"], reviewer="Fixture reviewer",
        approved_at="2026-11-21T00:00:00Z", inventory_sha256=crew.material_inventory["sha256"])
    store = SHARING.empty_store()
    granted = [(crew.research_project, "project")]
    granted += [(row, "observation") for row in crew.results_registry["observations"]]
    granted += [(row, "trial_context") for row in approval["trial_context"]]
    for value, kind in granted:
        store = SHARING.grant(
            store, SHARING.artifact(kind, kind, value), "provider", "openrouter",
            reviewer="Fixture reviewer", granted_at="2026-11-21T00:00:00Z",
            allow_run_derivations=True)
    for material in crew.material_inventory["materials"]:
        if material["role"] == "reference":
            artifact = {"id": material["id"], "kind": "approved_material",
                        "sha256": material["sha256"]}
            store = SHARING.grant(
                store, artifact, "provider", "openrouter", reviewer="Fixture reviewer",
                granted_at="2026-11-21T00:00:00Z", allow_run_derivations=True)
    (base / "research_approval.json").write_text(json.dumps(approval), encoding="utf-8")
    (base / "research_sharing.json").write_text(json.dumps(store), encoding="utf-8")
    crew._prepare_research_project()
    crew_research.refresh(crew)
    return crew


@pytest.fixture
def offline_services(tmp_path, monkeypatch):
    from core import budget, services, storage
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "BUDGET", budget.Budget())
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("network GET not allowed"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("provider call not allowed"))


def _metadata(source_id="doi:10.5555/fixture", title="Fixture source"):
    return {"schema": 1, "sources": [{
        "id": source_id, "title": title, "authors": ["Ada Example", "Lin Test"],
        "year": "2022", "venue": "Synthetic Journal", "doi": "10.5555/fixture",
        "url": "https://example.test/source", "abstract":
            "The approved source documents a bounded baseline comparison and reports the tested conditions."}]}


def _bibtex():
    return ("@article{doi:10.5555/fixture,\n"
            " title={Fixture source},\n author={Ada Example and Lin Test},\n year={2022},\n"
            " journal={Synthetic Journal},\n doi={10.5555/fixture},\n"
            " url={https://example.test/source},\n"
            " abstract={The approved source documents a bounded baseline comparison and reports the tested conditions.}\n}\n")


def test_approved_imported_metadata_flows_through_literature_evidence_and_bibliography(
        tmp_path, offline_services):
    from core import crew_graph as GRAPH, crew_evidence as EVIDENCE
    from core import crew_report_contract as CONTRACT, crew_metadata as METADATA

    crew = _approved_crew(tmp_path, [("approved-refs", _bibtex(), ".bib")])
    result = GRAPH.node_literature(crew, {})
    assert result["source_policy"] == "approved_existing_materials"
    assert result["papers"] == 1 and result["context_only"] == 0
    assert crew.papers[0]["id"] == "doi:10.5555/fixture"
    assert crew.papers[0]["source_document_id"] == "approved-refs"
    registry = CONTRACT.registry(crew)
    assert registry[0]["authors"] == ["Ada Example", "Lin Test"]
    assert "source ID: doi:10.5555/fixture" in METADATA.reference(registry[0], 1)

    evidence = EVIDENCE.build_sources(crew)
    excerpt = next(source for source in evidence if source["kind"] == "paper_abstract")
    assert excerpt["paper_idx"] == 1
    assert excerpt["provenance"] == "approved_imported_reference"
    assert excerpt["citation_metadata"]["id"] == "doi:10.5555/fixture"
    assert excerpt["citation_metadata"]["source_document_id"] == "approved-refs"

    GRAPH.node_imported_analysis(crew, {})
    report = ("# Fixture article\n\n## Abstract\n\nA bounded article from supplied results.\n\n"
              "## 1. Introduction\n\nThe approved source describes a bounded baseline comparison [1].\n\n"
              "## 4. Results and Discussion\n\nThe supplied observation is reported in the table.\n\n"
              "## References\n\n[99] Model-invented title.\n")
    finalized = crew._finalize_report(report)
    assert "[1] Fixture source" in finalized
    assert "source ID: doi:10.5555/fixture" in finalized
    assert "approved document: approved-refs" in finalized
    assert "[99] Model-invented" not in finalized
    assert crew.citation_validation["status"] == "verified"


def test_missing_metadata_is_context_only_and_never_gets_an_invented_citation_id(
        tmp_path, offline_services):
    from core import crew_graph as GRAPH, crew_citation_validation as CITATIONS
    raw = "A supplied notes document with no explicit bibliographic identity."
    crew = _approved_crew(tmp_path, [("unstructured", raw, ".txt")])
    result = GRAPH.node_literature(crew, {})
    assert result["papers"] == 0
    assert crew.papers == []
    assert crew.approved_context_materials[0]["classification"] == "context_only"
    assert raw in crew.literature
    validation = CITATIONS.validate("## Introduction\n\nUnsupported claim [1].", [], "paper")
    assert validation["unmatched"] == [1]
    assert validation["issues"]


def test_incomplete_structured_metadata_is_retained_only_as_context(
        tmp_path, offline_services):
    from core import crew_graph as GRAPH
    malformed = json.dumps({"schema": 1, "sources": [
        {"title": "Missing source ID", "abstract": "A text excerpt without its source identity."},
        {"id": "bad-year", "title": "Invalid source", "year": "not-a-year"},
    ]})
    crew = _approved_crew(tmp_path, [("incomplete", malformed, ".txt")])
    result = GRAPH.node_literature(crew, {})
    assert result["papers"] == 0
    assert crew.papers == []
    assert len(crew.approved_context_materials) == 1
    assert any("explicit source ID and title" in issue for issue in crew.imported_citation_issues)
    assert any("Paper year" in issue for issue in crew.imported_citation_issues)


def test_duplicate_source_ids_are_excluded_instead_of_renumbered_or_merged(
        tmp_path, offline_services):
    from core import crew_graph as GRAPH
    left = json.dumps(_metadata("same-id", "First supplied title"))
    right = json.dumps(_metadata("SAME-ID", "Second supplied title"))
    crew = _approved_crew(tmp_path, [("refs-left", left, ".txt"), ("refs-right", right, ".txt")])
    GRAPH.node_literature(crew, {})
    assert crew.papers == []
    assert any("Duplicate approved source ID" in issue for issue in crew.imported_citation_issues)
    assert {row["classification"] for row in crew.approved_context_materials} == {
        "context_only_duplicate_identity"}


@pytest.mark.parametrize("document", [
    "## Introduction\n\nUnsupported numbered citation [1].\n\n## References\n",
    "## Introduction\n\nUnsupported named study Example (2021).\n\n## References\n",
])
def test_empty_reference_registry_never_skips_citation_verification(document):
    from core import crew as CREW
    from core import crew_citation_validation as CITATIONS, crew_claims as CLAIMS
    expected_bad = [1] if "[1]" in document else []
    assert CREW.coverage_gaps(document, []) == {"cited": [], "uncited": [], "bad": expected_bad}
    checked = CITATIONS.validate(document, [], "paper")
    assert checked["status"] == "needs_attention"
    assert checked["issues"]
    assert CLAIMS.reference_issues(document, [], "paper")


@pytest.mark.parametrize("content,expected_id", [
    ("@article{cited-key, title={Structured title}, author={A. Example and B. Test}, year={2024}, abstract={Actual excerpt.}}",
     "cited-key"),
    ("TY  - JOUR\nID  - ris-key\nTI  - RIS title\nAU  - A. Example\nPY  - 2025\nAB  - Actual RIS excerpt.\nER  -\n",
     "ris-key"),
])
def test_supported_metadata_formats_keep_their_explicit_id(content, expected_id):
    from core import crew_imported_citations as IMPORTED
    records, source_format = IMPORTED.parse_material(content)
    assert source_format in {"bibtex", "ris"}
    assert records[0]["id"] == expected_id
