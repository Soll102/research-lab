"""Run-bound semantic/source guards from verified manuscript errors."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_deep as D, crew_evidence as E, crew_report_contract as C
from core import services, storage
from core.crew import Crew, CrewError


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))
    c = Crew("Replicate the archived cells", "test", out_dir=tmp_path / "run", workspace_base=tmp_path,
             article_quality=True, long_run=True)
    c.papers = [{"id": "paper", "title": "Source paper", "authors": ["First Author"], "published": "2023",
                 "url": "https://example.test/paper", "extended": "The number of pairs grows quadratically. Table 5 contains agreement."}]
    c.results = {"ran": True, "metrics": {"accuracy": 80}}
    c._write("05_results.json", json.dumps(c.results))
    c._write("04_experiment.py", "print('measured')\n")
    c._write("report_sources/dataset.md", "Released data contain the archived votes.\r\n")
    raw = (c.dir / "report_sources/dataset.md").read_bytes()
    contract = {"schema": 1, "bindings": C.bindings(c), "sources": [
        {"id": "dataset", "title": "Dataset card", "kind": "dataset_card", "path": "report_sources/dataset.md",
         "sha256": hashlib.sha256(raw).hexdigest(), "url": "https://example.test/data", "authors": ["Dataset authors"]}],
        "facts": [{"id": "quadratic", "statement": "Pair counts grow quadratically.", "anchors": [
            {"source": "paper:1", "sha256": C.digest(c.papers[0]["extended"]),
             "quote": "number of pairs grows quadratically"}],
            "reject_patterns": ["does not scale quadratically"]},
            {"id": "target", "statement": "The target is Table 5.", "anchors": [
                {"source": "paper:1", "sha256": C.digest(c.papers[0]["extended"]),
                 "quote": "Table 5 contains agreement"}], "reject_patterns": [r"Table\s*5\s*/\s*14"]}]}
    c._write(C.FILE, json.dumps(contract))
    c._deep_record = {}
    return c


@pytest.mark.parametrize("changed", ["code", "results", "source", "quoted_paper"])
def test_stale_contract_cannot_supply_trusted_facts(crew, changed):
    if changed == "code":
        crew._write("04_experiment.py", "print('changed')\n")
    elif changed == "results":
        crew._write("05_results.json", '{"metrics":{"accuracy":99}}')
    elif changed == "source":
        crew._write("report_sources/dataset.md", "Different source")
    else:
        crew.papers[0]["extended"] = "Different source paper"
    with pytest.raises(ValueError, match="stale|changed"):
        C.load(crew)


def test_source_registry_preserves_nonpaper_citations_and_crlf_identity(crew):
    registry = C.registry(crew)
    assert len(registry) == 2 and registry[1]["citation"] == 2
    assert "[2] Dataset card" in D._references(crew)
    assert "report_sources/dataset.md" in D._references(crew)
    sources = E.build_sources(crew)
    registered = next(s for s in sources if s["source_ref"] == "REF2")
    assert registered["kind"] == "dataset_card" and registered["paper_idx"] == 2
    assert "Released data" in E.passages(sources, "archived votes", paper_indices=[1])


def test_final_citation_gate_counts_registered_artifacts_not_only_papers(crew, monkeypatch):
    from core import crew_graph as G
    crew.report = "## Introduction\n\nThe released dataset is documented [2].\n\n## References\n\n[2] Dataset card."
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node("reviewer", "review", "review", [], lambda c, ctx: {
            "verdict": "Accept", "review": {"total": 90, "must_fix": []}})])
    G.run_graph(crew, max_revise=0)
    assert "CITATION OUT OF RANGE" not in crew.report
    crew.report = crew.report.replace("## References", "An unregistered reference [3].\n\n## References")
    G.run_graph(crew, max_revise=0)
    assert "CITATION OUT OF RANGE" in crew.report


def test_stale_code_owned_citation_notice_removed_only_when_all_refs_resolve(crew):
    from core import crew_claims as CLAIMS
    notice = "> ⚠ **CITATION OUT OF RANGE** (fabricated citations): [2]\n\n"
    body = "## Introduction\n\nDataset facts [2].\n\n## References\n\n[2] Dataset."
    assert CLAIMS.remove_stale_reference_notice(notice + body, C.registry(crew)) == body
    bad = body.replace("facts [2]", "facts [3]")
    assert CLAIMS.remove_stale_reference_notice(notice + bad, C.registry(crew)) == notice + bad


def test_multiple_quotes_must_cover_every_cited_source(crew):
    report = "## Introduction\n\nThe source describes quadratic pair growth and the dataset contains released votes [1,2]."
    sources = E.build_sources(crew)
    quotes = json.loads(E.quote_prompt(sources, "quadratic released votes"))
    paper = next(q for q in quotes if q["source_ref"] == "P1F")
    dataset = next(q for q in quotes if q["source_ref"] == "REF2")
    ref = E.document_candidates(report)[0]["claim_ref"]
    both = {"claim_ref": ref, "quote_refs": [paper["quote_ref"], dataset["quote_ref"]], "verdict": "supported"}
    result = E.audit(crew, [both], report)["claims"][0]
    assert result["grounded"] and result["verdict"] == "supported"
    assert len(result["evidence"]) == 2 and result["citation_matches"]
    only = E.audit(crew, [{**both, "quote_refs": [paper["quote_ref"]]}], report)["claims"][0]
    assert not only["grounded"] and not only["citation_matches"]
    invalid = E.audit(crew, [{**both, "quote_refs": [paper["quote_ref"], "REF2:999999:9999999"]}], report)["claims"][0]
    assert not invalid["quote_found"] and invalid["verdict"] == "uncertain"
    repeated = E.audit(crew, [{**both, "quote_refs": [paper["quote_ref"], paper["quote_ref"]]}], report)["claims"][0]
    assert not repeated["grounded"]


def test_claim_quote_bank_keeps_same_source_retrieval_pools_separate():
    filler = [f"Generic evidence sentence number {i} has several ordinary words." for i in range(60)]
    sentences = filler + [
        "Alpha-specific material uses rare alphasignal calibration terminology.",
        "Beta-specific material uses rare betasignal evaluation terminology.",
    ]
    source = {"id": "paper", "source_ref": "P1F", "paper_idx": 1,
              "text": " ".join(sentences)}
    document = ("## Introduction\n\nAlphasignal calibration is documented [1].\n\n"
                "Betasignal evaluation is documented [1].")
    claims = E.document_candidates(document)
    requirements, quotes, allowed = E.claim_quote_bank([source], claims, document)
    by_text = {row["quote"]: row["quote_ref"] for row in quotes}
    alpha = next(ref for text, ref in by_text.items() if "alphasignal" in text)
    beta = next(ref for text, ref in by_text.items() if "betasignal" in text)
    first, second = (claim["claim_ref"] for claim in claims)
    assert requirements == {first: [1], second: [1]}
    assert len(allowed[first]) <= 12 and len(allowed[second]) <= 12
    assert alpha in allowed[first] and alpha not in allowed[second]
    assert beta in allowed[second] and beta not in allowed[first]
    with pytest.raises(ValueError, match="per-claim quote limit"):
        E.claim_quote_bank([source], claims, document, per_claim_limit=E.MAX_QUOTES_PER_CHECK + 1)


def test_same_source_quote_retrieved_for_another_claim_triggers_fallback(crew, monkeypatch):
    from core import crew_graph as G
    text = ("## Introduction\n\nThe first mechanism is calibrated [1].\n\n"
            "The second mechanism is evaluated [1].")
    candidates = E.document_candidates(text)
    refs = [candidate["claim_ref"] for candidate in candidates]
    sources = E.ensure(crew)["sources"]
    quotes = [row for row in json.loads(E.quote_prompt(sources, "quadratically Table 5"))
              if row["source_ref"] == "P1F"][:2]
    assert len(quotes) == 2
    monkeypatch.setattr(E, "claim_quote_bank", lambda *a, **k: (
        {refs[0]: [1], refs[1]: [1]}, quotes,
        {refs[0]: [quotes[0]["quote_ref"]], refs[1]: [quotes[1]["quote_ref"]]}))
    models = ["same-source", "correct-source"]
    monkeypatch.setitem(B.ROLE_MODELS, "evidence", models)
    for model in models:
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 120000, 32768))
    seen = []

    def reply(messages, key, model, **kwargs):
        seen.append(model)
        kwargs["stats"].update(finish="stop", usage={})
        return json.dumps({"checks": [
            {"claim_ref": "C1", "quote_ref": "Q1", "verdict": "supported"},
            {"claim_ref": "C2", "quote_ref": "Q1" if model == "same-source" else "Q2",
             "verdict": "supported"},
        ]})

    monkeypatch.setattr(services, "chat_complete", reply)
    result = G._article_claim_audit(crew, text, {"sources": sources})
    assert seen == models
    assert result["claims"][0]["verdict"] == "supported"
    assert result["claims"][1]["verdict"] == "supported"


def test_exhausted_binding_fallback_keeps_explicit_uncertainty(crew, monkeypatch):
    from core import crew_graph as G
    text = ("## Introduction\n\nThe first mechanism is calibrated [1].\n\n"
            "The second mechanism is evaluated [1].")
    candidates = E.document_candidates(text)
    refs = [candidate["claim_ref"] for candidate in candidates]
    sources = E.ensure(crew)["sources"]
    quotes = [row for row in json.loads(E.quote_prompt(sources, "quadratically Table 5"))
              if row["source_ref"] == "P1F"][:2]
    monkeypatch.setattr(E, "claim_quote_bank", lambda *a, **k: (
        {refs[0]: [1], refs[1]: [1]}, quotes,
        {refs[0]: [quotes[0]["quote_ref"]], refs[1]: [quotes[1]["quote_ref"]]}))

    def exhausted(role, stage, messages, response_validator=None, **kwargs):
        raw = json.dumps({"checks": [
            {"claim_ref": "C1", "quote_ref": "Q1", "verdict": "supported"},
            {"claim_ref": "C2", "quote_ref": "Q1", "verdict": "supported"},
        ]})
        try:
            response_validator(raw)
        except ValueError as exc:
            raise CrewError("No remaining model can pass the quote contract") from exc
        raise AssertionError("Wrong-source response must fail validation")

    crew.ask = exhausted
    result = G._article_claim_audit(crew, text, {"sources": sources})
    assert result["coverage_complete"] and result["issues"] == 1
    assert result["claims"][0]["verdict"] == "supported"
    assert result["claims"][1]["verdict"] == "uncertain"
    assert result["claims"][1]["evidence_binding_issue"]


def test_citation_clusters_and_ranges_are_checked(crew):
    from core import crew_claims as CLAIMS
    assert CLAIMS.citation_indices("Sources [1,2] and [3–5].") == {1,2,3,4,5}
    assert CLAIMS.reference_issues("Unsupported clustered citation [1,3].", C.registry(crew))


def test_positive_source_fact_does_not_approve_its_negation(crew):
    assert not C.issues(crew, "Pair counts grow quadratically.")
    assert C.issues(crew, "Pairwise comparison does not scale quadratically.")
    assert C.issues(crew, "The target is Table 5/14.")
    assert C.issues(crew, "The target is " + chr(96) + "Table 5/14" + chr(96) + ".")
    assert C.issues(crew, "Diagnostic " + chr(96) + "claim-0123456789abcdef" + chr(96) + " must not appear.")


def test_malformed_audit_ids_trigger_model_fallback_without_erasing_uncertainty(crew, monkeypatch):
    from core import crew_graph as G
    monkeypatch.setitem(B.ROLE_MODELS, "evidence", ["bad", "good"])
    for model in ("bad", "good"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 120000, 32768))
    seen = []
    def reply(messages, key, model, **kw):
        seen.append((model, messages))
        kw["stats"].update(finish="stop", usage={})
        text = messages[-1]["content"]
        claims = json.JSONDecoder().raw_decode(text.split("[CLAIM CANDIDATES]\n", 1)[1])[0]
        quotes = json.JSONDecoder().raw_decode(text.split("[QUOTE CANDIDATES]\n", 1)[1])[0]
        ref = claims[0]["claim_ref"]
        if model == "bad":
            check = {"claim_ref": ref, "quote_ref": None, "verdict": "uncertain"}
            return json.dumps({"checks": [check, check]})
        quote = next(q for q in quotes if q["source_ref"] == "P1F")
        return json.dumps({"checks": [{"claim_ref": ref, "quote_ref": quote["quote_ref"], "verdict": "supported"}]})
    monkeypatch.setattr(services, "chat_complete", reply)
    report = "## Introduction\n\nThe number of pairs grows quadratically [1]."
    audit = G._article_claim_audit(crew, report, E.ensure(crew))
    assert [m for m, _ in seen] == ["bad", "good"]
    assert audit["coverage_complete"] and audit["assigned"] == audit["assessed"] == 1
    assert audit["claims"][0]["verdict"] == "uncertain"
    assert "claim_ref" in seen[1][1][-1]["content"] and "Validator diagnostic" in seen[1][1][-1]["content"]
    assert list(crew.dir.glob("context/invalid-response-*.md"))


def test_writer_rejects_wrong_table_and_recovers_through_accounted_model_fallback(crew, monkeypatch):
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["wrong", "correct"])
    for model in ("wrong", "correct"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 120000, 32768))
    body = (" The archived comparison is restricted to the supplied observations and does not establish broader "
            "judge reliability. Source definitions and measured outputs have separate roles. Code assistance is "
            "disclosed, and limitations remain relevant to interpreting the recorded preference agreement.")
    seen = []
    def reply(messages, key, model, **kw):
        seen.append((model, messages))
        kw["stats"].update(finish="stop", usage={})
        return "## Introduction\n\nTarget Table " + ("5/14." if model == "wrong" else "5.") + body
    monkeypatch.setattr(services, "chat_complete", reply)
    result = D._section(crew, {"thesis": "Archived reproduction"},
                        {"title": "Introduction", "id": "intro", "goal": "Define the target", "words": 200})
    assert [m for m, _ in seen] == ["wrong", "wrong", "correct"]
    assert crew.calls == 3 and "5/14" not in result
    assert "reviewed_source_facts" in seen[0][1][-1]["content"]
    assert list(crew.dir.glob("context/invalid-response-*.md"))


def test_multi_cell_evidence_capacity_keeps_every_anchor_required(crew):
    source = crew.dir / "report_sources/dataset.md"
    source.write_text("Released data contain the archived votes.\n\n" + "\n\n".join(
        f"Archived measurement cell {i} preserves its corresponding counted question observations."
        for i in range(E.MAX_QUOTES_PER_CHECK+1)), encoding="utf8")
    contract = json.loads((crew.dir / C.FILE).read_text(encoding="utf8"))
    contract["sources"][0]["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    crew._write(C.FILE, json.dumps(contract))
    quotes = json.loads(E.quote_prompt(E.ensure(crew)["sources"], "Table agreement archived votes", 100000))
    refs = list(dict.fromkeys(q["quote_ref"] for q in quotes))
    assert len(refs) >= 9
    report = "## Introduction\n\nThe archived comparison is bounded by the released observations."
    claim = E.document_candidates(report, limit=100)[0]["claim_ref"]
    row = E.audit(crew, [{"claim_ref":claim,"quote_refs":refs[:9],"verdict":"supported"}], report)["claims"][0]
    assert row["grounded"] and len(row["evidence"]) == 9
    bad = E.audit(crew, [{"claim_ref":claim,"quote_refs":refs[:8]+["REF4:99999:999999"],"verdict":"supported"}], report)["claims"][0]
    assert not bad["grounded"] and bad["verdict"] == "uncertain"
    assert len(refs) > E.MAX_QUOTES_PER_CHECK
    oversized = E.audit(crew, [{"claim_ref":claim,"quote_refs":refs[:E.MAX_QUOTES_PER_CHECK+1],
        "verdict":"supported"}], report)["claims"][0]
    assert not oversized["grounded"]


def test_preliminary_and_final_validation_resolve_supplementary_registry(crew, monkeypatch):
    from core import crew_graph as G, crew_deep as DEEP, crew_state as CS
    report = "# Study\n\n## 1. Introduction\n\nReleased data contain the archived votes [2].\n\n## References\n\n[1] Source paper\n[2] Dataset card\n"
    monkeypatch.setattr(DEEP, "write", lambda *a, **k: report)
    crew.stage8_report()
    assert crew.validation["bad_citations"] == []
    assert CS.read_json(crew.dir, "08f_validation.json")["bad_citations"] == []
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node("reviewer","review","review",[],lambda c,ctx: {"verdict":"Accept","review":{"total":80,"must_fix":[]}})])
    crew.run()
    assert crew.validation["bad_citations"] == []


def test_registered_run_code_evidence_is_bound_to_the_run_citation(crew):
    crew._write("04_experiment.py", "def measure(votes):\n    return sum(vote == 'agree' for vote in votes)\n")
    crew._write("report_sources/run.md", "The registered local execution measured the archived vote comparison.\n")
    contract = json.loads((crew.dir / C.FILE).read_text(encoding="utf8"))
    contract["bindings"] = C.bindings(crew)
    contract["sources"].append({"id":"execution","kind":"run_record","title":"Local run record",
        "path":"report_sources/run.md","sha256":hashlib.sha256((crew.dir/"report_sources/run.md").read_bytes()).hexdigest()})
    crew._write(C.FILE, json.dumps(contract))
    sources = E.build_sources(crew)
    code = next(s for s in sources if s["source_ref"] == "RUNCODE")
    assert code["paper_idx"] == 3 and code["path"] == "04_experiment.py"
    quotes = json.loads(E.quote_prompt(sources, "sum vote agree", 100000))
    quote = next(q for q in quotes if q["source_ref"] == "RUNCODE")
    text = "## Introduction\n\nThe local computation sums agreeing votes [3]."
    claim = E.document_candidates(text, limit=100)[0]["claim_ref"]
    row = E.audit(crew,[{"claim_ref":claim,"quote_ref":quote["quote_ref"],"verdict":"supported"}],text)["claims"][0]
    assert row["grounded"]
    crew._write("04_experiment.py", "print('different code')\n")
    with pytest.raises(ValueError, match="invalid or stale"):
        E.build_sources(crew)


def test_explicit_report_revision_cap_preserves_measured_artifacts(crew, monkeypatch):
    from core import crew_graph as G
    seen = []
    measured = (crew.dir / "05_results.json").read_bytes()
    code = (crew.dir / "04_experiment.py").read_bytes()
    def run_graph(c, max_revise=None):
        seen.append(max_revise)
        return {}
    monkeypatch.setattr(G, "run_graph", run_graph)
    crew.run(max_revise=2)
    assert seen == [2] and crew.requests == 0
    assert (crew.dir / "05_results.json").read_bytes() == measured
    assert (crew.dir / "04_experiment.py").read_bytes() == code
    with pytest.raises(ValueError, match="0..3"):
        crew.run(max_revise=4)


def test_cited_article_audit_offers_cited_sources_instead_of_duplicate_unregistered_inputs(crew):
    from core import crew_graph as G
    copied = "The number of pairs grows quadratically. Table 5 contains agreement."
    crew._write("inputs/copied_paper.txt", copied)
    path = crew.dir / "inputs/copied_paper.txt"
    crew.local_inputs = [{"path":"copied_paper.txt","snapshot":"inputs/copied_paper.txt",
                          "bytes":len(path.read_bytes()),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}]
    contract = json.loads((crew.dir / C.FILE).read_text(encoding="utf8"))
    contract["bindings"] = C.bindings(crew)
    crew._write(C.FILE,json.dumps(contract))
    sources = E.ensure(crew)
    assert any(s["paper_idx"] is None for s in sources["sources"])
    def reply(role, stage, messages, **kwargs):
        quotes = json.JSONDecoder().raw_decode(messages[-1]["content"].split("[QUOTE CANDIDATES]\n",1)[1])[0]
        assert quotes and all(q["paper_idx"] == 1 for q in quotes)
        quote = next(q for q in quotes if "quadratically" in q["quote"])
        return json.dumps({"checks":[{"claim_ref":"C1","quote_ref":quote["quote_ref"],"verdict":"supported"}]})
    crew.ask = reply
    audited = G._article_claim_audit(crew,"## Introduction\n\nThe number of pairs grows quadratically [1].",sources)
    assert audited["coverage_complete"] and audited["issues"] == 0


def test_source_bound_requirements_apply_to_finished_requested_sections(crew):
    contract=json.loads((crew.dir/C.FILE).read_text(encoding="utf8"))
    contract["facts"][1]["section_requirements"]=[{"section":"ket_luan","message":"Identify the inspected Table 5 target.",
        "pattern_groups":[[r"target\s+is\s+Table\s+5",r"Table\s+5\s+is\s+the\s+target"]]}]
    crew._write(C.FILE,json.dumps(contract))
    assert C.requirement_issues(crew,"## 8. Conclusion and Future Work\n\nThe comparison matched.")
    assert not C.requirement_issues(crew,"## 8. Conclusion and Future Work\n\nTable 5 is the target.")
    assert not C.requirement_issues(crew,"## Introduction\n\nThe comparison matched.")
    contract["facts"][1]["section_requirements"][0]["pattern_groups"]=[[]]
    crew._write(C.FILE,json.dumps(contract))
    with pytest.raises(ValueError,match="alternative-pattern groups"):
        C.load(crew)
    contract["facts"][1]["section_requirements"][0].update(section="not_a_real_section",pattern_groups=[[r"Table 5"]])
    crew._write(C.FILE,json.dumps(contract))
    with pytest.raises(ValueError,match="unknown article scope"):
        C.load(crew)


def test_known_source_requirement_requests_correction_without_model_score_or_audit(crew,monkeypatch):
    from core import crew_graph as G
    contract=json.loads((crew.dir/C.FILE).read_text(encoding="utf8"))
    contract["facts"][1]["section_requirements"]=[{"section":"ket_luan","message":"Identify the inspected target.",
        "pattern_groups":[[r"Table\s+5"]]}]
    crew._write(C.FILE,json.dumps(contract))
    crew.report="# Study\n\n## 8. Conclusion and Future Work\n\nThe comparison was measured from the archived source observations."
    prior=b'{"verdict":"Revise","must_fix":["Preserved earlier finding"]}\r\n'
    (crew.dir/"peer_review.json").write_bytes(prior)
    monkeypatch.setattr(crew,"ask",lambda *a,**k:pytest.fail("Known source contradiction must not consume a model request"))
    monkeypatch.setattr(G,"_article_claim_audit",lambda *a:pytest.fail("Full audit is required after correction, not before"))
    reviewed=G.node_reviewer(crew,{})
    assert reviewed["verdict"]=="Revise" and reviewed["review"]["total"] is None
    assert reviewed["review"]["scored"] is False and crew.requests==0
    assert crew.article_audit["coverage_complete"] is False and crew.article_audit["assessed"]==0
    archived=list(crew.dir.glob("context/review_prechecks/*/prior_*_peer_review.json"))
    assert archived and archived[0].read_bytes()==prior
    crew.report="# Study\n\n## 8. Conclusion and Future Work\n\nTable 5 is the inspected target."
    model_calls=[]; audit_calls=[]
    def score(*a,**k):
        model_calls.append(1)
        return json.dumps({"scores":dict(novelty=20,method=20,clarity=20,honesty=20),"total":80,
                           "verdict":"Accept","section_fixes":[],"must_fix":[]})
    def audit(c,report,ledger):
        audit_calls.append(1)
        result={"claims":[],"assigned":1,"assessed":1,"issues":0,"coverage_complete":True,
                "status":"assessed","scope":"Orchestration fixture"}
        c.article_audit=result
        return result
    monkeypatch.setattr(crew,"ask",score)
    monkeypatch.setattr(G,"_article_claim_audit",audit)
    passed=G.node_reviewer(crew,{})
    assert model_calls==[1] and audit_calls==[1] and passed["review"]["total"]==80


def test_graph_routes_unscored_source_precheck_to_scoped_writer_then_fresh_review(crew,monkeypatch):
    from core import crew_graph as G, crew_article as ARTICLE, crew_revision as REV
    from core.crew import REPORT_STRUCTURES
    contract=json.loads((crew.dir/C.FILE).read_text(encoding="utf8"))
    contract["facts"][1]["section_requirements"]=[{"section":"ket_luan","message":"Identify the inspected target.",
        "pattern_groups":[[r"Table\s+5"]]}]
    crew._write(C.FILE,json.dumps(contract))
    sections=[]
    for item in REPORT_STRUCTURES["research"]:
        if item["key"]=="tham_khao":
            continue
        body=(f"The {item['key']} portion presents a bounded reconstruction from archived observations. "
              "Its conclusions depend on the specified dataset, comparison rules and analysis assumptions. "
              "The evidence does not establish performance on other tasks or replace external scientific assessment. "
              "Source observations and local calculations have distinct roles in this report.")
        if item["key"]=="tom_tat":
            body += " ".join("evidence" for _ in range(110))
        sections.append(f"## {item['title']}\n\n{body}")
    crew.report="# Fixture study\n\n"+"\n\n".join(sections)+"\n\n## References\n\n[1] Source paper.\n"
    original=crew.report
    nodes=[G.Node("writer","write","write",[],G.node_writer),
           G.Node("reviewer","review","review",["writer"],G.node_reviewer)]
    progress={"completed_layer":0,"phase":"layers","completed_nodes":["writer"],"pending_gates":[],
              "graph_signature":G.PROTOCOL.digest([(n.name,n.deps) for n in nodes]),"revise_rounds":0}
    crew._progress=progress
    crew._resume_checkpoint={"workflow_version":G.PROTOCOL.WORKFLOW_VERSION,"progress":progress,
                             "context":{"report":original}}
    calls=[]; audits=[]
    def reply(role,stage,messages,**kwargs):
        calls.append(role)
        if role=="writer":
            assert "## 8. Conclusion and Future Work" in messages[0]["content"]
            assert "Identify the inspected target" in messages[-1]["content"]
            return "## 8. Conclusion and Future Work\n\nTable 5 is the inspected target. " + sections[-1].split("\n\n",1)[1]
        assert role=="reviewer" and len(calls)==2
        return json.dumps({"scores":dict(novelty=20,method=20,clarity=20,honesty=20),"total":80,
                           "verdict":"Accept","section_fixes":[],"must_fix":[]})
    def audit(c,report,ledger):
        assert "Table 5 is the inspected target" in report
        audits.append(report)
        result={"report_sha256":G.PROTOCOL.digest(report),"claims":[],"assigned":0,"assessed":0,"issues":0,
                "coverage_complete":True,"scope":"Only orchestration is tested here","status":"assessed"}
        c.article_audit=result
        return result
    monkeypatch.setattr(crew,"ask",reply)
    monkeypatch.setattr(G,"_article_claim_audit",audit)
    monkeypatch.setattr(G,"nodes_for_kind",lambda *a,**k:nodes)
    outcome=G.run_graph(crew,max_revise=1)
    assert calls==["writer","reviewer"] and len(audits)==1 and outcome["revise_rounds"]==1
    assert outcome["verdict"]=="Accept" and not C.requirement_issues(crew,crew.report)
    _,before=REV.split_sections(original,"research"); _,after=REV.split_sections(crew.report,"research")
    old={s["id"]:s["text"] for s in before}; new={s["id"]:s["text"] for s in after}
    assert old["gioi_thieu"]==new["gioi_thieu"] and old["phuong_phap"]==new["phuong_phap"]
    assert ARTICLE.article_checks(crew.report,"research",C.registry(crew))["missing_sections"]==[]


def test_claim_specific_wrong_source_becomes_explicit_uncertainty_without_approval(crew,monkeypatch):
    from core import crew_graph as G
    monkeypatch.setitem(B.ROLE_MODELS,"evidence",["wrong-source","correct-source"])
    for name in ("wrong-source","correct-source"):
        monkeypatch.setitem(B.FREE_MODELS,name,B.ModelInfo(name,name,120000,32768))
    seen=[]
    def reply(messages,key,model,**kwargs):
        seen.append(model); kwargs["stats"].update(finish="stop",usage={})
        text=messages[-1]["content"]
        claims=json.JSONDecoder().raw_decode(text.split("[CLAIM CANDIDATES]\n",1)[1])[0]
        assert [c["required_citations"] for c in claims]==[[1],[2]]
        q1=claims[0]["quote_options_by_citation"]["1"][0]
        q2=claims[1]["quote_options_by_citation"]["2"][0]
        assert q1 not in claims[1]["allowed_quote_refs"]
        return json.dumps({"checks":[
            {"claim_ref":"C1","quote_ref":q1,"verdict":"uncertain" if model=="wrong-source" else "supported"},
            {"claim_ref":"C2","quote_ref":q1 if model=="wrong-source" else q2,"verdict":"supported"}]})
    monkeypatch.setattr(services,"chat_complete",reply)
    text="## Introduction\n\nThe number of pairs grows quadratically [1].\n\nReleased data contain the archived votes [2]."
    result=G._article_claim_audit(crew,text,E.ensure(crew))
    assert seen==["wrong-source","correct-source"] and result["coverage_complete"] and result["issues"]==1
    assert result["claims"][0]["verdict"]=="uncertain"
    assert result["claims"][1]["verdict"]=="supported" and result["claims"][1]["grounded"]


@pytest.mark.parametrize("complete",[False,True])
def test_supported_compound_claim_requires_every_declared_source(crew,monkeypatch,complete):
    from core import crew_graph as G
    monkeypatch.setitem(B.ROLE_MODELS,"evidence",["partial-source","complete-source"])
    for name in ("partial-source","complete-source"):
        monkeypatch.setitem(B.FREE_MODELS,name,B.ModelInfo(name,name,120000,32768))
    seen=[]
    def reply(messages,key,model,**kwargs):
        seen.append(model); kwargs["stats"].update(finish="stop",usage={})
        claim=json.JSONDecoder().raw_decode(messages[-1]["content"].split("[CLAIM CANDIDATES]\n",1)[1])[0][0]
        assert claim["required_citations"]==[1,2]
        selected=[claim["quote_options_by_citation"]["1"][0]]
        if model=="complete-source" and complete:
            selected.append(claim["quote_options_by_citation"]["2"][0])
        verdict = "supported" if model=="partial-source" or complete else "uncertain"
        return json.dumps({"checks":[{"claim_ref":"C1","quote_refs":selected,"verdict":verdict}]})
    monkeypatch.setattr(services,"chat_complete",reply)
    text="## Introduction\n\nThe number of pairs grows quadratically and released data contain archived votes [1,2]."
    result=G._article_claim_audit(crew,text,E.ensure(crew))
    assert seen==["partial-source","complete-source"] and result["issues"]==(0 if complete else 1)
    assert result["claims"][0]["citation_matches"] is complete
    assert result["claims"][0]["verdict"] == ("supported" if complete else "uncertain")


def test_malformed_claim_ids_still_fallback_and_preserve_valid_adverse_finding(crew,monkeypatch):
    from core import crew_graph as G
    monkeypatch.setitem(B.ROLE_MODELS,"evidence",["bad-ids","good-ids"])
    for name in ("bad-ids","good-ids"):
        monkeypatch.setitem(B.FREE_MODELS,name,B.ModelInfo(name,name,120000,32768))
    seen=[]
    def reply(messages,key,model,**kwargs):
        seen.append(model); kwargs["stats"].update(finish="stop",usage={})
        claims=json.JSONDecoder().raw_decode(messages[-1]["content"].split("[CLAIM CANDIDATES]\n",1)[1])[0]
        q1=claims[0]["quote_options_by_citation"]["1"][0]
        q2=claims[1]["quote_options_by_citation"]["2"][0]
        return json.dumps({"checks":[{"claim_ref":"C1","quote_ref":q1,
             "verdict":"uncertain" if model=="bad-ids" else "supported"},
            {"claim_ref":"wrong-id" if model=="bad-ids" else "C2","quote_ref":q2,"verdict":"supported"}]})
    monkeypatch.setattr(services,"chat_complete",reply)
    text="## Introduction\n\nThe number of pairs grows quadratically [1].\n\nReleased data contain the archived votes [2]."
    result=G._article_claim_audit(crew,text,E.ensure(crew))
    assert seen==["bad-ids","good-ids"] and result["coverage_complete"]
    assert result["claims"][0]["verdict"]=="uncertain" and result["claims"][1]["grounded"]
