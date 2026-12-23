"""Negative regressions for abstract shape and unscored revision findings."""
import json
import re
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_article as A, crew_article_review as R, crew_deep as D, crew_evidence as E, crew_revision as V, services, storage
from core.crew import Crew, CrewError


def abstract(words=180):
    return "## Abstract\n\n" + " ".join("evidence" for _ in range(words))


@pytest.mark.parametrize("words", [80, 412])
def test_abstract_length_violation_is_not_accepted(words):
    assert any("150–220" in s for s in A.section_issues(abstract(words), "Abstract"))


def test_abstract_is_one_prose_paragraph_and_body_budget_does_not_change_it():
    assert not A.section_issues(abstract(), "Abstract")
    assert any("one prose paragraph" in s for s in A.section_issues(abstract()+"\n\nAdditional paragraph.", "Abstract"))
    assert any("one prose paragraph" in s for s in A.section_issues(abstract()+"\n\n![Figure](figure.png)", "Abstract"))
    for target in (3000, 12000):
        sections = dict(D._sections(SimpleNamespace(task_kind="research", long_run=True, article_words=target)))
        assert sections["Abstract"] == 200
        assert abs(sum(sections.values())-target) < 50


def test_score_only_response_cannot_grant_accept():
    validate = R.preserving_validator()
    with pytest.raises(ValueError):
        validate('{"total":100,"scores":{}}')
    result = validate('{"verdict":"Accept","must_fix":[]}')
    assert result["verdict"] == "Accept" and result["scored"] is False
    assert "total" not in result and "scores" not in result


@pytest.mark.parametrize("scores", [None, {"novelty":float("nan"),"method":20,"clarity":20,"honesty":20}])
def test_legacy_component_scores_are_discarded(scores):
    data = {"verdict":"Accept", "total":80, "must_fix":[]}
    if scores is not None:
        data["scores"] = scores
    result = R.preserving_validator()(json.dumps(data))
    assert result["verdict"] == "Accept" and "total" not in result and "scores" not in result


def test_scoped_adverse_findings_survive_invalid_review_and_empty_repair():
    validate = R.preserving_validator()
    with pytest.raises(ValueError):
        validate(json.dumps({"verdict":"invalid","must_fix":[],"section_fixes":[
            {"section":"Methods","issues":["Describe the actual resampling unit."]}]}))
    repaired = validate(json.dumps({"scores":dict(novelty=20,method=20,clarity=20,honesty=20),
        "total":80,"verdict":"Accept","must_fix":[],"section_fixes":[]}))
    assert repaired["verdict"] == "Revise"
    assert repaired["section_fixes"] == [{"section":"Methods","issues":["Describe the actual resampling unit."]}]


def test_draft_structure_counts_actual_abstract_not_quoted_context():
    report = "# Study\n\n" + abstract(180) + "\n\n## 1. Introduction\n\nA short introduction [4]."
    measured = R.draft_structure(report, "research")
    summary = next(s for s in measured if s["id"] == "tom_tat")
    assert summary["body_words"] == 180 and summary["prose_paragraphs"] == 1
    assert not summary["format_issues"]
    assert next(s for s in measured if s["id"] == "gioi_thieu")["citations"] == [4]


@pytest.mark.parametrize("issue,excerpt", [
    ("The abstract exceeds 220 words.", "evidence " * 30),
    ("The abstract has multiple paragraphs.", "evidence " * 30),
    ("Length 180 words is outside the required 150-220 word range for a single-prose-paragraph abstract", "evidence " * 30),
    ("Remove Table 5/14 from the abstract.", "evidence " * 30),
    ("Correct the missing source.", "A passage found only in an older report.")])
def test_actual_draft_anchors_reject_observed_false_review_findings(issue, excerpt):
    review = {"scores":dict(novelty=20,method=20,clarity=20,honesty=20),"total":80,
        "verdict":"Revise","must_fix":[issue],"section_fixes":[
            {"section":"Abstract","excerpt":excerpt,"issues":[issue]}]}
    with pytest.raises(ValueError):
        R.grounded_validator("# Study\n\n"+abstract(180), "research")(json.dumps(review))


def test_valid_anchored_adverse_finding_survives_json_repair():
    passage = "Point estimates are calculated from bootstrap samples instead of the observed counts."
    report = "# Study\n\n" + abstract(180) + "\n\n## 3. Methodology\n\n" + passage
    validate = R.grounded_validator(report, "research")
    issue = "Calculate point estimates from the original observed counts."
    with pytest.raises(ValueError):
        validate(json.dumps({"verdict":"invalid","must_fix":[issue],
            "section_fixes":[{"section":"3. Methodology","excerpt":passage,"issues":[issue]}]}))
    repaired = validate(json.dumps({"scores":dict(novelty=20,method=20,clarity=20,honesty=20),
        "total":80,"verdict":"Accept","must_fix":[],"section_fixes":[]}))
    assert repaired["verdict"] == "Revise" and repaired["must_fix"] == [issue]
    assert repaired["section_fixes"][0]["excerpt"] == passage


def test_unanchored_numerical_attribution_requires_correction_without_losing_other_findings():
    passage = "The baseline processed 115% of its target input volume on a separate task."
    report = "# Study\n\n" + abstract(180) + "\n\n## 3. Methodology\n\n" + passage
    validate = R.grounded_validator(report, "research")
    issue = "Specify the measurement window."
    false = "Lists FlashAttention BERT-large speedup as '15%' without clarifying the baseline."
    with pytest.raises(ValueError, match="absent from the selected excerpt"):
        validate({"verdict": "Revise", "must_fix": [], "section_fixes": [
            {"section": "3. Methodology", "excerpt": passage, "issues": [false, issue]}]})
    result = validate({"verdict": "Accept", "must_fix": [], "section_fixes": []})
    assert result["verdict"] == "Revise" and result["must_fix"] == [issue]
    assert result["section_fixes"][0]["excerpt"] == passage


@pytest.mark.parametrize("issue", ["The draft lists the figure as '15%' without naming the baseline.",
    "It reports “3×” but the test conditions are unclear.",
    "The section should report '25%' with its source.",
    "It does not report '25%' even though the abstract gives this value."])
def test_value_guard_retains_real_quotes_and_requests_for_missing_values(issue):
    assert not R._unanchored_result(issue, ["The speedup was 15 % over the baseline and 3x in a second test."])


def test_review_excerpt_ids_bind_to_the_actual_section():
    report = "# Study\n\n"+abstract(180)+"\n\n## 3. Methodology\n\nPoint estimates are calculated via bootstrap samples."
    options = R.draft_excerpt_options(report, "research")
    method = next(r for r in options if r["section"] == "phuong_phap")
    issue = "Distinguish original point estimates from bootstrap intervals."
    data = {"scores":dict(novelty=20,method=20,clarity=20,honesty=20),"total":80,
        "verdict":"Revise","must_fix":[issue],"section_fixes":[
            {"section":"3. Methodology","excerpt_ref":method["excerpt_ref"],"issues":[issue]}]}
    checked = R.grounded_validator(report, "research")(json.dumps(data))
    assert checked["section_fixes"][0]["excerpt"] == method["excerpt"]
    data["section_fixes"][0]["section"] = "Abstract"
    with pytest.raises(ValueError):
        R.grounded_validator(report, "research")(json.dumps(data))


def test_retained_review_excerpts_cannot_mask_a_missing_second_anchor():
    passage = "Point estimates are calculated via bootstrap samples."
    report = "# Study\n\n"+abstract(180)+"\n\n## 3. Methodology\n\n"+passage
    data = {"scores":dict(novelty=20,method=20,clarity=20,honesty=20),"total":80,
        "verdict":"Revise","must_fix":[],"section_fixes":[{"section":"3. Methodology", "excerpt":passage,
            "retained_excerpts":[passage,"A nonexistent historical paragraph is not current evidence."],
            "issues":["Distinguish point estimates from interval estimation."]}]}
    with pytest.raises(ValueError):
        R.grounded_validator(report, "research")(json.dumps(data))


def test_grounded_issues_are_the_canonical_fix_list_without_duplicate_model_text():
    passage = "Point estimates are calculated via bootstrap samples."
    report = "# Study\n\n"+abstract(180)+"\n\n## 3. Methodology\n\n"+passage
    option = next(r for r in R.draft_excerpt_options(report, "research") if r["section"] == "phuong_phap")
    issue = "Separate point estimates from bootstrap intervals."
    review = {"scores":dict(novelty=20,method=20,clarity=20,honesty=20), "total":80, "verdict":"Revise",
        "section_fixes":[{"section":"phuong_phap","excerpt_ref":option["excerpt_ref"],"issues":[issue]}]}
    result = R.grounded_validator(report, "research")(json.dumps(review))
    assert result["must_fix"] == [issue] and result["verdict"] == "Revise"


def test_review_excerpt_options_preserve_complete_table_rows():
    table = "| Group | Count | Comment |\n|---|---|---|\n" + "\n".join(
        f"| Cell {i} | {i+100} | A measured row with complete columns and its original delimiter preserved |"
        for i in range(12))
    assert len(table) > 700
    report = "# Study\n\n"+abstract(180)+"\n\n## 5. Results\n\n"+table
    option = next(r for r in R.draft_excerpt_options(report, "research") if r["section"] == "ket_qua")
    assert option["excerpt"] == table and option["excerpt"].endswith("|")


def test_quote_retrieval_distinguishes_setups_and_rounded_rates():
    sources = [{"id":"paper","source_ref":"P1F","paper_idx":1,"text":
        "Setup S1 reports agreement 65.97170514 percent.\n\nSetup S2 reports agreement 84.63329453 percent."}]
    quotes = json.loads(E.quote_prompt(sources,"Setup S2 agreement 84.63%",400))
    assert quotes and "S2" in quotes[0]["quote"]
    assert "84.63329453" in quotes[0]["quote"]  # Retrieval preserves the actual source text.


def test_abstract_count_inventory_is_bounded_without_losing_results():
    from core import crew_results as RESULTS
    rows = [{"group":"test","turn":i,"setup":"S1","agree":i+80,"eligible":i+100,
             "agreement_percent":100*(i+80)/(i+100)} for i in range(8)]
    crew = SimpleNamespace(results={"ran":True,"metrics":{"rows":rows}})
    dense = "Eight cells: " + "; ".join(f"{r['agree']}/{r['eligible']}" for r in rows)
    assert RESULTS.abstract_summary_issues(crew,dense)
    assert not RESULTS.abstract_summary_issues(crew,"Headlines: 80/100 and 81/101.")
    assert len(RESULTS.tables(crew.results["metrics"])[0][1]) == 8


def test_reviewer_and_abstract_guard_share_hyphenated_word_count():
    body=" ".join(["source-bounded"]*40+["evidence"]*160)
    report="# Study\n\n## Abstract\n\n"+body
    assert A.word_count(body)==200 and len(re.findall(r"\w+",body))==240
    structure=R.draft_structure(report,"research")[0]
    assert structure["body_words"]==200 and not structure["format_issues"]


def test_editorial_revision_history_is_not_research_prose():
    leaked="These claims are supported; earlier draft language attributing the formula to Zheng et al. was not supported and has been removed."
    assert A.editorial_issues("## 2. Related Work\n\n"+leaked)
    assert not A.editorial_issues("## References\n\n[1] Earlier draft language has been removed. A bibliography entry.")
    assert not A.editorial_issues("## 2. Related Work\n\n```text\n"+leaked+"\n```")


@pytest.mark.parametrize("wrong_table",[False,True])
def test_exclusion_conflict_requires_an_actual_arithmetic_discrepancy(wrong_table):
    from core import crew_results as RESULTS
    rows = [{"group":"Human/human","turn":turn,"setup":setup,"agree":agree,"eligible":eligible,
             "agreement_percent":100*agree/eligible,"excluded_from_S1":excluded}
            for turn,setup,agree,eligible,excluded in [(1,"S1",454,721,0),(1,"S2",388,479,242),
                                                     (2,"S1",471,707,0),(2,"S2",388,474,233)]]
    results = {"ran":True,"metrics":{"rows":rows}}
    table = RESULTS.render(results)
    if wrong_table:
        table = table.replace("| 242 |","| 243 |",1)
    report = "# Study\n\n## 5. Results\n\n"+table
    option = next(r for r in R.draft_excerpt_options(report,"research") if r["section"]=="ket_qua" and r["excerpt"].startswith("|"))
    issue = (f"Human/human S1-to-S2 exclusion counts ({243 if wrong_table else 242} and 233) "
             "conflict with arithmetic from measured denominators (721-479=242; 707-474=233).")
    data = {"scores":dict(novelty=20,method=20,clarity=20,honesty=20),"total":80,"verdict":"Revise",
            "section_fixes":[{"section":"ket_qua","excerpt_ref":option["excerpt_ref"],"issues":[issue]}]}
    validate = R.grounded_validator(report,"research",results)
    if wrong_table:
        assert validate(json.dumps(data))["must_fix"] == [issue]
    else:
        with pytest.raises(ValueError,match="arithmetic-conflict allegation is false"):
            validate(json.dumps(data))


@pytest.mark.parametrize("corrects", [True, False])
def test_scoped_abstract_revision_repairs_inside_accounted_requests(tmp_path, monkeypatch, corrects):
    monkeypatch.setattr(storage,"_db_path",lambda:tmp_path/"store.json")
    monkeypatch.setattr(B,"BUDGET",B.Budget())
    monkeypatch.setattr(services.requests,"post",lambda *a,**k:pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests,"get",lambda *a,**k:pytest.fail("Unexpected network"))
    monkeypatch.setitem(B.ROLE_MODELS,"writer",["scope-model"])
    monkeypatch.setitem(B.FREE_MODELS,"scope-model",B.ModelInfo("scope-model","scope-model",120000,32768))
    crew = Crew("Archived comparison","test",out_dir=tmp_path/"run",workspace_base=tmp_path,
                article_quality=True,long_run=True)
    introduction = "## 1. Introduction\n\nThe archived comparison is bounded by the released observations and its fixed method."
    original = "# Study\n\n"+abstract(180)+"\n\n"+introduction
    crew.report = original
    issue = "Lead with the bounded comparison question."
    crew.revision_request = {"must_fix":[issue],"section_fixes":[{"section":"tom_tat","issues":[issue]}]}
    seen = []
    corrected = abstract(181)
    def reply(messages,key,model,**kwargs):
        seen.append((model,messages))
        kwargs["stats"].update(finish="stop",usage={"prompt":100,"total":20})
        return corrected if corrects and len(seen)==2 else abstract(412)
    monkeypatch.setattr(services,"chat_complete",reply)
    if corrects:
        revised = V.revise(crew)
        assert corrected in revised["report"] and introduction in revised["report"]
        assert revised["changed_sections"] == ["tom_tat"] and not revised["blocked"]
    else:
        with pytest.raises(CrewError):
            V.revise(crew)
    assert crew.report == original
    assert crew.calls == crew.requests == 2 and [m for m,_ in seen] == ["scope-model","scope-model"]
    assert "150-220" in seen[0][1][0]["content"]
    assert "150–220" in seen[1][1][-1]["content"]
    assert len(list(crew.dir.glob("context/invalid-response-*.md"))) == (1 if corrects else 2)


def test_adverse_review_survives_schema_repair():
    validate = R.preserving_validator()
    with pytest.raises(ValueError):
        validate('{"verdict":"Revise","must_fix":["Correct the interpretation."],"section_fixes":"invalid"}')
    corrected = validate('{"verdict":"Accept","total":90,"must_fix":[]}')
    assert corrected["verdict"] == "Revise" and "Correct the interpretation." in corrected["must_fix"]


@pytest.mark.parametrize("corrects", [True, False])
def test_oversized_abstract_gets_one_accounted_same_model_correction(tmp_path, monkeypatch, corrects):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["abstract-model"])
    monkeypatch.setitem(B.FREE_MODELS, "abstract-model", B.ModelInfo("abstract-model", "abstract-model", 120000, 32768))
    crew = Crew("Compare archived agreement", "test", out_dir=tmp_path / "run", workspace_base=tmp_path,
                article_quality=True, long_run=True)
    crew._deep_record = {}
    corrected = ("## Abstract\n\nWe examine how the treatment of ties changes agreement between automated "
        "and human judgments in archived conversational evaluations. The analysis uses released votes "
        "and a reference implementation to reconstruct eligible comparisons under two previously defined "
        "setups, retaining the original question population and separating the origins of the evidence. "
        "We report the measured agreement counters together with question coverage and uncertainty from "
        "a shared question-level resampling procedure, rather than treating each paired comparison as an "
        "independent observation. The results show that excluding ties changes both the denominator and "
        "the interpretation of agreement, so the resulting conditional rates cannot establish an improvement "
        "in general judge reliability. This reconstruction provides a transparent account of the selected "
        "archived comparisons, but it introduces no new model judgments and does not establish how the "
        "findings transfer to other tasks, judges, or populations. The contribution is therefore a bounded "
        "numerical reproduction aided by existing code, with explicit limitations concerning selection, "
        "dependence, and the distinction between observed preference agreement and broader evaluation validity.")
    assert not A.section_issues(corrected, "Abstract")
    seen = []
    def reply(messages, key, model, **kwargs):
        seen.append((model, messages))
        kwargs["stats"].update(finish="stop", usage={"prompt": 100, "total": 20})
        return corrected if corrects and len(seen) == 2 else abstract(412)
    monkeypatch.setattr(services, "chat_complete", reply)
    section = {"title": "Abstract", "id": "abstract", "goal": "Summarize bounded reproduction", "words": 200}
    if corrects:
        result = D._section(crew, {"thesis": "Archived reproduction"}, section)
        assert result == corrected  # Accepted model prose is preserved, never chopped to fit.
    else:
        with pytest.raises(CrewError):
            D._section(crew, {"thesis": "Archived reproduction"}, section)
    assert [model for model, _ in seen] == ["abstract-model", "abstract-model"]
    assert crew.calls == crew.requests == 2
    assert crew.tokens_in == 200 and crew.tokens_out == 40
    assert "150–220" in seen[1][1][-1]["content"]
    invalid = list(crew.dir.glob("context/invalid-response-*.md"))
    assert len(invalid) == (1 if corrects else 2)
    assert all(p.read_text(encoding="utf-8") == abstract(412) for p in invalid)
