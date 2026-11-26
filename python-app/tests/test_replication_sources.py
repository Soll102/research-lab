"""Regression cases from the archived MT-Bench pipeline attempts."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_analysis as AN, crew_graph as G
from core import crew_rerank as RR, crew_search as SR, crew_tools as T, storage
from core.crew import Crew


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    import requests
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("Unexpected model request"))


def source():
    return {"id": "mtbench", "title": "Judging LLM-as-a-Judge with MT-Bench",
            "source": "arXiv", "url": "https://arxiv.org/abs/2306.05685v4",
            "abstract": "Archived judge agreement.", "published": "2023-06-09",
            "full_text": "Introduction. " * 400 +
                         "\nTable 5: S1 includes ties; S2 excludes ties. 1343 votes.\n"}


def make(tmp_path, **kw):
    return Crew("Replicate MT-Bench Table 5 S1 S2 agreement on 1343 votes", "test-key",
                out_dir=tmp_path / "run", workspace_base=tmp_path, seed_papers=[source()], **kw)


def score_reply(role, stage, messages, **kw):
    if stage != "tim-paper":
        return "Table 5 distinguishes the two tie policies [1]."
    content = messages[-1]["content"]
    papers = json.loads(content.rsplit("\n", 1)[-1])
    return json.dumps({"scored": [
        {"idx": p["idx"], "score": 5 if p["id"] == "mtbench" else 0,
         "why": "Direct replication source" if p["id"] == "mtbench" else "Off topic",
         "role": "empirical" if p["id"] == "mtbench" else "survey"}
        for p in papers]})


def test_full_text_alias_is_canonical_and_does_not_mutate_input():
    original = source()
    original["extended"] = "A shorter abstract-like excerpt."
    normalized = T.normalize_paper(original)
    assert normalized["extended"] == original["full_text"]
    assert normalized["arxiv_id"] == "2306.05685v4"
    assert "full_text" not in normalized
    assert original["extended"] == "A shorter abstract-like excerpt."
    assert "arxiv_id" not in original


def test_merge_preserves_supplied_text_and_fills_missing_text():
    rich = source()
    narrow = {**rich, "extended": "Short fetched excerpt."}
    narrow.pop("full_text")
    merged = T.merge_papers([[rich], [narrow]])
    assert len(merged) == 1 and merged[0]["extended"] == rich["full_text"]
    abstract_only = {k: v for k, v in rich.items() if k != "full_text"}
    filled = T.merge_papers([[abstract_only], [rich]])
    assert filled[0]["extended"] == rich["full_text"]


@pytest.mark.parametrize("mode", ["eco", "balanced"])
def test_live_discovery_preserves_supplied_table_and_rejects_off_topic(tmp_path, monkeypatch, mode):
    c = make(tmp_path, budget_mode=mode, max_papers=4)
    irrelevant = [{"id": f"clinical-{i}", "title": f"Clinical demographics table {i}",
                   "abstract": "Patient survival and gait analysis.", "source": "PubMed",
                   "published": "2026-01-01"} for i in range(3)]
    monkeypatch.setattr(T, "tool_search_papers", lambda *a, **k: (irrelevant, []))
    monkeypatch.setattr(T, "tool_fulltext", lambda *a, **k: pytest.fail("Supplied text was replaced"))
    monkeypatch.setattr(SR, "build_queries", lambda *a: ["MT-Bench judge agreement"])
    monkeypatch.setattr(AN, "extract_metadata_batch", lambda *a: [])
    monkeypatch.setattr(AN, "cross_validate_claims", lambda *a: {})
    monkeypatch.setattr(AN, "deep_read_tops", lambda *a, **k: [])
    c.ask = score_reply
    result = G.node_literature(c, {})
    assert result["papers"] == 1
    assert [p["id"] for p in c.papers] == ["mtbench"]
    assert c.papers[0]["extended"] == source()["full_text"]
    saved = json.loads((c.dir / "01_papers.json").read_text(encoding="utf-8"))
    assert saved[0]["extended"] == source()["full_text"]
    assert "Table 5" in next(c.dir.glob("01d_fulltext_*.txt")).read_text(encoding="utf-8")


def test_all_validly_scored_off_topic_results_are_not_recency_fallback(tmp_path, monkeypatch):
    c = make(tmp_path, budget_mode="eco")
    c.seed_papers = []
    monkeypatch.setattr(T, "tool_search_papers", lambda *a, **k: (
        [{"id": "clinical-0", "title": "Clinical demographics table", "published": "2026"}], []))
    c.ask = score_reply
    assert c.stage1_papers() == []


def test_role_cluster_and_count_targets_cannot_promote_off_topic_source():
    papers = [{"id": "a", "source": "arXiv"}, {"id": "b", "source": "arXiv"},
              {"id": "clinical", "source": "PubMed"}, {"id": "gait", "source": "DOAJ"}]
    scores = [{"idx": 1, "score": 5, "role": "empirical"},
              {"idx": 2, "score": 4, "role": "empirical"},
              {"idx": 3, "score": 0, "role": "survey"},
              {"idx": 4, "score": 2, "role": "theoretical"}]
    kept, dropped = RR.stratified_select(scores, papers, 4,
                                         {"labels": [0, 0, 1, 2], "names": []})
    assert {p["id"] for p in kept} == {"a", "b"}
    assert {p["id"] for p in dropped} == {"clinical", "gait"}


def test_literature_prompt_includes_table_from_extended(tmp_path):
    c = make(tmp_path, budget_mode="eco")
    c.papers = c.seed_papers
    seen = []
    c.ask = lambda role, stage, messages, **kw: seen.append(messages) or "Survey [1]."
    c.stage2_literature()
    content = seen[0][-1]["content"]
    assert "Table 5: S1 includes ties; S2 excludes ties. 1343 votes." in content
    assert "paper [1]/extended chars" in content


def test_fulltext_fetch_preserves_requested_paper_version(monkeypatch):
    calls = []
    response = SimpleNamespace(text="<section><h2>Results</h2>" + "Measured agreement. " * 30 +
                                    "</section>", raise_for_status=lambda: None)
    monkeypatch.setattr(T.requests, "get", lambda url, **kw: calls.append(url) or response)
    monkeypatch.setattr(T, "_AR5IV_GAP", 0)
    assert T.tool_fulltext("2306.05685v4")
    assert calls == ["https://ar5iv.org/html/2306.05685v4"]
