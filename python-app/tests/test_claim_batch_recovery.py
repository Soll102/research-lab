"""Replays batch-contract failures without network or fabricated support decisions."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_claim_batch as BATCH, crew_claims as CLAIMS, crew_evidence as E
from core import crew_graph as G, crew_protocol as P, storage
from core.crew import Crew, CrewError


def row(ref, verdict="supported", quotes=None):
    return {"claim_ref": ref, "verdict": verdict, "quote_refs": ["Q1"] if quotes is None else quotes}


def inspect(raw):
    claims, quotes = {"C1": "D1", "C2": "D2"}, {"Q1": "P1:0:20", "Q2": "P2:0:20"}
    return BATCH.inspect(raw, claims, quotes, {"D1": [1], "D2": [2]},
                         {"D1": {quotes["Q1"]}, "D2": {quotes["Q2"]}},
                         {quotes["Q1"]: 1, quotes["Q2"]: 2}, 24)


@pytest.mark.parametrize("bad", [row("wrong-ref"), {"quote_refs": []},
    {"claim_ref": "C2", "quote_refs": ["Q2"]}, row("C2", "maybe", ["Q2"]),
    row("C2", quotes=["Q999"]), row("C2", quotes=[]), row("C2", quotes=["Q2", "P2:0:20"]),
    row("C2", quotes=[["Q2"]])])
def test_individually_valid_check_survives_malformed_sibling(bad):
    checks, errors, binding, _ = inspect({"checks": [bad, row("C1")]})
    assert checks == [row("D1", quotes=["P1:0:20"])] and errors and not binding


def test_duplicate_alias_and_address_do_not_supply_an_earlier_decision():
    rows = [row("C1"), row("D1", "contradicted"), row("C2", quotes=["Q2"])]
    checks, errors, binding, duplicates = inspect({"checks": rows})
    assert checks == [row("D2", quotes=["P2:0:20"])]
    assert errors == ["Duplicate check for C1"] and not binding and duplicates == {"D1"}


def test_wrong_source_support_is_only_a_code_downgraded_uncertainty():
    checks, errors, binding, _ = inspect({"checks": [row("C1"), row("C2")]})
    assert not errors and binding
    assert checks[1]["verdict"] == "uncertain" and checks[1]["reported_model_verdict"] == "supported"


def test_invalid_json_cannot_use_nested_valid_looking_rows():
    checks, errors, binding, _ = inspect(
        '{"checks":[{"claim_ref":"C1","quote_refs":["Q1"],"verdict":"supported"},'
        '{"claim_ref":"C2","quote_refs":[Q2],"verdict":"supported"}]}')
    assert not checks and errors and not binding


@pytest.mark.parametrize("change", ["none", "untyped", "drift", "duplicate", "missing_approval", "fabricated"])
def test_only_approved_machine_rendered_table_is_outside_prose_scope(change):
    from types import SimpleNamespace
    from core import manuscript_contract as M, research_results as R
    from research_fixtures import observation

    registry = R.validate_registry([observation()])
    approval = R.approve_registry(registry, ["latency-1"], reviewer="Reviewer",
                                  approved_at="2026-11-21T00:00:00Z", inventory_sha256="a" * 64)
    crew = SimpleNamespace(task_kind="paper", research_mode="paper_from_existing_results",
                           results_registry=registry, research_approval=approval)
    tables = M.canonical_tables(registry, approval)
    if change == "fabricated":
        tables["results"] += "\n\nThe method improved by 75%."
    block = M.replace_bound_tables("<!-- labs-table:results -->", tables)
    if change == "drift":
        block = block.replace("0.125", "0.124")
    if change == "untyped":
        crew.research_mode = None
    if change == "missing_approval":
        crew.research_approval = None
    if change == "duplicate":
        block += "\n\n" + block
    claim = "Repeated observation of 0.125 s [observation:latency-1]."
    report = f"## Results\n\n{claim}\n\n{block}\n\n{claim}"
    candidates, verified = CLAIMS.article_assignment(crew, report)
    if change == "none":
        assert [c["start"] for c in candidates] == [report.index(claim), report.rindex(claim)]
        assert report[verified[0]["start"]:verified[0]["end"]] == block
        assert verified[0]["approval_sha256"] == approval["sha256"]
    else:
        assert not verified and len(candidates) > 2
        assert candidates == CLAIMS.required_candidates(report, "paper")


def test_audit_distinguishes_missing_evidence_from_quotable_claims(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    crew = Crew("Compare retrieval approaches", "offline-test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs/missing", task_kind="survey", article_quality=True)
    report = ("# Study\n\n## 1. Introduction\n\nSparse retrieval uses inverted indexing [1]. "
              "The method achieves a 90% speedup [2].")
    crew.report = report
    crew.papers = [{"title": "Sparse retrieval", "abstract": "Sparse retrieval uses inverted indexing.",
                    "url": "https://example.test/sparse"}]
    ledger = E.ensure(crew)
    seen = []

    def ask(role, stage, messages, response_validator=None, **kwargs):
        prompt = messages[0]["content"]
        assert "null/uncertain" not in prompt
        assert '"quote_refs":[],"verdict":"uncertain"' in prompt
        rows = json.JSONDecoder().raw_decode(messages[-1]["content"].split("[CLAIM CANDIDATES]\n")[1])[0]
        seen.extend(c["support_possible"] for c in rows)
        checks = [{"claim_ref": c["claim_ref"], "quote_refs": c["allowed_quote_refs"][:1],
                   "verdict": "supported" if c["support_possible"] else "uncertain"} for c in rows]
        raw = json.dumps({"checks": checks})
        response_validator(raw)
        return raw

    crew.ask = ask
    audit = G._article_claim_audit(crew, report, ledger)
    assert seen == [True]
    assert audit["assigned"] == 2 and audit["assessed"] == 1 and audit["issues"] >= 1
    assert audit["without_evidence"] == 1 and audit["skipped_empty_batches"] == 0
    assert not audit["coverage_complete"] and audit["unresolved"] == [audit["claims"][1]["claim_ref"]]
    assert audit["claims"][1]["model_verdict"] is None
    assert audit["claims"][1]["verdict"] == "uncertain"
    assert "cited paper" in audit["claims"][1]["evidence_binding_issue"]
    replay = G._article_claim_audit(crew, report, ledger)
    assert seen == [True] and replay["assessed"] == 1


def test_empty_batches_never_request_or_invent_model_decisions(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    crew = Crew("Compare trial outcomes", "offline-test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs/empty", task_kind="paper", article_quality=True)
    crew.report = "## Results\n\n" + " ".join(
        f"Trial {i} achieved a measured speedup of {i}%." for i in range(1, 7))
    crew.ask = lambda *a, **kw: pytest.fail("An empty evidence batch must stay local")
    audit = G._article_claim_audit(crew, crew.report, E.ensure(crew))
    assert audit["assigned"] == audit["without_evidence"] == len(audit["unresolved"]) == 6
    assert audit["assessed"] == 0 and not audit["coverage_complete"]
    assert audit["skipped_empty_batches"] == audit["batches"] == 2
    assert all(c["assessment_status"] == "no_eligible_evidence" and not c["grounded"]
               and c["verdict"] == "uncertain" and c["model_verdict"] is None for c in audit["claims"])
    assert not list(crew.dir.glob("context/article_audits/*/batch_*.json"))


def test_spurious_unknown_extra_id_keeps_review_incomplete_even_with_all_assigned_rows(tmp_path, monkeypatch):
    import requests
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))
    crew = Crew("Compare retrieval approaches", "offline-test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs/claim-audit", task_kind="survey", article_quality=True)
    crew.report = "# Study\n\n## 1. Introduction\n\nSparse retrieval uses inverted indexing to match documents [1]."
    crew.papers = [{"title": "Retrieval method", "abstract": "Sparse retrieval uses inverted indexing to match documents.",
                    "url": "https://example.test/sparse"}]
    seen = []

    def ask(role, stage, messages, response_validator=None, **kwargs):
        if role == "reviewer":
            return '{"verdict":"Accept","must_fix":[],"section_fixes":[]}'
        assert role == "evidence"
        for _ in range(2):
            seen.append(role)
            raw = '{"checks":[{"claim_ref":"C1","quote_refs":["Q1"],"verdict":"supported"},'
            raw += '{"claim_ref":"C99","quote_refs":["Q1"],"verdict":"supported"}]}'
            try:
                response_validator(raw)
            except ValueError:
                continue
            return raw
        pytest.fail("Audit requested more than one repair")

    crew.ask = ask
    result = G.node_reviewer(crew, {})
    audit = crew.article_audit
    assert seen == ["evidence", "evidence"] and audit["assessed"] == audit["assigned"] == 1
    assert audit["claims"][0]["verdict"] == "supported"
    assert result["verdict"] == "Revise" and not audit["coverage_complete"] and audit["status"] == "incomplete"
    assert P.readiness(crew, result, {"passed": True})["state"] == "needs_review"
    assert list(crew.dir.glob("context/article_audits/*/*_binding_fallback.json"))
    assert not list(crew.dir.glob("context/article_audits/*/batch_001.json"))


def test_provider_failure_without_validation_is_not_masked(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    crew = Crew("Compare retrieval approaches", "offline-test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs/claim-error", task_kind="survey", article_quality=True)
    crew.report = "## 1. Introduction\n\nSparse retrieval uses inverted indexing to match documents [1]."
    crew.papers = [{"title": "Sparse retrieval", "abstract": "Sparse retrieval uses inverted indexing to match documents.",
                    "url": "https://example.test/sparse"}]

    def ask(*args, **kwargs):
        raise CrewError("Provider transport unavailable")

    crew.ask = ask
    with pytest.raises(CrewError, match="Provider transport unavailable"):
        G._article_claim_audit(crew, crew.report, E.ensure(crew))


@pytest.mark.parametrize("case", ["attention-sparse", "retrieval-sparse"])
def test_exact_paired_archived_failed_batch_preserves_uncertainty(case, tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2] / "output/paired-rebench-20261220-1155/after/cases" / case
    if not root.is_dir():
        pytest.skip("Optional local archived paired-rebench receipts are not in test distribution")
    ctx = root / "context"
    archived = next(ctx.glob("article_audits/*/batch_017_addresses.json"))
    addresses = json.loads(archived.read_text(encoding="utf-8"))
    request = json.loads(next(ctx.glob("request-0040-*.json")).read_text(encoding="utf-8"))
    body = next(m["content"] for m in request["messages"] if "[CLAIM CANDIDATES]\n" in m["content"])
    displayed_claims = json.JSONDecoder().raw_decode(body.split("[CLAIM CANDIDATES]\n", 1)[1])[0]
    displayed_quotes = json.JSONDecoder().raw_decode(body.split("[QUOTE CANDIDATES]\n", 1)[1])[0]
    aliases = addresses["claims"]
    quotes = addresses["quotes"]
    ledger = json.loads((root / "evidence_ledger.json").read_text(encoding="utf-8"))
    report = (root / "08_report.md").read_text(encoding="utf-8")
    assigned = [c for c in CLAIMS.required_candidates(report, "survey") if c["claim_ref"] in aliases.values()]
    assert [c["claim_ref"] for c in assigned] == list(aliases.values())
    quoted = [{**q, "quote_ref": quotes[q["quote_ref"]]} for q in displayed_quotes]
    allowed = {aliases[c["claim_ref"]]: [quotes[q] for q in c["allowed_quote_refs"]] for c in displayed_claims}
    responses = [(ctx / f"invalid-response-{n}.md").read_text(encoding="utf-8") for n in ("0039", "0040")]
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    crew = Crew("Compare approaches", "offline-test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs/archive-replay", task_kind="survey", article_quality=True)
    crew.report = report
    crew.papers = json.loads((root / "01_papers.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(E, "ensure", lambda _: ledger)
    monkeypatch.setattr(CLAIMS, "required_candidates", lambda *a: assigned)
    monkeypatch.setattr(E, "claim_quote_bank", lambda *a, **kw: (addresses["required_citations"], quoted, allowed))
    used = []

    def ask(role, stage, messages, response_validator=None, **kwargs):
        assert role == "evidence"
        for number, raw in enumerate(responses):
            used.append(number)
            try:
                response_validator(raw)
            except ValueError:
                continue
            return raw
        pytest.fail("Exact archived failure exceeded one repair")

    crew.ask = ask
    audit = G._article_claim_audit(crew, report, ledger)
    assert used == [0, 1] and audit["status"] == "incomplete"
    assert audit["assigned"] == 4 and audit["assessed"] == 0 and not audit["coverage_complete"]
    assert audit["unresolved"] == list(aliases.values())
    assert all(r["verdict"] == "uncertain" and not r["grounded"] for r in audit["claims"])
    assert audit["incomplete_batches"][0]["missing_checks"] == list(aliases)
