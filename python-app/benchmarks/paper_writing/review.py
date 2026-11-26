"""Blinded human writing review and paper-cluster descriptive uncertainty.

Human preferences are never fabricated or replaced by model scores. Bootstrap
intervals are conditional on reviewed papers, not population reliability claims.
"""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import random
import unicodedata

from core.research_project import canonical, sha, unlinked, read_record
from core import research_reviews as H
from benchmarks.paper_writing.benchmark import load_run, write_json

AXES = {
    "clarity": "Precise, readable English; terminology and sentences explain rather than obscure.",
    "logical_flow": "Sections and paragraphs form a coherent narrative with useful transitions.",
    "argumentation": "A defensible central argument connects motivation, method, evidence and conclusion.",
    "synthesis": "Related work compares mechanisms and tradeoffs, not a catalog of summaries.",
    "evidence_presentation": "Results, conditions and caveats are explained intelligibly without raw operational clutter.",
    "concision": "Information density and appropriate detail; avoid padding and repeated caveats. Longer is not better.",
}
RUBRIC = {"schema": 1, "version": 1, "axes": AXES,
          "primary": "Overall writing preference A/tie/B, judged against the supplied task and materials.",
          "grounding": "Separate source/material-support comparison; mark unassessed when evidence is insufficient.",
          "instructions": ["Read both drafts and supplied materials before deciding.",
                           "Quote exact current draft text for each assessed dimension.",
                           "Do not reward citation quantity, word count, novelty assertions or acceptance-shaped formatting.",
                           "Evaluate supplied-evidence interpretation, not whether the underlying research deserves publication.",
                           "Blinding is imperfect: content, style and operational notices may reveal the writing approach."],
          "layout": "Not evaluated in Markdown packets; inspect rendered PDFs in a separate layout study."}


def create_packet(left_root: Path, right_root: Path, output: Path, *, seed: str = "ailabs-blind-v1", cases: list | None = None) -> dict:
    left, right = load_run(left_root), load_run(right_root)
    a, b = left["manifest"], right["manifest"]
    if not isinstance(seed, str) or not seed or len(seed) > 128:
        raise ValueError("Bounded explicit blinding seed required")
    if a["case_ids"] != b["case_ids"] or a["study_sha256"] != b["study_sha256"]:
        raise ValueError("Paired studies/ordered selected cases must match")
    if a["variant"] == b["variant"]:
        raise ValueError("Compare distinct writing variants")
    if (a["density"], a["repeat_id"]) != (b["density"], b["repeat_id"]):
        raise ValueError("Paired idea density and repetition must match")
    selected = cases if cases is not None else a["case_ids"]
    if not selected or len(set(selected)) != len(selected) or set(selected) - set(a["case_ids"]):
        raise ValueError("Unknown/duplicate/empty packet case selection")
    mismatches = []
    for field in ("config", "generation_sha256", "representation", "source_policy", "adapter"):
        if a[field] != b[field]:
            mismatches.append(field)
    prepared, decisions, bindings = {}, [], []
    # Alternating orientation balances each venue; the seed determines its first side.
    positions = defaultdict(int)
    for sid in a["case_ids"]:
        venue = a["cases"][sid]["venue"]
        flip = (int(sha((seed + ":" + venue).encode())[:8], 16) + positions[venue]) % 2 == 1
        positions[venue] += 1
        if sid not in selected:
            continue
        sides = {"A": (right if flip else left), "B": (left if flip else right)}
        pair = "pair-" + sha((seed + ":" + sid).encode())[:16] + "-r" + str(a["repeat_id"])
        lrow, rrow = left["rows"][sid], right["rows"][sid]
        ready = all(row and row["status"] == "draft_written" and row.get("document")
                    and row["diagnostics"]["has_title"] and not row["diagnostics"]["missing_sections"]
                    for row in (lrow, rrow))
        if lrow and rrow and lrow["inputs"] != rrow["inputs"]:
            raise ValueError("Paired raw materials/source evidence changed")
        binding = {"id": pair, "case_id": sid, "paper_id": a["cases"][sid]["paper_id"], "venue": venue,
                   "status": "ready" if ready else "incomplete", "orientation": "right-left" if flip else "left-right",
                   "left_status": lrow["status"] if lrow else "pending", "right_status": rrow["status"] if rrow else "pending"}
        for label, row in (("left", lrow), ("right", rrow)):
            binding[label + "_usage"] = row["production_usage"] if row else None
            binding[label + "_elapsed_seconds"] = row["elapsed_seconds"] if row else None
            binding[label + "_diagnostics"] = row.get("diagnostics") if row else None
        if ready and (not lrow.get("actual_models") or not rrow.get("actual_models")
                      or lrow["actual_models"] != rrow["actual_models"]):
            mismatches.append("actual_models:" + sid)
        if ready:
            for label, state in sides.items():
                row = state["rows"][sid]
                base = unlinked(state["root"], "cases/" + sid)
                prepared[f"review/{pair}/{label}.md"] = read_record(unlinked(base, row["document"]["path"]))
            base = unlinked(left["root"], "cases/" + sid)
            sources = json.loads(read_record(unlinked(base, "sources.json")))["sources"]
            context = {"task": "Write an English research manuscript from these reconstructed research materials.",
                       "idea": read_record(unlinked(base, "workspace/idea.md")).decode("utf8"),
                       "experimental_log": read_record(unlinked(base, "workspace/experimental_log.md")).decode("utf8"),
                       "sources": sources,
                       "evidence_scope": "Reconstructed materials and supplied source text; original research collection is not verified."}
            if len(canonical(context)) > 2 * 1024 * 1024:
                raise ValueError("Blinded context exceeds the review asset limit")
            prepared[f"review/{pair}/context.json"] = canonical(context)
            decisions.append({"id": pair, "status": "ready"})
        bindings.append(binding)
    if not decisions:
        raise ValueError("No complete paired drafts; preserve failures and use unscored draft notes instead")
    prepared["review/rubric.json"] = canonical(RUBRIC)
    if len(decisions) > 128 or sum(len(data) for data in prepared.values()) > 64 * 1024 * 1024:
        raise ValueError("Use --case to batch review packets (at most 128 ready pairs / 64 MiB)")
    output = Path(output).absolute()
    unlinked(output.parent, output.name)
    if output.exists():
        raise ValueError("Choose a fresh packet; prior reviews are immutable")
    # Validate source runs and all intended assets before writing.
    output.mkdir(parents=True)
    for rel, data in prepared.items():
        path = unlinked(output, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    write_json(output / "review/decisions.json", {"pairs": decisions})
    packet = H.freeze_packet(output)
    private = {"schema": 1, "packet_sha256": packet["sha256"], "study_sha256": a["study_sha256"],
               "split": a["split"], "density": a["density"], "config": a["config"],
               "left_variant": a["variant"], "right_variant": b["variant"],
               "left_manifest_sha256": a["sha256"], "right_manifest_sha256": b["sha256"],
               "config_matched": not mismatches, "mismatches": mismatches, "pairs": bindings,
               "rubric_sha256": sha(canonical(RUBRIC)), "left_generation": a["generation_sha256"],
               "right_generation": b["generation_sha256"],
               "scope": "Configuration matching is not equal actual usage, scientific validation or benchmark parity."}
    private["sha256"] = sha(private)
    (output / "private").mkdir()
    write_json(output / "private/comparison.json", private)
    return {"packet_sha256": packet["sha256"], "selected_pairs": len(bindings),
            "ready_pairs": len(decisions), "config_matched": not mismatches, "human_votes": 0,
            "scope": "Give reviewers only review/ and packet.json, never private/ or operator journals."}


def check_packet(root: Path) -> tuple[dict, dict]:
    packet = H.read_packet(root)
    comparison = json.loads(read_record(unlinked(Path(root), "private/comparison.json")))
    if (comparison.get("schema") != 1 or comparison.get("sha256") != sha({k: v for k, v in comparison.items() if k != "sha256"})
            or comparison.get("packet_sha256") != packet["sha256"]):
        raise ValueError("Comparison identity changed")
    if comparison["rubric_sha256"] != packet["files"].get("review/rubric.json"):
        raise ValueError("Human rubric changed")
    ids = [p["id"] for p in comparison["pairs"]]
    if len(set(ids)) != len(ids) or {p["id"] for p in packet["pairs"]} != {p["id"] for p in comparison["pairs"] if p["status"] == "ready"}:
        raise ValueError("Selected/ready pair inventory changed")
    if comparison["config_matched"] != (not comparison["mismatches"]):
        raise ValueError("Comparison matching flag disagrees with retained mismatches")
    return packet, comparison


def _literal(value, text, label):
    if not isinstance(value, str) or not 20 <= len(value) <= 400 or value not in text:
        raise ValueError(label + " must quote 20–400 exact characters from this current draft")


def validate_assessment(root: Path, pair_id: str, assessment: dict) -> dict:
    packet = H.read_packet(root)
    if pair_id not in {p["id"] for p in packet["pairs"]}:
        raise ValueError("Unknown/incomplete pair")
    texts = {label: read_record(unlinked(Path(root), f"review/{pair_id}/{label}.md")).decode("utf8")
             for label in ("A", "B")}
    if (not isinstance(assessment, dict) or set(assessment) != {"decision", "axes", "grounding", "notes"}
            or assessment["decision"] not in ("A", "tie", "B") or set(assessment["axes"]) != set(AXES)):
        raise ValueError("Human review needs an explicit overall preference and all six writing axes")
    for name, finding in assessment["axes"].items():
        if (not isinstance(finding, dict) or set(finding) != {"decision", "reason", "excerpt_a", "excerpt_b"}
                or finding["decision"] not in ("A", "tie", "B")
                or not isinstance(finding["reason"], str) or not 10 <= len(finding["reason"]) <= 600):
            raise ValueError("Each writing axis needs a human preference, reason and two draft anchors")
        _literal(finding["excerpt_a"], texts["A"], name + " A excerpt")
        _literal(finding["excerpt_b"], texts["B"], name + " B excerpt")
    grounding = assessment["grounding"]
    if not isinstance(grounding, dict) or grounding.get("decision") not in ("A", "tie", "B", "unassessed"):
        raise ValueError("Grounding must remain separately assessed or explicitly unassessed")
    if not isinstance(grounding.get("reason"), str) or not 10 <= len(grounding["reason"]) <= 600:
        raise ValueError("Grounding requires an explicit human reason")
    if grounding["decision"] == "unassessed":
        if set(grounding) != {"decision", "reason"}:
            raise ValueError("Unassessed grounding must not contain invented support")
    else:
        if set(grounding) != {"decision", "reason", "excerpt_a", "excerpt_b", "evidence_ref", "evidence_quote"}:
            raise ValueError("Assessed grounding requires exact evidence and draft anchors")
        for label in ("A", "B"):
            _literal(grounding["excerpt_" + label.lower()], texts[label], "Grounding " + label)
        context = json.loads(read_record(unlinked(Path(root), f"review/{pair_id}/context.json")))
        evidence = {"idea": context["idea"], "experimental_log": context["experimental_log"]}
        evidence.update({s["id"]: s.get("extended") or s.get("abstract") for s in context["sources"]})
        ref = grounding["evidence_ref"]
        if ref not in evidence:
            raise ValueError("Unknown grounding evidence reference")
        _literal(grounding["evidence_quote"], evidence[ref], "Grounding evidence")
    if not isinstance(assessment["notes"], str) or len(assessment["notes"]) > 1000:
        raise ValueError("Bounded human notes required")
    value = {"rubric_sha256": packet["files"]["review/rubric.json"], "assessment": assessment}
    if len(canonical(value).decode("utf8")) > 8000:
        raise ValueError("Human review exceeds the journal's bounded notes field")
    return value


def submit_review(root: Path, journal: Path, pair_id: str, assessment: dict, *, reviewer: str, decided_at: str) -> dict:
    check_packet(root)
    value = validate_assessment(root, pair_id, assessment)
    event = H.append_decision(journal, root, pair_id, assessment["decision"], reviewer=reviewer,
                              notes=canonical(value).decode("utf8"), decided_at=decided_at)
    return {"event_sha256": event["sha256"], "sequence": event["sequence"], "decision": event["decision"],
            "scope": "Explicitly submitted human judgment; the software does not authenticate expertise or independence."}


def _interval(papers: list[tuple[str, float]], seed: int = 20261124, draws: int = 2000):
    if len(papers) < 2:
        return None
    groups = defaultdict(list)
    for venue, value in papers:
        groups[venue].append(value)
    # A single paper in a venue cannot establish within-venue sampling variation.
    if any(len(values) < 2 for values in groups.values()):
        return None
    rng, samples = random.Random(seed), []
    for _ in range(draws):
        sample = [rng.choice(values) for values in groups.values() for _ in values]
        samples.append(sum(sample) / len(sample))
    samples.sort()
    return [samples[int(draws * .025)], samples[min(draws - 1, int(draws * .975))]]


def summary(root: Path, journal: Path, *, additional_packets: list | None = None) -> dict:
    states = [(Path(path), *check_packet(path)) for path in [root, *(additional_packets or [])]]
    hashes = [packet["sha256"] for _, packet, _ in states]
    if len(set(hashes)) != len(hashes):
        raise ValueError("Duplicate review packets cannot multiply evidence")
    comparison = dict(states[0][2])
    for _, _, other in states[1:]:
        for field in ("study_sha256", "split", "density", "config", "left_variant", "right_variant", "left_generation", "right_generation", "rubric_sha256"):
            if other[field] != comparison[field]:
                raise ValueError("Reports cannot mix evaluation protocols: " + field)
    comparison["pairs"] = [{**binding, "_root": path, "_packet": packet,
                             "_left_attempt": (private["left_manifest_sha256"], binding["case_id"]),
                             "_right_attempt": (private["right_manifest_sha256"], binding["case_id"])}
                            for path, packet, private in states for binding in private["pairs"]]
    comparison["mismatches"] = sorted({m for _, _, private in states for m in private["mismatches"]})
    comparison["config_matched"] = not comparison["mismatches"]
    pair_keys = [(binding["id"], binding["_packet"]["sha256"]) for binding in comparison["pairs"]]
    if len(set(pair_keys)) != len(pair_keys):
        raise ValueError("Repeated paired inventory")
    attempt_pairs = [(p["_left_attempt"], p["_right_attempt"]) for p in comparison["pairs"]]
    if len(set(attempt_pairs)) != len(attempt_pairs):
        raise ValueError("Overlapping packets cannot count the same production pair twice")
    paper_votes, venues = defaultdict(list), {}
    axis_votes = {name: defaultdict(list) for name in AXES}
    grounding_votes = defaultdict(list)
    reviewers_by_paper = defaultdict(set)
    pair_counts = {"left_wins": 0, "ties": 0, "right_wins": 0}
    reviewed_pairs = conflicts = current_votes = stale = multi_reviewer_pairs = 0
    for binding in comparison["pairs"]:
        if binding["status"] != "ready":
            continue
        packet = binding["_packet"]
        current_root = binding["_root"]
        pair = next(p for p in packet["pairs"] if p["id"] == binding["id"])
        latest = {}
        for event in H.review_history(journal, binding["id"]):
            if event["packet_sha256"] != packet["sha256"] or event["documents"] != pair["documents"]:
                stale += 1
                continue
            value = json.loads(event["notes"])
            if value.get("rubric_sha256") != comparison["rubric_sha256"]:
                raise ValueError("Saved human review rubric changed")
            validate_assessment(current_root, binding["id"], value["assessment"])
            if value["assessment"]["decision"] != event["decision"]:
                raise ValueError("Human preference and rubric assessment disagree")
            name = " ".join(unicodedata.normalize("NFKC", event["reviewer"]).split()).casefold()
            latest[name] = event
        if not latest:
            continue
        reviewed_pairs += 1
        current_votes += len(latest)
        multi_reviewer_pairs += len(latest) >= 2
        conflicts += len({e["decision"] for e in latest.values()}) > 1
        paper = binding["paper_id"]
        venues[paper] = binding["venue"]

        def score(decision):
            if decision == "tie":
                return .5
            left_label = "B" if binding["orientation"] == "right-left" else "A"
            return 1.0 if decision == left_label else 0.0

        for name, event in latest.items():
            value = score(event["decision"])
            pair_counts["left_wins" if value == 1 else "right_wins" if value == 0 else "ties"] += 1
            paper_votes[paper].append(value)
            reviewers_by_paper[paper].add(name)
            assessment = json.loads(event["notes"])["assessment"]
            for axis, finding in assessment["axes"].items():
                axis_votes[axis][paper].append(score(finding["decision"]))
            if assessment["grounding"]["decision"] != "unassessed":
                grounding_votes[paper].append(score(assessment["grounding"]["decision"]))
    means = [(venues[p], sum(values) / len(values)) for p, values in paper_votes.items()]
    preference = sum(v for _, v in means) / len(means) if means else None
    def paper_mean(bank):
        return sum(sum(v) / len(v) for v in bank.values()) / len(bank) if bank else None
    ready = sum(p["status"] == "ready" for p in comparison["pairs"])

    def resources(label):
        attempts = {p["_" + label + "_attempt"]: p for p in comparison["pairs"]}
        usages = [p[label + "_usage"] for p in attempts.values()]
        known = [u for u in usages if u is not None]
        complete = len(known) == len(usages) and all(u.get("usage_complete") and u.get("actual_tokens") is not None for u in known)
        elapsed = [p[label + "_elapsed_seconds"] for p in attempts.values()]
        return {"requests_known_subtotal": sum(u["requests"] for u in known),
                "actual_tokens": sum(u["actual_tokens"] for u in known) if complete else None,
                "actual_tokens_known_subtotal": sum(u["actual_tokens"] if u.get("actual_tokens") is not None else
                    sum(r["actual_tokens"] for r in u.get("receipts", []) if r.get("settled") and r.get("actual_tokens") is not None)
                    for u in known),
                "usage_complete": complete, "cases_with_missing_receipts": len(usages) - len(known),
                "elapsed_seconds_known_subtotal": sum(t for t in elapsed if t is not None),
                "cost": None}
    return {"schema": 1, "packet_sha256": hashes[0], "packet_sha256s": hashes, "packets": len(states),
            "study_sha256": comparison["study_sha256"],
            "split": comparison["split"], "left_variant": comparison["left_variant"], "right_variant": comparison["right_variant"],
            "config_matched": comparison["config_matched"], "mismatches": comparison["mismatches"],
            "selected_pairs": len(comparison["pairs"]), "ready_pairs": ready,
            "incomplete_pairs": len(comparison["pairs"]) - ready, "unreviewed_ready_pairs": ready - reviewed_pairs,
            "reviewed_pairs": reviewed_pairs, "human_votes": current_votes, "reviewed_papers": len(paper_votes),
            "papers_with_two_or_more_named_reviewers": sum(len(r) >= 2 for r in reviewers_by_paper.values()),
            "disagreeing_pairs": conflicts, "stale_events_excluded": stale, "vote_counts": pair_counts,
            "multi_reviewer_pairs": multi_reviewer_pairs,
            "agreement_fraction": 1 - conflicts / multi_reviewer_pairs if multi_reviewer_pairs else None,
            "left_paper_mean_preference_tie_half": preference, "bootstrap_95_ci": _interval(means),
            "axis_paper_mean_preferences": {k: paper_mean(v) for k, v in axis_votes.items()},
            "grounding_paper_mean_preference": paper_mean(grounding_votes), "grounding_reviewed_papers": len(grounding_votes),
            "resources": {label: resources(label) for label in ("left", "right")},
            "quality_validation": "no_human_evidence" if not means else "descriptive_human_evidence_not_certified",
            "scientific_validity": "unassessed", "publication_ready": False,
            "interval_scope": "Venue-stratified paper-cluster bootstrap over reviewed papers only. Reviewer votes and repetitions are not independent samples. Missing reviews are not zero-quality outcomes.",
            "limitations": ["Named reviewers are not authenticated experts or guaranteed independent.",
                            "Public accepted-paper inputs may be memorized and omit real failed-trial history.",
                            "Markdown review does not assess rendered PDF layout.",
                            "Configuration matching does not establish equal actual resource consumption."]}


def write_report(root: Path, journal: Path, output: Path, *, additional_packets: list | None = None) -> dict:
    result = summary(root, journal, additional_packets=additional_packets)
    output = Path(output).absolute()
    unlinked(output.parent, output.name)
    if output.exists():
        raise ValueError("Choose a fresh report; historical reports are immutable")
    output.mkdir(parents=True)
    result["sha256"] = sha(result)
    write_json(output / "summary.json", result)
    lines = ["# PaperWritingBench — human writing review", "",
             f"Selected pairs: {result['selected_pairs']}; ready: {result['ready_pairs']}; incomplete: {result['incomplete_pairs']}.",
             f"Human votes: {result['human_votes']}; reviewed papers: {result['reviewed_papers']}; disagreeing pairs: {result['disagreeing_pairs']}.", "",
             "Human preference is conditional on reviewed paired drafts. Missing reviews remain missing.",
             "No writing-quality score, engine winner or publication readiness is inferred without evidence.", "",
             "```json", json.dumps(result, ensure_ascii=False, indent=2), "```", ""]
    (output / "REPORT.md").write_bytes("\n".join(lines).encode("utf8"))
    return result
