"""Bibliographic existence checks and complete, addressable audit assignments."""
from __future__ import annotations

import re

from . import crew_metadata as META

_NAMED = re.compile(r"\b([A-Z][A-Za-zÀ-ÿ'-]+)(?:\s+et\s+al\.?)?\s*\(\s*([12]\d{3})[a-z]?\s*\)")
_ETAL = re.compile(r"\b([A-Z][A-Za-zÀ-ÿ'-]+)\s+et\s+al\.?(?:\s*,?\s*\(?([12]\d{3})[a-z]?\)?)?")
_NON_AUTHORS = {"table", "figure", "section", "appendix", "python", "numpy", "wsl"}
_UNREGISTERED_SOURCE_MARKER = re.compile(
    r"\[(?:notes?|workspace(?:\s+input)?|workspace\s+notes?|local(?:\s+(?:note|file|input))?|W\d+)\]",
    re.I,
)


# One grammar for bibliography, final audit and citation validation. Validation
# of a locator's *content* is not a bibliography/numbering check.
_MARKER = re.compile(r"\[(?P<content>\d[^\[\]\r\n]{0,499})\](?P<md_link>[ \t]*\()?")
_PLAIN = re.compile(r"\d{1,6}(?:\s*(?:,|[-\u2010\u2011\u2013\u2014])\s*\d{1,6})*")
_DASHES = r"[-\u2010\u2011\u2013\u2014]"
_LOC_LABEL = (r"(?:supplementary\s+)?(?:tables?|fig(?:ures?)?\.?|sec(?:tions?)?\.?|"
              r"appendi(?:x|ces)|eq(?:uations?)?\.?|pages?|pp?\.|paras?(?:graphs?)?\.?)\s+|\u00a7{1,2}\s*")
_LOC_VALUE = r"(?:[A-Za-z]?\d+(?:\.\d+)*[A-Za-z]?(?:\([A-Za-z0-9]+\))?|[A-Z])"
_LOC_ONE = rf"(?:{_LOC_LABEL}){_LOC_VALUE}(?:\s*{_DASHES}\s*{_LOC_VALUE})?"
_LOCATOR = re.compile(rf"{_LOC_ONE}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)(?:{_LOC_ONE}|{_LOC_VALUE}))*", re.I)
_LOC_ENTRY = re.compile(r"(?P<index>\d{1,6})(?:\s*,\s*|\s+)(?P<locator>.+)")
_INLINE_CODE = re.compile(r"(`+)[^`\n]+\1")


def citation_records(text):
    """Return bounded source IDs, literal locators and offsets, not source truth.

    Outside a code span, an apparent but invalid numeric citation gets an
    explicit invalid record rather than quietly behaving like an uncited claim.
    """
    text = _INLINE_CODE.sub(lambda m: " " * len(m[0]), text or "")
    for match in _MARKER.finditer(text):
        value = match["content"].strip()
        indices, locators = set(), {}
        # Inline numeric links are not registry citations. Leave the draft
        # unresolved rather than silently treating the linked citation as absent.
        invalid = match["md_link"] is not None
        for entry in value.split(";"):
            entry = entry.strip()
            if _PLAIN.fullmatch(entry):
                for part in re.split(r"\s*,\s*", entry):
                    bounds = re.split(rf"\s*{_DASHES}\s*", part)
                    a, b = int(bounds[0]), int(bounds[-1])
                    if len(bounds) == 2:
                        if not 1 <= a <= b <= 1000:
                            invalid = True
                        else:
                            indices.update(range(a, b + 1))
                    else:
                        indices.add(a)
                continue
            located = _LOC_ENTRY.fullmatch(entry)
            if not located or not _LOCATOR.fullmatch(located["locator"]):
                invalid = True
                continue
            index = int(located["index"])
            indices.add(index)
            locators.setdefault(index, []).append(located["locator"])
        yield {"start": match.start(), "end": match.end(),
               "indices": sorted(indices) if not invalid else [],
               "locators": locators if not invalid else {}, "invalid": invalid}


def citation_indices(text):
    """Read numbered singles, groups, ranges and explicit source locators."""
    return {i for record in citation_records(text) for i in record["indices"]}


def _prose(document, kind, keep_inline=False):
    from .crew_revision import split_sections
    prefix, sections = split_sections(document, kind)
    parts = [prefix] + [s["text"] for s in sections if s["title"].casefold() not in {"references", "sources"}]
    text = "\n".join(parts)
    text = re.sub(r"(?ms)^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[ \t]*$", "", text)
    return text if keep_inline else re.sub(r"`[^`\n]*`", "", text)


def reference_issues(document, papers, kind="research"):
    text = _prose(document, kind)
    registry = [META.normalize(p) for p in papers]
    issues = generated_citation_issues(document, kind)
    for match in _UNREGISTERED_SOURCE_MARKER.finditer(text):
        issues.append(f"Source marker {match.group(0)} is not a registered reference; cite only numbered registry entries.")
    records = list(citation_records(text))
    if any(row["invalid"] for row in records):
        issues.append("Invalid numeric citation or locator; use registered [n] or [n, Table/Section ...] syntax.")
    for cited in sorted({i for row in records for i in row["indices"]}):
        if not 1 <= cited <= len(registry):
            issues.append(f"Citation [{cited}] does not resolve to a registered reference.")
    if kind in {"research", "survey", "paper"}:
        mentions = list(_NAMED.finditer(text))
        starts = {m.start() for m in mentions}
        mentions += [m for m in _ETAL.finditer(text) if m.start() not in starts]
        for match in mentions:
            surname, year = match.groups()
            if surname.casefold() in _NON_AUTHORS:
                continue
            resolved = []
            for i, paper in enumerate(registry, 1):
                author_words = {word.casefold() for name in paper["authors"] for word in re.findall(r"[A-Za-zÀ-ÿ'-]+", name)}
                paper_year = str(paper.get("published") or paper.get("year") or "")[:4]
                if surname.casefold() in author_words and (year is None or paper_year == year):
                    resolved.append(i)
            if not resolved:
                issues.append(f"Named study '{match.group(0)}' has no matching author/year in the verified reference registry.")
    return list(dict.fromkeys(issues))


def generated_citation_issues(document, kind="research"):
    """Prompt labels for generated interpretations are not evidence sources."""
    text = _prose(document, kind)
    labels = re.findall(r"\[(?:KNOWLEDGE[ _-]+SYNTHESIS|SYNTHESIS|CRITIC|PLAN|REVIEWER[ _-]+FEEDBACK|IDEAS|OPTIONAL[ _-]+SKILLS|SKILLS)\](?=\s*(?:[.,;:]|$))", text, re.I | re.M)
    return [f"Generated run text label '{label}' is not an evidence citation; cite actual sources or identify the problem statement."
            for label in dict.fromkeys(labels)]


def required_candidates(document, kind="research"):
    """All detected cited/named-study/quantitative prose claims, not a sample."""
    from . import crew_evidence as E
    candidates = E.document_candidates(document, kind, limit=100000)
    required = []
    for c in candidates:
        claim = c["claim"]
        # Results tables are populated by the measured-data renderer. Their
        # cells are validated mechanically rather than as published-paper claims.
        if claim.lstrip().startswith("|"):
            continue
        if re.search(r"\[\d+\]|\d", claim) or _NAMED.search(claim) or _ETAL.search(claim):
            required.append(c)
    if len(required) > 1000:
        raise ValueError("Article has more than 1000 required claim checks; split the article instead of sampling it")
    return sorted(required, key=lambda c: c["start"])


def article_assignment(crew, document):
    """Keep the full prose scope, separating only a regenerated, approved results block."""
    candidates = required_candidates(document, crew.task_kind)
    if ("<!-- labs-table:results:start" not in document
            or getattr(crew, "research_mode", None) != "paper_from_existing_results"):
        return candidates, []
    from . import manuscript_contract as manuscript

    registry = getattr(crew, "results_registry", None)
    approval = getattr(crew, "research_approval", None)
    if not registry or not approval:
        return candidates, []
    tables = manuscript.canonical_tables(registry, approval)
    expected = manuscript.replace_bound_tables("<!-- labs-table:results -->", tables)
    blocks = [m for m in manuscript.TABLE_BLOCK.finditer(document) if m[1] == "results"]
    if len(blocks) != 1 or blocks[0][0] != expected:
        return candidates, []
    start, end = blocks[0].span()
    prose = [c for c in candidates if not (start <= c["start"] and c["end"] <= end)]
    return prose, [{"table": "results", "start": start, "end": end,
                    "approval_sha256": approval["sha256"], "registry_sha256": registry["sha256"]}]


def remove_stale_reference_notice(document, registry):
    """Remove only the standard code-owned notice when its claim is now false."""
    from .crew import coverage_gaps
    if coverage_gaps(document, registry)["bad"]:
        return document
    lines = document.splitlines(keepends=True)
    if lines and re.match(r"^>\s*⚠\s*\*\*CITATION OUT OF RANGE\*\*", lines[0]):
        return "".join(lines[1:]).lstrip("\r\n")
    return document
