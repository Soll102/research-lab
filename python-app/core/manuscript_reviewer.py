"""R2: AI Research Reviewer — local manuscript review, claim inspection, human decisions and report export.

Pure Python (no Qt, HTTP adapters, or benchmark imports).
Capabilities:
- Import an existing Markdown or plain-text manuscript together with local sources without
  requiring a prior AI writing run or web search.
- Run deterministic local checks (`check_locally`): out-of-range/missing citations, numeric
  values with unit/magnitude mismatches against structured sources, duplicate claims, and
  explicit limitation notes when sources are missing. Zero model calls.
- Classify claims into supported, contradicted, uncertain, missing_source, unverified, or
  stale (automatically invalidated when the manuscript SHA-256 changes).
- Persist attributable human reviewer decisions (`confirm`, `dismiss`, `request_revision`)
  separately from AI/local verdicts, bound to (manuscript_sha256, finding_id).
- Export structured review reports in JSON and Markdown.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from . import crew_evidence as EVIDENCE
from . import workspace as WS
from . import review_checks as CHECKS
from .research_project import json_bytes, read_bytes, read_record, sha, unlinked

REVIEW_STATE_FILE = ".labs-manuscript-review.json"
REVIEW_SCHEMA = 1

CLAIM_STATUSES = (
    "supported",
    "contradicted",
    "uncertain",
    "missing_source",
    "unverified",
    "stale",
)
SEVERITIES = ("high", "medium", "low", "info")
HUMAN_DECISIONS = ("confirm", "dismiss", "request_revision")

_CITE_RE = re.compile(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]")
_NUM_UNIT_RE = CHECKS.MEASUREMENT
_UNIT_CANON = CHECKS.UNITS


@dataclass(frozen=True)
class ReviewSource:
    source_id: str
    title: str
    text: str
    sha256: str
    scope: str = "full_text"  # "abstract", "full_text", "observation"
    citation_index: int | None = None
    path: str = ""
    page_starts: tuple[int, ...] = ()

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "sha256": self.sha256,
            "scope": self.scope,
            "citation_index": self.citation_index,
            "path": self.path,
            "chars": len(self.text),
            "text_sha256": sha(self.text.encode("utf-8")),
            "pages": len(self.page_starts),
        }


@dataclass(frozen=True)
class ReviewFinding:
    finding_id: str
    claim: str
    start: int
    end: int
    line: int
    status: str
    severity: str
    category: str
    reason: str
    suggestion: str
    source_ids: tuple[str, ...] = ()
    source_quotes: tuple[dict, ...] = ()
    stale: bool = False

    def to_dict(self) -> dict:
        return {
            "finding_id": self.finding_id,
            "claim": self.claim,
            "start": self.start,
            "end": self.end,
            "line": self.line,
            "status": self.status,
            "severity": self.severity,
            "category": self.category,
            "reason": self.reason,
            "suggestion": self.suggestion,
            "source_ids": list(self.source_ids),
            "source_quotes": [dict(q) for q in self.source_quotes],
            "stale": self.stale,
        }


def _line_number(document: str, offset: int) -> int:
    return document.count("\n", 0, max(0, offset)) + 1


def _extract_cite_numbers(text: str) -> list[int]:
    out: list[int] = []
    for match in _CITE_RE.finditer(text):
        for part in match.group(1).split(","):
            part = part.strip()
            if "-" in part or "–" in part:
                bounds = re.split(r"[-–]", part)
                if len(bounds) == 2 and bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                    lo, hi = int(bounds[0].strip()), int(bounds[1].strip())
                    if lo <= hi and hi - lo <= 50:
                        out.extend(range(lo, hi + 1))
                    else:
                        out.append(-1)
            elif part.isdigit():
                out.append(int(part))
    return out


def _extract_measurements(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in _NUM_UNIT_RE.finditer(text):
        val = CHECKS.number_key(m.group(1))
        unit = _UNIT_CANON.get(m.group(2).lower(), m.group(2).lower())
        out.append((val, unit))
    return out


def page_starts(text: str) -> tuple[int, ...]:
    return (0, *(i + 1 for i, ch in enumerate(text) if ch == "\f"))


def _local_source(sp: Path):
    from .research_documents import local_pdf_text
    suffix = sp.suffix.lower()
    if suffix == ".pdf":
        text, digest = local_pdf_text(sp)
        return text, digest, "pdf_text", page_starts(text)
    if suffix not in (".md", ".markdown", ".txt", ".log", ".csv", ".tsv", ".json", ".jsonl", ".bib", ".ris"):
        raise ValueError("Choose a readable text, table, bibliography or PDF source.")
    raw = read_bytes(sp)
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if sp.name.lower().endswith(".pdf.txt"):
        return text, sha(raw), "pdf_text", page_starts(text)
    scope = "observation" if suffix in (".csv", ".tsv", ".json", ".jsonl") else "full_text"
    if suffix in (".bib", ".ris", ".json"):
        from .crew_imported_citations import parse_material
        records, _ = parse_material(text)
        if len(records) == 1 and isinstance(records[0], dict):
            row = records[0]
            full = next((row[k] for k in ("extended", "full_text", "content", "text")
                         if isinstance(row.get(k), str) and row[k].strip()), None)
            if full:
                scope, text = "full_text", full
            elif isinstance(row.get("abstract"), str) and row["abstract"].strip():
                scope, text = "abstract", row["abstract"]
            else:
                scope = "metadata"
        elif suffix in (".bib", ".ris") or records:
            scope = "metadata"
    return text, sha(raw), scope, ()


def load_manuscript_and_sources(
    base: str | Path,
    manuscript_rel: str,
    source_rels: list[str] | tuple[str, ...] = (),
) -> tuple[str, str, tuple[ReviewSource, ...]]:
    """Compatibility interface returning the normalized text fingerprint."""
    text, file_digest, sources = load_review_documents(base, manuscript_rel, source_rels)
    return text, sha(text.encode("utf-8")), sources


def load_review_documents(base: str | Path, manuscript_rel: str, source_rels=()):
    """Read bounded local evidence and bind reviews to the original document bytes."""

    root = Path(base).expanduser().resolve()
    ms_path = unlinked(root, manuscript_rel)
    if not ms_path.is_file():
        raise FileNotFoundError(f"Manuscript not found: {manuscript_rel}")
    if ms_path.suffix.lower() == ".pdf":
        from .research_documents import local_pdf_text
        text, file_digest = local_pdf_text(ms_path)
    elif ms_path.suffix.lower() in (".md", ".txt", ".markdown"):
        raw = read_bytes(ms_path)
        file_digest = sha(raw)
        text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    else:
        raise ValueError("Choose a Markdown, plain text or text-layer PDF manuscript.")
    return text, file_digest, load_sources(root, source_rels)


def load_sources(root: Path, source_rels) -> tuple[ReviewSource, ...]:
    """Bind local evidence to file hashes, citation order and PDF page offsets."""
    if len(source_rels) > 32:
        raise ValueError("Choose up to 32 local evidence files per review.")
    sources: list[ReviewSource] = []
    total = 0
    for idx, rel in enumerate(source_rels, start=1):
        sp = unlinked(root, rel)
        if not sp.is_file():
            raise FileNotFoundError(f"Source not found: {rel}")
        s_text, digest, scope, pages = _local_source(sp)
        total += len(s_text.encode("utf-8"))
        if total > 16 * 1024 * 1024:
            raise ValueError("The combined evidence text exceeds 16 MiB.")
        sources.append(
            ReviewSource(
                source_id=f"S{idx}",
                title=sp.stem,
                text=s_text,
                sha256=digest,
                page_starts=pages,
                scope=scope,
                citation_index=idx,
                path=rel,
            )
        )
    return tuple(sources)


def _finding_record(finding: ReviewFinding, text: str, pdf: bool) -> dict:
    result = finding.to_dict()
    quotes = finding.source_quotes
    ids = {q["source_id"] for q in quotes}
    if finding.category == "ambiguous_evidence":
        location = "ambiguous"
    elif not quotes:
        location = "unlocated"
    elif ids != set(finding.source_ids) or finding.category == "measurement_not_found":
        location = "partial"
    else:
        location = "located"
    # A matching quantity or literal span is not a judgment about the surrounding claim.
    result.update(evidence_location=location, semantic_status="unverified",
                  page=text.count("\f", 0, finding.start) + 1 if pdf else None)
    return result


def check_locally(
    manuscript: str,
    sources: list[ReviewSource] | tuple[ReviewSource, ...] = (),
    *,
    kind: str = "research",
    manuscript_path: str = "",
    version_id: str = "",
) -> dict:
    """Deterministic local review: citations, numeric/unit consistency, and missing-source limits.

    Zero network or model calls.
    """
    text = manuscript.replace("\r\n", "\n").replace("\r", "\n")
    ms_sha = sha(text.encode("utf-8"))
    source_list = tuple(sources)
    by_cite_idx = {s.citation_index: s for s in source_list if s.citation_index is not None}

    candidates = EVIDENCE.document_candidates(text, kind=kind, limit=121)
    findings: list[ReviewFinding] = []
    limitations: list[str] = []

    if manuscript_path.lower().endswith(".pdf") or any(s.page_starts for s in source_list):
        limitations.append("PDF text only. Figures and reading order are not verified.")
    if any(s.scope == "metadata" for s in source_list):
        limitations.append("Bibliography metadata does not establish a claim.")
    if len(candidates) > 120:
        limitations.append("Only 120 selected passages were checked.")
    if not source_list:
        limitations.append(
            "No sources were attached. Add Evidence files in citation order, then check again."
        )

    values = {v for c in candidates[:120] for v, _ in _extract_measurements(c["claim"])}
    matches = {id(src): CHECKS.source_hits(src, values) for src in source_list} if values else {}
    for idx, cand in enumerate(candidates[:120], start=1):
        claim = cand["claim"]
        start = cand["start"]
        end = cand["end"]
        line = _line_number(text, start)
        cites = _extract_cite_numbers(claim)
        # In an exact reading-note excerpt, bracketed numbers inside the quote
        # refer to the paper's own bibliography. Require a literal source match.
        excerpt = re.fullmatch(r"Source \[(\d{1,2})\] · (?:line|page) \d+\n> (.+)", claim)
        if excerpt:
            source = by_cite_idx.get(int(excerpt[1]))
            if source and excerpt[2] in source.text:
                cites = [source.citation_index]
            else:
                excerpt = None
        measurements = _extract_measurements(claim)
        fid = f"L{idx:03d}"

        if -1 in cites:
            findings.append(ReviewFinding(
                finding_id=fid, claim=claim, start=start, end=end, line=line, status="missing_source",
                severity="medium", category="invalid_citation_range",
                reason="A citation range is reversed or too large to resolve.",
                suggestion="Check each citation number and split long ranges.",
            ))
            continue

        # Without a reference set there is no valid citation range to compare against.
        if not source_list and (cites or measurements):
            findings.append(ReviewFinding(
                finding_id=fid, claim=claim, start=start, end=end, line=line,
                status="missing_source", severity="info", category="evidence_needed",
                reason="This passage has not been verified against a source.",
                suggestion="Attach Evidence files in citation order and select Check locally.",
            ))
            continue

        # 1. Check out-of-range citations first.
        bad_cites = [c for c in cites if c not in by_cite_idx]
        if bad_cites:
            findings.append(
                ReviewFinding(
                    finding_id=fid,
                    claim=claim,
                    start=start,
                    end=end,
                    line=line,
                    status="missing_source",
                    severity="high",
                    category="citation_out_of_range",
                    reason=f"Citation(s) {bad_cites} have no matching attached source (available: 1..{len(source_list)}).",
                    suggestion="Attach the corresponding source or remove/correct the citation index.",
                )
            )
            continue

        # 2. Check measurements with units against attached sources.
        if measurements:
            search_pool = [by_cite_idx[c] for c in dict.fromkeys(cites)] if cites else list(source_list)
            unit_mismatch_quotes = []
            exact_quotes = []
            unmatched_vals = []
            conflicts = []
            ambiguous = False
            linked_ids = tuple(src.source_id for src in search_pool)
            for val, unit in dict.fromkeys(measurements):
                hits = []
                for src in search_pool:
                    by_unit = matches[id(src)].get(val, {})
                    for occurrences in by_unit.values():
                        ambiguous |= len(occurrences) > 1
                        hits.extend({**hit, "expected_unit": unit} for hit in occurrences)
                if len({hit["matched_unit"] for hit in hits}) > 1:
                    conflicts.extend(hits)
                elif not hits:
                    unmatched_vals.append(f"{val} {unit}")
                elif hits[0]["matched_unit"] == unit:
                    exact_quotes.extend(hits)
                else:
                    unit_mismatch_quotes.extend(hits)

            if ambiguous and not conflicts:
                findings.append(ReviewFinding(
                    finding_id=fid, claim=claim, start=start, end=end, line=line,
                    status="uncertain", severity="medium", category="ambiguous_evidence",
                    reason="A value appears more than once in the same source.",
                    suggestion="Compare the candidate locations and identify the intended observation.",
                    source_ids=linked_ids, source_quotes=tuple(exact_quotes + unit_mismatch_quotes),
                ))
                continue
            if conflicts:
                findings.append(ReviewFinding(
                    finding_id=fid, claim=claim, start=start, end=end, line=line,
                    status="uncertain", severity="medium", category="conflicting_units",
                    reason="The same value occurs with different units in the selected evidence.",
                    suggestion="Check which observation the sentence describes.",
                    source_ids=linked_ids,
                    source_quotes=tuple(conflicts),
                ))
                continue
            if unit_mismatch_quotes:
                q = unit_mismatch_quotes[0]
                findings.append(
                    ReviewFinding(
                        finding_id=fid,
                        claim=claim,
                        start=start,
                        end=end,
                        line=line,
                        status="contradicted",
                        severity="high",
                        category="unit_mismatch",
                        reason=(
                            f"Value {q['matched_value']} uses unit '{q['expected_unit']}' in the manuscript "
                            f"but '{q['matched_unit']}' in source {q['source_id']}."
                        ),
                        suggestion=f"Correct the unit to '{q['matched_unit']}' or verify the unit conversion.",
                        source_ids=linked_ids if cites else tuple(sorted({item["source_id"] for item in unit_mismatch_quotes})),
                        source_quotes=tuple(unit_mismatch_quotes),
                    )
                )
                continue
            if unmatched_vals:
                findings.append(
                    ReviewFinding(
                        finding_id=fid,
                        claim=claim,
                        start=start,
                        end=end,
                        line=line,
                        status="uncertain",
                        severity="medium",
                        category="measurement_not_found",
                        reason=f"Measurement(s) {', '.join(unmatched_vals)} were not found verbatim in the linked source(s).",
                        suggestion="Verify the number against the source table or cite the exact observation.",
                        source_ids=linked_ids, source_quotes=tuple(exact_quotes),
                    )
                )
                continue
            if exact_quotes and cites and set(linked_ids) != {q["source_id"] for q in exact_quotes}:
                findings.append(ReviewFinding(
                    finding_id=fid, claim=claim, start=start, end=end, line=line,
                    status="uncertain", severity="medium", category="partial_evidence",
                    reason="Only some of the cited sources contain this measurement.",
                    suggestion="Check the role of each citation.",
                    source_ids=linked_ids, source_quotes=tuple(exact_quotes),
                ))
                continue
            if exact_quotes:
                findings.append(
                    ReviewFinding(
                        finding_id=fid,
                        claim=claim,
                        start=start,
                        end=end,
                        line=line,
                        status="supported",
                        severity="info",
                        category="measurement_verified",
                        reason="The number and unit match. The meaning of the claim still needs review.",
                        suggestion="",
                        source_ids=tuple(sorted({item["source_id"] for item in exact_quotes})),
                        source_quotes=tuple(exact_quotes),
                    )
                )
                continue

        # 3. Non-measurement claim: mark whether a valid citation links it or it remains unverified.
        if cites:
            linked_ids = tuple(by_cite_idx[c].source_id for c in dict.fromkeys(cites))
            literal = excerpt[2] if excerpt else _CITE_RE.sub("", claim).strip(" \n\t.,;:!?")
            locations = [CHECKS.literal_hits(by_cite_idx[c], literal) for c in dict.fromkeys(cites)]
            ambiguous = any(len(hits) > 1 for hits in locations)
            findings.append(
                ReviewFinding(
                    finding_id=fid,
                    claim=claim,
                    start=start,
                    end=end,
                    line=line,
                    status="unverified",
                    severity="info",
                    category="ambiguous_evidence" if ambiguous else "citation_linked_needs_semantic_check",
                    reason="Citation index resolves to an attached source; semantic support has not been checked locally.",
                    suggestion="Inspect the linked source or run Review with AI on this claim.",
                    source_ids=linked_ids,
                    source_quotes=tuple(hit for group in locations for hit in group),
                )
            )
        else:
            findings.append(
                ReviewFinding(
                    finding_id=fid,
                    claim=claim,
                    start=start,
                    end=end,
                    line=line,
                    status="missing_source" if not source_list else "unverified",
                    severity="low",
                    category="uncited_claim",
                    reason="Claim has no explicit citation marker.",
                    suggestion="Add a citation if this states an empirical or literature claim.",
                )
            )

    for index, (category, reason, line, start, end) in enumerate(CHECKS.document_checks(text), 1):
        if index > 120:
            limitations.append("Additional table or calculation issues were omitted.")
            break
        findings.append(ReviewFinding(
            finding_id=f"C{index:03d}", claim=text[start:end], start=start, end=end, line=line,
            status="contradicted", severity="high", category=category, reason=reason,
            suggestion="Check the row against the header." if category.startswith("table_")
            else "Check the operands, rounding and stated result.",
        ))

    counts = {status: 0 for status in CLAIM_STATUSES}
    for f in findings:
        counts[f.status] = counts.get(f.status, 0) + 1

    evidence = [s.to_dict() for s in source_list]
    records = [_finding_record(f, text, manuscript_path.lower().endswith(".pdf")) for f in findings]
    # Never attach a decision to a recycled line number after a change in the checker.
    identity = sha([REVIEW_SCHEMA, manuscript_path, version_id, ms_sha, kind, evidence, records])
    return {
        "schema": REVIEW_SCHEMA,
        "manuscript_path": manuscript_path,
        "version_id": version_id,
        "review_id": identity if manuscript_path or version_id else "",
        "mode": "local_check",
        "manuscript_sha256": ms_sha,
        "sources": evidence,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "limitations": limitations,
        "summary": {
            "total_claims": len(findings),
            "counts": counts,
            "issues_count": sum(1 for f in findings if f.severity in ("high", "medium")),
        },
        "findings": records,
    }


def apply_manuscript_staleness(review_report: dict, current_manuscript_sha256: str) -> dict:
    """Mark findings stale when the manuscript hash changed; never inherit prior verdicts."""
    if review_report.get("manuscript_sha256") == current_manuscript_sha256:
        return dict(review_report, stale=False)
    updated_findings = [
        {**f, "stale": True, "status": "stale"}
        for f in (review_report.get("findings") or [])
    ]
    counts = {status: 0 for status in CLAIM_STATUSES}
    counts["stale"] = len(updated_findings)
    return {
        **review_report,
        "stale": True,
        "stale_reason": "Manuscript content changed since this review was generated.",
        "summary": {
            **(review_report.get("summary") or {}),
            "counts": counts,
        },
        "findings": updated_findings,
    }


def record_human_decision(
    base: str | Path,
    *,
    manuscript_sha256: str,
    finding_id: str,
    decision: str,
    reviewer: str,
    reason: str = "",
    decided_at: str | None = None,
    review_id: str = "",
) -> dict:
    """Persist a human reviewer decision separately from AI/local review results."""
    if decision not in HUMAN_DECISIONS:
        raise ValueError(f"Decision must be one of {HUMAN_DECISIONS}")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Reviewer attribution is required")
    if decision == "dismiss" and not reason.strip():
        raise ValueError("Dismissing a finding requires a written reason")
    if not manuscript_sha256 or not finding_id:
        raise ValueError("manuscript_sha256 and finding_id are required")

    root = Path(base).expanduser().resolve()
    entry = {
        "id": uuid4().hex,
        "review_id": review_id,
        "manuscript_sha256": manuscript_sha256,
        "finding_id": finding_id,
        "decision": decision,
        "reviewer": reviewer.strip(),
        "reason": reason.strip(),
        "decided_at": decided_at or datetime.now(timezone.utc).isoformat(),
    }
    with WS.metadata_update(root):
        existing = load_human_decisions(root)
        envelope = {"schema": REVIEW_SCHEMA, "decisions": [*existing, entry]}
        raw = json.dumps(envelope, ensure_ascii=False, indent=2).encode("utf-8")
        if len(raw) > 32 * 1024 * 1024:
            raise ValueError("Review history exceeds 32 MiB.")
        WS.atomic_write(unlinked(root, REVIEW_STATE_FILE), raw, base=root)
    return entry


def load_human_decisions(
    base: str | Path,
    *,
    manuscript_sha256: str | None = None,
    review_id: str | None = None,
) -> list[dict]:
    """Read human reviewer decisions, optionally filtered to one manuscript version."""
    root = Path(base).expanduser().resolve()
    path = unlinked(root, REVIEW_STATE_FILE)
    if not path.is_file():
        return []
    envelope = json_bytes(read_record(path))
    if (not isinstance(envelope, dict) or envelope.get("schema") != REVIEW_SCHEMA
            or not isinstance(envelope.get("decisions"), list)
            or not all(isinstance(d, dict) for d in envelope["decisions"])):
        raise ValueError("Invalid review decision history. Restore a valid copy first.")
    return [d for d in envelope["decisions"]
            if (manuscript_sha256 is None or d.get("manuscript_sha256") == manuscript_sha256)
            and (review_id is None or d.get("review_id", "") == review_id)]


def export_review_report(
    review_report: dict,
    human_decisions: list[dict] | tuple[dict, ...] = (),
    *,
    fmt: str = "markdown",
    assessments=(),
) -> str:
    """Export a review report keeping automated findings and human decisions separate."""
    ms_sha = review_report.get("manuscript_sha256", "")
    matching_decisions = [d for d in human_decisions if d.get("manuscript_sha256") == ms_sha
                          and d.get("review_id", "") == review_report.get("review_id", "")]
    matching_ai = [a for a in assessments if a.get("review_id") == review_report.get("review_id")]
    if fmt == "json":
        return json.dumps(
            {
                "schema": REVIEW_SCHEMA,
                "automated_review": review_report,
                "ai_assessments": matching_ai,
                "human_decisions": matching_decisions,
            },
            ensure_ascii=False,
            indent=2,
        )
    if fmt != "markdown":
        raise ValueError("Supported export formats are 'markdown' and 'json'")

    by_finding: dict[str, list[dict]] = {}
    for d in matching_decisions:
        by_finding.setdefault(str(d.get("finding_id") or ""), []).append(d)

    lines = [
        "# Manuscript Review Report",
        "",
        f"- Manuscript SHA-256: `{ms_sha}`",
        f"- Draft: {review_report.get('manuscript_path', '')} {review_report.get('version_id', '')}",
        f"- Mode: `{review_report.get('mode', 'local_check')}`",
        f"- Stale: `{bool(review_report.get('stale', False))}`",
        f"- Total claims checked: {review_report.get('summary', {}).get('total_claims', 0)}",
        f"- High/medium issues: {review_report.get('summary', {}).get('issues_count', 0)}",
        "",
    ]
    limitations = review_report.get("limitations") or []
    if limitations:
        lines.append("## Limitations")
        for lim in limitations:
            lines.append(f"- {lim}")
        lines.append("")

    lines.append("## Automated Findings")
    for f in review_report.get("findings") or []:
        fid = f.get("finding_id", "")
        lines.append(
            f"### {fid} · [{f.get('severity', 'info').upper()}] {f.get('status', '')} (line {f.get('line', 0)})"
        )
        lines.append(f"- Claim: {f.get('claim', '')}")
        lines.append(f"- Reason: {f.get('reason', '')}")
        lines.append(f"- Location: {f.get('evidence_location', 'unlocated')} · Meaning: {f.get('semantic_status', 'unverified')}")
        if f.get("page"):
            lines.append(f"- Manuscript page: {f['page']}")
        if f.get("source_ids"):
            lines.append(f"- Sources: {', '.join(f['source_ids'])}")
        for q in f.get("source_quotes", ()):
            lines.append(f"- {q['source_id']} · {q['scope']} · {CHECKS.location_label(q)} "
                         f"· characters {q['start'] + 1}–{q['end']} "
                         f"· SHA-256 {q['source_sha256']} — {q['quote']}")
        if f.get("suggestion"):
            lines.append(f"- Suggestion: {f['suggestion']}")
        for assessment in matching_ai:
            if assessment["finding_id"] == fid:
                lines.append(f"- AI assessment · {assessment['usage']['model']} · {assessment['verdict']}")
                for key in ("argument", "method", "evidence", "reproducibility", "suggestion"):
                    lines.append(f"  - {key.capitalize()} · {assessment[key]}")
        decs = by_finding.get(fid, [])
        if decs:
            lines.append("- Human decisions:")
            for d in decs:
                note = f" — {d['reason']}" if d.get("reason") else ""
                lines.append(f"  - `{d['decision']}` by {d['reviewer']} at {d['decided_at']}{note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
