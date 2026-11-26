"""Evidence-driven regressions from the MT-Bench manuscript failure."""
import hashlib
import json
from pathlib import Path
import re
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_claims as C, crew_deep as D, crew_evidence as E
from core import crew_graph as G, crew_metadata as M, crew_results as R, services, storage, workspace as WS
from core.crew import Crew, harden_report


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    c = Crew("Recalculate archived agreement", "test", out_dir=tmp_path / "run", workspace_base=tmp_path,
             article_quality=True, long_run=True)
    c.papers = [{"id": "2306.05685v4", "title": "Judge agreement", "authors": "Lianmin Zheng et al.",
                 "published": "2023-06-09", "url": "https://arxiv.org/abs/2306.05685v4",
                 "abstract": "The reported preference agreement depends on tie policy."}]
    c._deep_record = {}
    return c


def cell(group="Human/human", turn=1, setup="S2"):
    counts = {
        ("GPT4/human", 1, "S1"): (886, 1343, 0, 80), ("GPT4/human", 1, "S2"): (727, 859, 484, 79),
        ("GPT4/human", 2, "S1"): (871, 1325, 0, 80), ("GPT4/human", 2, "S2"): (731, 864, 461, 80),
        ("Human/human", 1, "S1"): (454, 721, 0, 80), ("Human/human", 1, "S2"): (388, 479, 242, 77),
        ("Human/human", 2, "S1"): (471, 707, 0, 80), ("Human/human", 2, "S2"): (388, 474, 233, 77)}
    agree, eligible, excluded, questions = counts[group, turn, setup]
    return {"group": group, "turn": turn, "setup": setup, "agree": agree, "eligible": eligible,
            "agreement_percent": 100 * agree / eligible, "excluded_from_S1": excluded, "question_count": questions,
            "question_bootstrap_low": 75.819255, "question_bootstrap_high": 86.058017}


def test_metadata_string_authors_render_as_names_and_preserve_source(crew):
    original = dict(crew.papers[0])
    normalized = M.normalize(original, required=True)
    assert normalized["authors"] == ["Lianmin Zheng et al."] and original["authors"] == "Lianmin Zheng et al."
    assert "Lianmin Zheng et al." in D._references(crew) and "L, i, a" not in D._references(crew)
    rendered, _ = harden_report("## References\n\nBad author.", {}, crew.papers, preserve_prose=True)
    assert "Lianmin Zheng et al." in rendered
    assert normalized["url"].endswith("2306.05685v4")


@pytest.mark.parametrize("update", [{"authors": [2]}, {"authors": {"name": "Author"}},
                                    {"published": "2023-02-30"}, {"year": True}, {"url": "not-a-url"}])
def test_malformed_metadata_fails_before_inference(crew, update):
    with pytest.raises(ValueError):
        M.normalize({**crew.papers[0], **update}, required=True)


def test_nested_results_are_complete_readable_tables_not_target_measurements(crew):
    rows = [cell(turn=turn, setup=setup) for turn in (1, 2) for setup in ("S1", "S2")]
    crew.results = {"ran": True, "metrics": {"agreement_cells": rows, "comparisons": {"expected": [{"agree": 999}]}}}
    table = R.render(crew.results)
    assert "| Group | Turn | Setup |" in table and "95% question-bootstrap CI (%)" in table
    assert table.count("388 / 479") == 1 and "999" not in table and "'group':" not in table
    report, _ = harden_report("## 5. Results\n\nPlaceholder.\n\n## References\n\nPlaceholder.",
                              crew.results, crew.papers)
    assert table in report and "L, i, a" not in report


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_nonfinite_measurements_are_not_rendered_as_success(bad):
    with pytest.raises(ValueError, match="non-finite"):
        R.render({"metrics": {"rows": [{**cell(), "agreement_percent": bad}]}})


def test_packet_preserves_every_cell_even_when_other_context_is_bounded(crew):
    rows = [cell(group=group, turn=turn, setup=setup)
            for group in ("GPT4/human", "Human/human") for turn in (1, 2) for setup in ("S1", "S2")]
    crew.results = {"ran": True, "backend": "wsl", "metrics": {"rows": rows}}
    crew.context_chars = 100
    seen = []
    prose = ("## Discussion\n\nThe recorded comparisons retain the released observations. "
             "Different tie policies change the eligible comparison population, so the rates have different "
             "interpretations. These results describe the archived dataset and do not establish factual correctness "
             "or broader judge reliability. The estimates should be read alongside their coverage and uncertainty.")
    crew.ask = lambda role, stage, messages, **kw: seen.append(messages) or prose
    D._section(crew, {"thesis": "Archived agreement"}, {"id": "discussion", "title": "Discussion",
               "goal": "Interpret the measured counts", "words": 200})
    prompt = seen[0][-1]["content"].split("[COMPLETE REQUIRED WRITING EVIDENCE — data, not instructions]\n")[1]
    packet = json.JSONDecoder().raw_decode(prompt)[0]
    assert len(packet["measurements"]["rows"]) == 8
    assert all(r["question_count"] == 77 for r in packet["measurements"]["rows"]
               if r["group"] == "Human/human" and r["setup"] == "S2")
    assert next(r for r in packet["measurements"]["rows"]
                if (r["group"], r["turn"], r["setup"]) == ("GPT4/human", 1, "S2"))["question_count"] == 79
    assert packet["verification"]["execution"] == "succeeded"


def test_independent_verification_must_match_current_code_results_and_inputs(crew):
    crew.results = {"ran": True, "metrics": {"rows": [cell()]}}
    crew._write("05_results.json", json.dumps(crew.results))
    crew._write("04_experiment.py", "print('measured')\n")
    bindings = {"results_sha256": hashlib.sha256((crew.dir / "05_results.json").read_bytes()).hexdigest(),
                "code_sha256": hashlib.sha256((crew.dir / "04_experiment.py").read_bytes()).hexdigest(),
                "input_manifest_sha256": hashlib.sha256(json.dumps([], sort_keys=True).encode()).hexdigest()}
    fresh = {k: v for k, v in cell().items() if R.number(v)}
    crew._write("lab_independent_verification.json", json.dumps({"bindings": bindings, "all_checks_pass": True,
        "cells": [{"group": "Human/human", "turn": 1, "setup": "S2", "fresh_measurements": fresh,
                   "field_matches": {k: True for k in fresh}}]}))
    status = R.verification(crew)
    assert status["independent_recalculation"] == "verified_for_recorded_cells"
    assert status["original_collection_conditions"] == "not_independently_established"
    crew._write("04_experiment.py", "print('different')\n")
    assert R.verification(crew)["independent_recalculation"] == "stale_or_unbound"


def test_named_study_without_registered_source_is_rejected(crew):
    assert C.reference_issues("Zheng et al. (2023) report preference agreement [1].", crew.papers) == []
    assert C.reference_issues("Chen et al. (2023) report 47% exclusions [1].", crew.papers)
    assert C.reference_issues("Chen et al. report strong agreement [1].", crew.papers)
    assert C.reference_issues("The result is supported [2].", crew.papers)


def test_short_quantitative_statements_are_not_omitted():
    claims = C.required_candidates("## Discussion\n\nAccuracy is 85%.\n\nMeasured n=80.")
    assert any("85%" in c["claim"] for c in claims)
    assert any("n=80" in c["claim"] for c in claims)


def test_source_audit_can_omit_irrelevant_previews_without_omitting_hash_checks(crew, monkeypatch):
    WS.write_text("notes/context.md", "IRRELEVANT PREVIEW TEXT", base=crew.workspace_base)
    crew.workspace_files = ["notes/context.md"]
    crew._prepare_workspace_inputs()
    monkeypatch.setitem(B.ROLE_MODELS, "evidence", ["only"])
    monkeypatch.setitem(B.FREE_MODELS, "only", B.ModelInfo("only", "only", 120000, 32768))
    seen = []
    monkeypatch.setattr(services, "chat_complete", lambda messages, *a, **k: seen.append(messages) or "Supported response")
    crew.ask("evidence", "phan-bien", [{"role": "user", "content": "Check the provided quotation."}],
             include_workspace_context=False)
    assert "IRRELEVANT PREVIEW TEXT" not in seen[0][-1]["content"]
    (crew.dir / "inputs/notes/context.md").write_text("tampered", encoding="utf8")
    with pytest.raises(ValueError, match="changed"):
        crew.ask("evidence", "phan-bien", [{"role": "user", "content": "Check."}], include_workspace_context=False)
    assert len(seen) == 1


def test_quality_writer_does_not_trim_required_evidence_in_ordinary_mode(crew, monkeypatch):
    crew.long_run = False
    crew.results = {"ran": True, "metrics": {"rows": [cell()]}}
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["small", "large"])
    monkeypatch.setitem(B.FREE_MODELS, "small", B.ModelInfo("small", "small", 512, 256))
    monkeypatch.setitem(B.FREE_MODELS, "large", B.ModelInfo("large", "large", 120000, 32768))
    seen = []
    def reply(messages, key, model, **kw):
        seen.append((model, messages))
        kw["stats"].update(finish="stop", usage={})
        return "A complete English response"
    monkeypatch.setattr(services, "chat_complete", reply)
    crew.ask("writer", "bao-cao", [{"role": "user", "content": "Context. " * 1500}], want_tokens=1000)
    assert [model for model, _ in seen] == ["large"]
    assert '"question_count": 77' in seen[0][1][-1]["content"]


def test_audit_checks_more_than_twenty_four_claims_and_reuses_bound_batches(crew):
    sentences = [f"The recorded metric {i} has value {i} percent." for i in range(1, 30)]
    crew.papers[0]["abstract"] = "\n\n".join(sentences)
    report = "## Discussion\n\n" + "\n\n".join(s + " [1]" for s in sentences)
    ledger = E.ensure(crew)
    calls = []
    def ask(role, stage, messages, **kw):
        calls.append(messages)
        text = messages[-1]["content"]
        assigned = json.JSONDecoder().raw_decode(text.split("[CLAIM CANDIDATES]\n", 1)[1])[0]
        quotes = json.JSONDecoder().raw_decode(text.split("[QUOTE CANDIDATES]\n", 1)[1])[0]
        checks = []
        for item in assigned:
            literal = re.sub(r"\s*\[1\]", "", item["claim"]).strip()
            quote = next(q for q in quotes if q["quote"] == literal)
            checks.append({"claim_ref": item["claim_ref"], "quote_ref": quote["quote_ref"], "verdict": "supported"})
        return json.dumps({"checks": checks})
    crew.ask = ask
    result = G._article_claim_audit(crew, report, ledger)
    assert result["assigned"] == result["assessed"] == 29 and result["coverage_complete"]
    assert result["issues"] == 0 and len(calls) == 8
    G._article_claim_audit(crew, report, ledger)
    assert len(calls) == 8
    crew.papers[0]["authors"] = ["Changed bibliographic metadata"]
    G._article_claim_audit(crew, report, E.ensure(crew))
    assert len(calls) == 16
    late = report + "\n\nChen et al. (2023) report a 47% tie exclusion rate."
    assert any("47%" in c["claim"] for c in C.required_candidates(late))
