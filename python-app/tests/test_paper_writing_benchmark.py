"""Offline integration contracts; synthetic archives/HTTP are not writing evidence."""
import copy
import json
from pathlib import Path
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.paper_writing import dataset as D, benchmark as B, review as R
from core.research_project import canonical, sha


@pytest.fixture
def cache(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    rows = []
    for venue in D.VENUES:
        for index in range(100):
            sid = f"{venue}_{index:010x}"
            rows.append({"venue": venue, "id": sid, "num_figures": 1, "num_tables": 1,
                         "paper_dir": f"{venue}/papers/{sid}"})
    metadata = canonical(rows)
    card = b"Synthetic test archive; not the released scientific benchmark."
    (cache / "metadata.json").write_bytes(metadata)
    (cache / "README.upstream.md").write_bytes(card)
    with zipfile.ZipFile(cache / "datasets.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for row in rows:
            prefix = "datasets/" + row["paper_dir"] + "/raw_materials/"
            archive.writestr(prefix + "idea_sparse.md", "A conditional research idea with no asserted novelty.")
            archive.writestr(prefix + "idea_dense.md", "A detailed conditional research idea with explicit methods.")
            archive.writestr(prefix + "experimental_log.md", "The supplied observation records a value of 17 under one declared condition. No significance is established.")
            archive.writestr(prefix + "original_paper_gt_citations_gpt-5-2025-08-07.json", "SECRET_EVALUATOR_ONLY")
            archive.writestr("datasets/" + row["paper_dir"] + "/" + row["id"] + ".pdf", "SECRET_ORIGINAL_PDF")
    monkeypatch.setattr(D, "METADATA_BLOB", D.blob_hash(metadata))
    monkeypatch.setattr(D, "CARD_BLOB", D.blob_hash(card))
    monkeypatch.setattr(D, "ARCHIVE_SHA256", D.file_hash(cache / "datasets.zip"))
    monkeypatch.setattr(D, "ARCHIVE_BYTES", (cache / "datasets.zip").stat().st_size)
    return cache


@pytest.fixture
def study(cache, tmp_path):
    root = tmp_path / "study"
    D.import_materials(cache, root, pilot_per_venue=2)
    return root


def source():
    return {"id": "support", "title": "A supporting study", "authors": ["A. Author"],
            "url": "https://arxiv.org/abs/1706.03762", "published": "2024-01-01",
            "abstract": "A supporting method is compared conditionally under supplied conditions.",
            "snapshot_scope": "official_abstract"}


def manuscript():
    return "# Conditional reporting\n\n" + "\n\n".join(
        f"## {heading}\n\nA conditional argument connects the supplied observation to its stated limitations. "
        "This synthetic test prose is not an independent writing-quality assessment. [1]"
        for heading in ("Abstract", "Introduction", "Related Work", "Methodology", "Results",
                        "Limitations", "Conclusion", "References"))


@pytest.fixture
def transport(tmp_path, monkeypatch):
    from core import storage, services, budget, crew
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(storage, "get_api_key", lambda: "SYNTHETIC_API_KEY")
    monkeypatch.setattr(budget.BUDGET, "wait_slot", lambda *a, **k: None)
    calls, modes = [], []

    def post(*args, **kwargs):
        calls.append(kwargs)
        assert "SECRET_EVALUATOR_ONLY" not in json.dumps(kwargs["json"])
        assert "SECRET_ORIGINAL_PDF" not in json.dumps(kwargs["json"])
        response = services.requests.Response()
        response.status_code = 200
        response._content_consumed = True
        response._content = canonical({"choices": [{"message": {"content": "A bounded synthetic reply."}, "finish_reason": "stop"}],
                                       "usage": {"prompt_tokens": 10, "completion_tokens": 10}})
        return response

    def writer(self):
        modes.append(self.deep_report)
        assert self.results["ran"] is False and self.results["metrics"] == {}
        assert not self.allow_run and not self.run_experiments
        assert self.paper_search("test") == ([], [])
        assert self.paper_fulltext("test") == ""
        self.ask("writer", "test", [{"role": "user", "content": self.local_context}], want_tokens=128)
        self.report = manuscript()
        self._write("08_report.md", self.report)
        return self.report

    monkeypatch.setattr(services.requests, "post", post)
    monkeypatch.setattr(crew.Crew, "stage8_report", writer)
    return calls, modes


def make_runs(study, tmp_path, transport):
    selected = D.load_study(study)["cases"]
    banks = {c["id"]: [source()] for c in selected}
    left, right = tmp_path / "left", tmp_path / "right"
    for variant, output in (("labs", left), ("single-pass", right)):
        B.run_study(study, output, sources=banks, variant=variant, config=B.default_config(), live=True)
    return left, right


@pytest.fixture
def packet(study, tmp_path, transport):
    left, right = make_runs(study, tmp_path, transport)
    root = tmp_path / "packet"
    R.create_packet(left, right, root)
    return root


def assessment(packet, pair, decision="A"):
    a = (packet / "review" / pair / "A.md").read_text(encoding="utf8")
    b = (packet / "review" / pair / "B.md").read_text(encoding="utf8")
    excerpt = "A conditional argument connects the supplied observation to its stated limitations."
    assert excerpt in a and excerpt in b
    return {"decision": decision, "axes": {axis: {"decision": decision, "reason": "Synthetic test operator preference only.",
                                                "excerpt_a": excerpt, "excerpt_b": excerpt} for axis in R.AXES},
            "grounding": {"decision": "unassessed", "reason": "This synthetic software test does not assess semantic support."},
            "notes": "Synthetic test attribution, not an actual expert review."}


def test_official_pin_and_metadata_are_explicit():
    assert D.REPOSITORY == "yiwen-song/PaperWritingBench"
    assert D.REVISION == "fbcfcafd042184ca954954b08dfcb92bd7942b51"
    assert D.ARCHIVE_BYTES == 1143836074
    assert D.ARCHIVE_SHA256 == "02c1a7d2e23996e37761d004ddf5cea03c7a51a490f32d617334a329aee2da7d"


def test_import_retains_real_protocol_but_excludes_gold_and_originals(study):
    saved = D.load_study(study)
    assert len(saved["cases"]) == 4
    assert len(saved["partition"]["heldout"]) == 196
    assert saved["human_review"] is None
    for case in saved["cases"]:
        value = D.writer_inputs(study, saved, case["id"])
        assert set(value) == {"idea", "experimental_log"}
        assert "17" in value["experimental_log"]
        assert "SECRET_" not in json.dumps(value)
    assert not list(study.rglob("*.pdf"))
    assert not list(study.rglob("*gt_citations*"))


def test_split_is_deterministic_venue_balanced_and_disjoint(cache):
    rows = D.checked_metadata((cache / "metadata.json").read_bytes())
    partition = D.split_metadata(rows)
    assert partition == D.split_metadata(list(reversed(rows)))
    assert len(partition["pilot"]) == 20 and len(partition["heldout"]) == 180
    assert not set(partition["pilot"]) & set(partition["heldout"])
    assert len([p for p in partition["pilot"] if p.startswith("cvpr")]) == 10


@pytest.mark.parametrize("name", ["metadata.json", "README.upstream.md", "datasets.zip"])
def test_changed_upstream_bytes_fail_before_study_creation(cache, tmp_path, name):
    with (cache / name).open("ab") as handle:
        handle.write(b"changed")
    output = tmp_path / "bad-study"
    with pytest.raises(ValueError):
        D.import_materials(cache, output)
    assert not output.exists()


@pytest.mark.parametrize("bad_name", ["../escape.md", "/absolute.md", "datasets/a/../../escape.md", "datasets/C:drive.md", "datasets/a\\evil.md"])
def test_unsafe_zip_names_are_rejected_without_extraction(tmp_path, bad_name):
    path = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(bad_name, "unsafe")
    if "\\" in bad_name:
        # Windows ZipInfo normalizes separators on creation. Put the malicious
        # bytes back into both headers to exercise a real externally supplied ZIP.
        path.write_bytes(path.read_bytes().replace(bad_name.replace("\\", "/").encode(), bad_name.encode()))
    with zipfile.ZipFile(path) as z, pytest.raises(ValueError, match="Unsafe"):
        D._members(z)
    assert not (tmp_path / "escape.md").exists()


def test_zip_symlinks_are_rejected(tmp_path):
    path = tmp_path / "link.zip"
    info = zipfile.ZipInfo("datasets/link.md")
    info.create_system = 3
    info.external_attr = 0o120777 << 16
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(info, "target")
    with zipfile.ZipFile(path) as z, pytest.raises(ValueError, match="Linked"):
        D._members(z)


def test_frozen_input_drift_is_rejected(study):
    case = D.load_study(study)["cases"][0]
    (study / case["files"]["experimental_log.md"]["path"]).write_text("Changed", encoding="utf8")
    with pytest.raises(ValueError, match="input changed"):
        D.load_study(study)


def test_selection_cannot_be_relabelled_as_heldout(study):
    saved = D.load_study(study)
    saved["partition"]["pilot"], saved["partition"]["heldout"] = saved["partition"]["heldout"], saved["partition"]["pilot"]
    saved["sha256"] = sha({k: v for k, v in saved.items() if k != "sha256"})
    (study / "study.json").write_bytes(canonical(saved))
    with pytest.raises(ValueError, match="partition"):
        D.load_study(study)


def test_live_guard_precedes_credentials_and_writes(tmp_path, monkeypatch):
    from core import storage
    monkeypatch.setattr(storage, "get_api_key", lambda: pytest.fail("Offline guard read a credential"))
    output = tmp_path / "out"
    with pytest.raises(PermissionError, match="live"):
        B.run_study(tmp_path / "absent", output, sources={}, variant="labs", config={})
    assert not output.exists()
    assert B.main(["run", "--study", "absent", "--output", str(output), "--sources", "absent.json"]) == 1


@pytest.mark.parametrize("change", [{"gold": "PRIVATE_GOLD"}, {"snapshot_scope": "original_paper"}, {"id": "cvpr2025-0000000000"}])
def test_sources_reject_evaluator_fields_scope_and_target_identity(change):
    with pytest.raises(ValueError):
        B.validate_sources([{**source(), **change}], "cvpr2025-0000000000")


@pytest.mark.parametrize("field,value", [("tokens", 1000001), ("seconds", 901), ("temperature", float("nan")), ("model", "openai/gpt-5")])
def test_live_configuration_remains_finite_and_free_only(field, value):
    with pytest.raises((ValueError, PermissionError)):
        B.validate_config({**B.default_config(), field: value})


def test_actual_crew_transport_and_single_pass_mode_are_accounted(study, tmp_path, transport):
    left, right = make_runs(study, tmp_path, transport)
    calls, modes = transport
    assert modes == [True] * 4 + [False] * 4
    assert len(calls) == 8
    for root in (left, right):
        state = B.load_run(root)
        for row in state["rows"].values():
            assert row["status"] == "draft_written"
            assert row["production_usage"]["requests"] == 1
            assert row["production_usage"]["actual_tokens"] == 20
            assert row["human_quality"] is None and row["diagnostics"]["quality_score"] is None
            assert row["diagnostics"]["measurement_fidelity"] == "unassessed_prose_log"
    assert "SYNTHETIC_API_KEY" not in (left / "manifest.json").read_text()


def test_case_source_bank_must_be_complete_before_key_access(study, tmp_path, monkeypatch):
    from core import storage
    monkeypatch.setattr(storage, "get_api_key", lambda: pytest.fail("Missing source preflight read key"))
    with pytest.raises(ValueError, match="Source-bank"):
        B.run_study(study, tmp_path / "out", sources={}, variant="labs", config=B.default_config(), live=True)
    assert not (tmp_path / "out").exists()


def test_blinded_packet_excludes_mapping_and_balances_venues(packet):
    bound, private = R.check_packet(packet)
    assert len(bound["pairs"]) == 4 and private["config_matched"]
    for venue in D.VENUES:
        orientations = [p["orientation"] for p in private["pairs"] if p["venue"] == venue]
        assert set(orientations) == {"left-right", "right-left"}
    public = "\n".join(p.read_text(encoding="utf8") for p in (packet / "review").rglob("*") if p.is_file())
    assert "SECRET_EVALUATOR" not in public and "SECRET_ORIGINAL" not in public
    assert "left_variant" not in public and "right_variant" not in public
    assert "SYNTHETIC_API_KEY" not in public
    assert all(p["id"].startswith("pair-") for p in bound["pairs"])


def test_no_human_votes_means_no_quality_score_or_interval(packet, tmp_path):
    result = R.summary(packet, tmp_path / "empty-journal")
    assert result["human_votes"] == result["reviewed_papers"] == 0
    assert result["left_paper_mean_preference_tie_half"] is None
    assert result["bootstrap_95_ci"] is None
    assert all(v is None for v in result["axis_paper_mean_preferences"].values())
    assert result["grounding_paper_mean_preference"] is None
    assert result["resources"]["left"]["actual_tokens"] == 80


def test_human_review_is_anchored_and_revisions_do_not_multiply_people(packet, tmp_path):
    _, private = R.check_packet(packet)
    pair = private["pairs"][0]["id"]
    journal = tmp_path / "journal"
    for decision in ("A", "B"):
        R.submit_review(packet, journal, pair, assessment(packet, pair, decision), reviewer="Synthetic reviewer one",
                        decided_at="2026-11-24T00:00:00Z")
    R.submit_review(packet, journal, pair, assessment(packet, pair, "A"), reviewer="Synthetic reviewer two",
                    decided_at="2026-11-24T00:00:01Z")
    result = R.summary(packet, journal)
    assert result["human_votes"] == 2 and result["reviewed_papers"] == 1
    assert result["papers_with_two_or_more_named_reviewers"] == 1
    assert result["disagreeing_pairs"] == 1
    assert result["left_paper_mean_preference_tie_half"] == .5
    assert result["bootstrap_95_ci"] is None
    assert len(list(journal.glob("*.json"))) == 3
    assert result["grounding_reviewed_papers"] == 0


def test_human_assessment_needs_each_axis_and_current_quotes(packet):
    pair = R.check_packet(packet)[0]["pairs"][0]["id"]
    bad = assessment(packet, pair)
    del bad["axes"]["concision"]
    with pytest.raises(ValueError, match="six"):
        R.validate_assessment(packet, pair, bad)
    bad = assessment(packet, pair)
    bad["axes"]["clarity"]["excerpt_a"] = "This fabricated quote is not in the manuscript."
    with pytest.raises(ValueError, match="exact"):
        R.validate_assessment(packet, pair, bad)


def test_grounding_is_separate_and_requires_literal_supplied_evidence(packet):
    pair = R.check_packet(packet)[0]["pairs"][0]["id"]
    value = assessment(packet, pair)
    row = copy.deepcopy(value["axes"]["clarity"])
    row.update(evidence_ref="experimental_log", evidence_quote="The supplied observation records a value of 17 under one declared condition.")
    value["grounding"] = row
    assert R.validate_assessment(packet, pair, value)["assessment"]["grounding"]["decision"] == "A"
    value["grounding"]["evidence_ref"] = "hidden_original_paper"
    with pytest.raises(ValueError, match="evidence"):
        R.validate_assessment(packet, pair, value)


def test_changed_packet_document_invalidates_human_review(packet, tmp_path):
    pair = R.check_packet(packet)[0]["pairs"][0]["id"]
    original = assessment(packet, pair)
    (packet / "review" / pair / "A.md").write_text("Changed document", encoding="utf8")
    with pytest.raises(ValueError, match="hash"):
        R.submit_review(packet, tmp_path / "journal", pair, original, reviewer="Synthetic reviewer",
                        decided_at="2026-11-24T00:00:00Z")
    assert not (tmp_path / "journal").exists()


def test_missing_case_receipt_stays_in_selected_coverage(study, tmp_path, transport):
    left, right = make_runs(study, tmp_path, transport)
    sid = B.load_run(left)["manifest"]["case_ids"][0]
    # Simulate a process that stopped before this case's initial receipt existed.
    (left / "cases" / sid / "receipt.json").unlink()
    assert B.load_run(left)["rows"][sid] is None
    packet = tmp_path / "partial-packet"
    R.create_packet(left, right, packet)
    result = R.summary(packet, tmp_path / "empty")
    assert result["selected_pairs"] == 4 and result["incomplete_pairs"] == 1
    assert result["ready_pairs"] == 3 and result["unreviewed_ready_pairs"] == 3
    assert result["resources"]["left"]["actual_tokens"] is None


def test_intervals_cluster_papers_and_need_within_venue_replication():
    assert R._interval([]) is None
    assert R._interval([("cvpr2025", 1)]) is None
    assert R._interval([("cvpr2025", 1), ("iclr2025", 0)]) is None
    assert R._interval([("cvpr2025", .5), ("cvpr2025", .5), ("iclr2025", .5), ("iclr2025", .5)]) == [.5, .5]


def test_compatible_batches_aggregate_without_duplicate_paper_or_usage_counts(study, tmp_path, transport):
    left, right = make_runs(study, tmp_path, transport)
    ids = B.load_run(left)["manifest"]["case_ids"]
    one, two = tmp_path / "batch-one", tmp_path / "batch-two"
    R.create_packet(left, right, one, cases=ids[:2])
    R.create_packet(left, right, two, cases=ids[2:])
    journal = tmp_path / "journal"
    for root in (one, two):
        for pair in R.check_packet(root)[0]["pairs"]:
            R.submit_review(root, journal, pair["id"], assessment(root, pair["id"], "tie"),
                            reviewer="Synthetic reviewer", decided_at="2026-11-24T00:00:00Z")
    result = R.summary(one, journal, additional_packets=[two])
    assert result["packets"] == 2 and result["selected_pairs"] == 4
    assert result["reviewed_papers"] == result["human_votes"] == 4
    assert result["left_paper_mean_preference_tie_half"] == .5 and result["bootstrap_95_ci"] == [.5, .5]
    assert result["resources"]["left"]["actual_tokens"] == 80
    with pytest.raises(ValueError, match="Duplicate"):
        R.summary(one, journal, additional_packets=[one])


def test_overlapping_review_batches_cannot_multiply_the_same_production_pair(study, tmp_path, transport):
    left, right = make_runs(study, tmp_path, transport)
    ids = B.load_run(left)["manifest"]["case_ids"]
    one, two = tmp_path / "batch-one", tmp_path / "batch-two"
    R.create_packet(left, right, one, cases=ids[:3])
    R.create_packet(left, right, two, cases=ids[1:])
    with pytest.raises(ValueError, match="Overlapping"):
        R.summary(one, tmp_path / "journal", additional_packets=[two])


def test_changed_generation_stays_descriptive_and_cannot_mix_report_protocols(study, tmp_path, transport):
    left, right = make_runs(study, tmp_path, transport)
    ids = B.load_run(left)["manifest"]["case_ids"]
    initial_packet = tmp_path / "initial-packet"
    R.create_packet(left, right, initial_packet, cases=ids[:2])
    saved = json.loads((right / "manifest.json").read_bytes())
    saved["generation"]["host"] = "different-host"
    saved["generation_sha256"] = sha(saved["generation"])
    saved["sha256"] = sha({k: v for k, v in saved.items() if k != "sha256"})
    (right / "manifest.json").write_bytes(canonical(saved))
    for sid in saved["case_ids"]:
        path = right / "cases" / sid / "receipt.json"
        receipt = json.loads(path.read_bytes())
        receipt["manifest_sha256"] = saved["sha256"]
        receipt["sha256"] = sha({k: v for k, v in receipt.items() if k != "sha256"})
        path.write_bytes(canonical(receipt))
    packet = tmp_path / "descriptive"
    result = R.create_packet(left, right, packet, cases=ids[2:])
    assert not result["config_matched"]
    report = R.summary(packet, tmp_path / "journal")
    assert "generation_sha256" in report["mismatches"] and report["human_votes"] == 0
    with pytest.raises(ValueError, match="protocols"):
        R.summary(initial_packet, tmp_path / "journal", additional_packets=[packet])


def test_input_hashes_are_bound_outside_a_rewritable_attempt_receipt(study, tmp_path, transport):
    left, _ = make_runs(study, tmp_path, transport)
    sid = B.load_run(left)["manifest"]["case_ids"][0]
    base = left / "cases" / sid
    changed = b"Replacement idea inconsistent with the frozen study projection."
    (base / "workspace/idea.md").write_bytes(changed)
    receipt = json.loads((base / "receipt.json").read_bytes())
    receipt["inputs"]["idea.md"] = sha(changed)
    receipt["sha256"] = sha({k: v for k, v in receipt.items() if k != "sha256"})
    (base / "receipt.json").write_bytes(canonical(receipt))
    with pytest.raises(ValueError, match="projection"):
        B.load_run(left)


def test_saved_case_identity_cannot_claim_another_paper(study, tmp_path, transport):
    left, _ = make_runs(study, tmp_path, transport)
    value = B.load_run(left)["manifest"]
    sid = value["case_ids"][0]
    value["cases"][sid]["paper_id"] = "iclr2025_fffffffffe"
    value["sha256"] = sha({k: v for k, v in value.items() if k != "sha256"})
    (left / "manifest.json").write_bytes(canonical(value))
    for selected in value["case_ids"]:
        path = left / "cases" / selected / "receipt.json"
        receipt = json.loads(path.read_bytes())
        receipt["manifest_sha256"] = value["sha256"]
        receipt["sha256"] = sha({k: v for k, v in receipt.items() if k != "sha256"})
        path.write_bytes(canonical(receipt))
    with pytest.raises(ValueError, match="paper identity"):
        B.load_run(left)


def test_reviewer_name_case_and_outer_whitespace_do_not_multiply_votes(packet, tmp_path):
    pair = R.check_packet(packet)[0]["pairs"][0]["id"]
    journal = tmp_path / "journal"
    for name in ("Synthetic Reviewer", "synthetic reviewer "):
        R.submit_review(packet, journal, pair, assessment(packet, pair, "tie"), reviewer=name,
                        decided_at="2026-11-24T00:00:00Z")
    result = R.summary(packet, journal)
    assert result["human_votes"] == 1 and result["papers_with_two_or_more_named_reviewers"] == 0
    assert result["multi_reviewer_pairs"] == 0 and result["agreement_fraction"] is None


def test_reports_and_studies_never_overwrite_user_artifacts(packet, tmp_path, cache, study):
    output = tmp_path / "report"
    R.write_report(packet, tmp_path / "journal", output)
    with pytest.raises(ValueError, match="fresh"):
        R.write_report(packet, tmp_path / "journal", output)
    with pytest.raises(ValueError, match="fresh"):
        D.import_materials(cache, study)


def test_cli_preserves_failed_attempts_but_returns_nonzero_and_redacts_key(study, tmp_path, transport, monkeypatch):
    from core.crew import Crew
    def fail(self):
        raise RuntimeError("SYNTHETIC_API_KEY failed before writing")
    monkeypatch.setattr(Crew, "stage8_report", fail)
    banks = {c["id"]: [source()] for c in D.load_study(study)["cases"]}
    bank_file = tmp_path / "sources.json"
    bank_file.write_bytes(canonical(banks))
    output = tmp_path / "failed-run"
    assert B.main(["run", "--live", "--study", str(study), "--sources", str(bank_file), "--output", str(output)]) == 1
    state = B.load_run(output)
    assert len(state["rows"]) == 4 and all(r["status"] == "failed" for r in state["rows"].values())
    for sid in state["rows"]:
        assert "SYNTHETIC_API_KEY" not in (output / "cases" / sid / "receipt.json").read_text()
