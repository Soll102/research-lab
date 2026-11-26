"""Bibliographic existence checks and complete, addressable audit assignments."""
from __future__ import annotations

import re

from . import crew_metadata as META

_NAMED = re.compile(r"\b([A-Z][A-Za-zÀ-ÿ'-]+)(?:\s+et\s+al\.?)?\s*\(\s*([12]\d{3})[a-z]?\s*\)")
_ETAL = re.compile(r"\b([A-Z][A-Za-zÀ-ÿ'-]+)\s+et\s+al\.?(?:\s*,?\s*\(?([12]\d{3})[a-z]?\)?)?")
_NON_AUTHORS = {"table", "figure", "section", "appendix", "python", "numpy", "wsl"}


def citation_indices(text):
    """Read numbered single, clustered and bounded range citations."""
    found = set()
    for match in re.finditer(r"\[(\d+(?:\s*(?:,|–|-)\s*\d+)*)\]", text):
        for part in re.split(r"\s*,\s*", match.group(1)):
            bounds = re.split(r"\s*[–-]\s*", part)
            a, b = int(bounds[0]), int(bounds[-1])
            if len(bounds) == 2:
                if not 1 <= a <= b <= 1000:
                    raise ValueError("Citation range is invalid or exceeds capacity")
                found.update(range(a, b + 1))
            else:
                found.add(a)
    return found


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
    for cited in citation_indices(text):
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


def remove_stale_reference_notice(document, registry):
    """Remove only the standard code-owned notice when its claim is now false."""
    from .crew import coverage_gaps
    if coverage_gaps(document, registry)["bad"]:
        return document
    lines = document.splitlines(keepends=True)
    if lines and re.match(r"^>\s*⚠\s*\*\*CITATION OUT OF RANGE\*\*", lines[0]):
        return "".join(lines[1:]).lstrip("\r\n")
    return document
