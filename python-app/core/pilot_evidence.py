"""Evidence and output checks for the Related Work pilot. All locations are local."""
from __future__ import annotations

from bisect import bisect_right
from heapq import nlargest
import json
import re

from . import manuscript_reviewer as review
from .research_project import sha

RELATIONS = {"agreement", "conflict", "uncertain", "single"}
MAX_QUOTE = 420
IGNORED = frozenset("this that from some with have their into about which these what related sources work".split())


def _words(s):
    return {w for w in re.findall(r"[^\W_]{3,}", s.casefold()) if w not in IGNORED}


def _candidates(text, words):
    # Rank literal passages. Never ask a model to reconstruct a quotation.
    for match in re.finditer(r"[^\r\n\f]{1,420}", text):
        start, end = match.span()
        strip = match.group().strip()
        if len(strip) < 4 or not any(c.isalnum() for c in strip):
            continue
        start += len(match.group()) - len(match.group().lstrip())
        end = start + len(strip)
        common = len(words & _words(strip))
        result = int(bool(re.search(r"\d", strip)))
        yield (common, result, min(120, len(strip)), -start), start, end


def extract(goal, sources):
    """Up to two exact passages per source plus a CSV header if needed."""
    rows = []
    terms = _words(goal)
    for src in sources:
        if src.scope == "metadata":
            raise ValueError(f"{src.source_id} contains metadata only. Choose an abstract or full text.")
        selected = nlargest(2, _candidates(src.text, terms))
        if not selected:
            raise ValueError(f"No readable evidence in {src.source_id}.")
        if src.path.lower().endswith((".csv", ".tsv")):
            header = next(_candidates(src.text, terms), None)
            if header and header not in selected:
                selected.append(header)
        previous = set()
        for _, start, end in sorted(selected, key=lambda item: item[1]):
            quote = src.text[start:end]
            if quote in previous:
                continue
            previous.add(quote)
            rows.append({"id": f"{src.source_id}.{len(previous)}", "source_id": src.source_id,
                         "source_sha256": src.sha256, "scope": src.scope, "start": start, "end": end,
                         "line": 1 + src.text.count("\n", 0, start),
                         "page": bisect_right(src.page_starts, start) if src.page_starts else None,
                         "quote": quote})
    return {"sources": [src.to_dict() for src in sources], "excerpts": rows}


def excerpts_to_send(evidence):
    """Do not send local paths, titles, approval records, identities or full files."""
    return [{key: item[key] for key in ("id", "scope", "quote")} for item in evidence["excerpts"]]


def local_matrix(evidence):
    """A reading grid. Never label two papers as agreeing on the basis of word overlap."""
    rows = []
    for src in evidence["sources"]:
        keys = [r["id"] for r in evidence["excerpts"] if r["source_id"] == src["source_id"]]
        rows.append({"relation": "single", "finding": "Selected source text for manual assessment.",
                     "evidence": keys})
    return {"rows": rows, "open_questions": [
        "Which results agree or conflict after checking study design, units and sample size?"
        if len(rows) > 1 else "Which independent sources could corroborate this finding?"
    ], "method": "local_extracts"}


def _clean_text(value, limit=520):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or "\x00" in value:
        raise ValueError("A finding or question has an invalid length.")
    return value.strip()


def parse_matrix(text, evidence):
    """A reply describes findings only. No returned plans, commands, tools or destinations."""
    result = json.loads(text)
    if (not isinstance(result, dict) or set(result) != {"rows", "open_questions"}
            or not isinstance(result["rows"], list) or not 1 <= len(result["rows"]) <= 20
            or not isinstance(result["open_questions"], list) or len(result["open_questions"]) > 10):
        raise ValueError("Expected an evidence matrix and open questions.")
    known = {item["id"]: item["source_id"] for item in evidence["excerpts"]}
    covered = set()
    rows = []
    for row in result["rows"]:
        if (not isinstance(row, dict) or set(row) != {"relation", "evidence", "finding"}
                or not isinstance(row["evidence"], list) or not 1 <= len(row["evidence"]) <= len(known)
                or any(not isinstance(k, str) or k not in known for k in row["evidence"])
                or not isinstance(row["relation"], str) or row["relation"] not in RELATIONS):
            raise ValueError("A finding is missing a known evidence reference.")
        keys = list(dict.fromkeys(row["evidence"]))
        sources = {known[key] for key in keys}
        if (row["relation"] in {"agreement", "conflict"} and len(sources) < 2
                or row["relation"] == "single" and len(sources) != 1):
            raise ValueError("The comparison needs distinct sources.")
        rows.append({"relation": row["relation"], "evidence": keys, "finding": _clean_text(row["finding"])})
        covered.update(sources)
    if covered != set(known.values()):
        raise ValueError("The matrix omitted one or more selected sources.")
    return {"rows": rows, "open_questions": [_clean_text(s) for s in result["open_questions"]],
            "method": "model_suggestion"}


def local_draft(evidence):
    """Label direct quotations so an extract cannot be mistaken for a reviewed synthesis."""
    lines = ["## Related Work", "", "_Reading notes · selected excerpts for assessment._", ""]
    for i, src in enumerate(evidence["sources"], 1):
        entry = next(item for item in evidence["excerpts"] if item["source_id"] == src["source_id"])
        location = f"page {entry['page']}" if entry["page"] else f"line {entry['line']}"
        lines.extend([f"Source [{i}] · {location}", "", "> " + entry["quote"], ""])
    return "\n".join(lines)


def inspect_draft(text, sources):
    """Missing or invented citations trigger a bounded repair. Semantics remain for a person."""
    text = _clean_text(text, 16000)
    if re.search(r"(?i)(?:https?://|file:|!\[|<[^>]+>|^\s*[\x60~]{3})", text, flags=re.M):
        raise ValueError("The Related Work draft must contain text and numeric citations only.")
    citations = {int(n) for n in re.findall(r"\[(\d{1,5})\]", text)}
    expected = set(range(1, len(sources) + 1))
    issues = []
    if citations - expected:
        issues.append("Remove out-of-range citations.")
    if expected - citations:
        issues.append("Cite the selected sources individually using [1], [2] and so on.")
    if re.search(r"\[(?:[sS]\d|[\d, \-]+\s*,)", text):
        issues.append("Use separate, numbered citations.")
    result = review.check_locally(text, sources)
    high = [f for f in result["findings"] if f["severity"] == "high"]
    if high:
        issues.append("Verify cited values, units and arithmetic against the selected excerpts.")
    return issues


def summary_for_review(text, sources, path):
    report = review.check_locally(text, sources, manuscript_path=path)
    summary = report["summary"]
    return {"review_id": report["review_id"], "sha256": sha(text.encode()), **summary,
            "limitations": report["limitations"], "human_review_required": True,
            "publication_ready": False}
