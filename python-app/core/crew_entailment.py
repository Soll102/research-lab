"""Conservative rejection checks for source support; never infer agreement from word overlap."""
from __future__ import annotations

import re

_OPEN = re.compile(
    r"\b(?:open (?:research )?(?:questions?|problems?|issues?|challenges?)|"
    r"(?:remains?|still) (?:an? )?(?:unresolved|unclear|unknown|unsolved)|"
    r"(?:left|leave|defer\w*) (?:\w+ ){0,4}(?:for|to) future work|"
    r"unclear whether|has yet to be (?:shown|demonstrated|established)|"
    r"rather than an? (?:empirically )?(?:established|demonstrated|proven) finding)\b", re.I)
_OUTCOME = re.compile(
    r"\b(?:achiev|improv|solv|resolv|enabl|allow|support|permit|provid|demonstrat|"
    r"outperform|establish|reduc|increas|facilitat|contribut|eliminat|confirm)\w*\b|"
    r"\b(?:ability|effective|capabilit\w*|prove[dsn]?|shows?|ensures?)\b|\d+\s*%", re.I)
_ABSENCE = re.compile(
    r"\b(?:(?:no|neither|none of(?: the)?)\s+(?:(?:supplied|provided|reviewed|retrieved|"
    r"included|cited|available|registered|selected|two|of the)\s+){0,3}"
    r"(?:sources?|abstracts?|papers?|stud(?:y|ies)|articles?|excerpts?|references?)|"
    r"neither (?:reports?|provides?|compares?|evaluates?|measures?|supplies)|"
    r"no (?:direct |controlled |matched |head-to-head )*comparison|"
    r"(?:absent from|not (?:reported|measured|provided|given|compared) (?:by|in)) "
    r"(?:any|either|both|the supplied) (?:sources?|papers?|abstracts?|studies))\b", re.I)
_DENIAL = re.compile(
    r"\b(?:no|not|never|without|neither|lacks?|unreported|unmeasured)\b", re.I)
_GENERIC = frozenset(
    "which these those their about other under across methods model models paper papers study "
    "studies article articles report reports reported abstract abstracts source sources available "
    "supplied provided selected neither research question questions problem problems remains"
    .split())


def _topics(text):
    return set(re.findall(r"\b[a-z]{5,}\b", text.casefold())) - _GENERIC


def support_issue(claim, evidence, paper_ids=()):
    """Return a reason to abstain, not a positive proof. Evidence contains (paper, quote) pairs."""
    groups = {}
    for idx, quote in evidence:
        sentences = re.split(r"(?<=[.!?;])\s+|,\s+(?:but|whereas|yet)\s+", quote)
        groups.setdefault(idx, []).extend(s.strip() for s in sentences if s.strip())

    if _ABSENCE.search(claim):
        # One quote from every cited source still does not show that *none*
        # reported a result. Demand an explicit, relevant limitation per source.
        topics = _topics(claim)
        refs = {idx for idx in groups if idx is not None}
        corpus = re.search(r"\b(?:no|none of the) (?:supplied|provided|retrieved|included)\b", claim, re.I)
        missing = set(paper_ids) - refs if corpus else set()
        plural = re.search(r"\b(?:neither|either|both)\b", claim, re.I)
        insufficient = any(
            not any(_DENIAL.search(s) and topics & _topics(s) for s in groups[idx])
            for idx in refs
        )
        if not refs or missing or (plural and len(refs) < 2) or insufficient:
            return ("Selected excerpts do not establish absence across the stated sources. "
                    "Cite an explicit relevant limitation for each or describe only what "
                    "these excerpts establish; do not infer absence from silence.")

    if _OUTCOME.search(claim) and not _OPEN.search(claim):
        for sentences in groups.values():
            questions = [s for s in sentences if _OPEN.search(s)]
            if not questions:
                continue
            findings = [s for s in sentences if not _OPEN.search(s)]
            shared = _topics(claim) & _topics(" ".join(questions))
            if not findings or (shared and not shared & _topics(" ".join(findings))):
                return ("A quotation describes an open problem, not evidence of a demonstrated "
                        "capability. Supply the corresponding finding or narrow the claim.")
    return ""
