"""Genre-specific editorial policy and an advisory, never publishing, scorecard.

The manuscript generator, reviewer JSON, workflow approval and claim audit are
not independent editorial ratings. Only a separate caller can supply a rubric
for this exact draft. A score is not authorization or proof of authorship.
"""
from __future__ import annotations

import hashlib
import re

GAP_HEADINGS = ("What can be concluded", "What to measure", "How to decide")
GAP_LIMIT = 350
EXPLAINER_HEADINGS = ("Decision in brief", "What the evidence supports",
                      "How to verify it", "Limits and next step")
EXPLAINER_MIN_WORDS = 800
EXPLAINER_MAX_WORDS = 1200
EXPLAINER_ALIASES = (
    ("short answer", "the takeaway", "bottom line", "key takeaway"),
    ("what the studies show", "evidence and tradeoffs", "evidence and trade-offs"),
    ("how to test it", "how to measure it", "a controlled test"),
    ("limits and next steps", "limitations and next steps", "limits and what to do next"),
)
EXPLAINER_REVIEW_PREFIXES = ("Explainer heading review:", "Explainer over length:", "Explainer under length:")
GAP_RULE = (
    "This is a short evidence-gap brief, not a full survey. Aim for 180-300 words "
    f"and at most {GAP_LIMIT} in all. No References or draft note. Do not require a conventional abstract "
    "or literature review. Give a one- or two-sentence answer naming the specific "
    "unknown, then a proposed test with controls, measurements and a decision rule "
    "including when to withhold judgment. No invented data, citations, completed "
    "tests, ranking or claim that no study exists. Do not repeat the lack of data. "
    "Use a natural action or question as the title, naming the decision, not a string of "
    "keywords. Open with the direct answer, not a description of an evidence packet."
)
PERFORMANCE_RULE = (
    " For a timing comparison, first require equivalent work and correct outputs "
    "(reference answer or agreed tolerance); exclude invalid runs. Set a practically "
    "meaningful time difference before measuring. Use the same representative input "
    "within each pair, control power and background load, warm up consistently, then "
    "interleave methods with alternating AB/BA or randomized order. Give a concrete "
    "pilot size (for example, ten pairs) as a suggestion, not a guarantee or an observed count. Define what the "
    "timer includes. For each matched pair subtract the two elapsed times in a stated "
    "direction; report the median paired difference and its spread. Interpret the sign "
    "and units. Spread is descriptive: do not infer confidence from overlap of separate "
    "ranges or IQRs. If the gain is negligible, unstable or order-dependent, withhold "
    "a ranking and state the next check."
)
EVIDENCE_RULE = (
    "Scope omissions to the supplied abstracts or passages, not whole papers or the field. "
    "A reported comparison is not necessarily a controlled comparison. Check the exact "
    "task, metric, baseline, split and changed components before ranking systems or "
    "attributing a gain to one component. Distinguish a documented capability from a "
    "measured effect. Keep workflow logs, private paths and workspace notes out of prose."
)

EMPIRICAL_DECISION_RULE = (
    " For proposed go/no-go comparisons, predefine the primary outcome and the smallest practically "
    "useful improvement in its units, then estimate the paired effect on the same held-out cases and "
    "an uncertainty interval across those cases. A p-value alone is not a deployment criterion. "
    "State a useful decision rule, for example that the lower confidence bound must clear the "
    "minimum useful gain and resource guardrails. An interval spanning that threshold is "
    "inconclusive. Non-significance does not establish no effect or equivalence. Do not invent "
    "a measured effect, a confidence bound or a threshold already chosen by the reader."
)
RETRIEVAL_DESIGN_RULE = (
    " For a retrieval ablation, hold the reader/generator, questions, prompt policy, decoding and "
    "scoring fixed. Test real retrieval, no context, and random context as separate arms where "
    "helpfulness and relevance are both at issue. Match random context to retrieved context in "
    "passage count and token budget; no context tests the added-context effect, while random "
    "context controls for having context at all. For changing index age, fix other settings and "
    "score correctness against reference answers for the chosen as-of year. Report answer flips "
    "separately as sensitivity, not accuracy: a changed answer can be right or wrong."
)


def _retrieval_qa(value):
    return bool(re.search(r"\b(?:retriev\w+|DPR|RAG)\b", value, re.I) and
                re.search(r"\b(?:question[- ]answer\w*|QA|DPR|RAG|answer (?:quality|accuracy|correctness))\b",
                          value, re.I))


def method_rule(crew):
    return EMPIRICAL_DECISION_RULE + (RETRIEVAL_DESIGN_RULE if _retrieval_qa(crew.question) else "")


_NO_SIGNIFICANCE = (
    r"(?:\bnon[- ]significan(?:t|ce)\b|\bnot (?:statistically )?significant\b"
    r"|\b(?:no|lack of) (?:statistically )?significant (?:gain|effect|benefit|difference|improvement)\b"
    r"|\b(?:does|do|did) not [^,;.!?]{0,95}\bstatistically significant\b)"
)
_NO_BENEFIT = (
    r"(?:no (?:practical |meaningful )?(?:effect|benefit|improvement)\b"
    r"|(?:retrieval|the (?:method|approach|intervention|treatment|change|system)) "
    r"(?:is not helping|(?:does|did) not (?:help|work|improve)|(?:has|had|provides|offers|yields) no (?:effect|benefit)))"
)
_CONTROL_CHOICE = re.compile(
    r"\b(?:no[- ](?:context|retrieval)|without (?:context|retrieval))\s+"
    r"(?:or|and/or)\s+(?:a |the |fixed |length[- ]matched |matched |shuffled )*"
    r"random(?:ly selected)?[- ](?:passages?|contexts?|documents?)\b", re.I,
)
_EFFECT_RULE = re.compile(
    r"\b(?:minimum (?:useful|meaningful|practical)|smallest (?:useful|meaningful|practical)"
    r"|practic\w+ (?:effect|threshold)|prespecif\w+ (?:benefit|effect|margin|threshold)"
    r"|noninferiority|equivalence (?:bounds?|margin))\b", re.I,
)
_INTERVAL = re.compile(r"\b(?:confidence|credible|uncertainty) (?:interval|bound)s?\b", re.I)
_INDEX_AGE = re.compile(
    r"\b(?:index vintage|index age|index dates?|(?:older|newer|stale|dated) index|"
    r"index vintages?|(?:old|new) (?:index snapshot|index))\b", re.I,
)
_FLIPS = re.compile(
    r"\b(?:flip rates?|answer flips?|whether answers change|answers? (?:change|flip))\b", re.I,
)
_TIMED_TRUTH = re.compile(
    r"\b(?:as[- ]of (?:date|year|time)|date[- ]specific|year[- ]specific|"
    r"time[- ]stamped (?:reference|gold|ground truth)|correct(?:ness)? (?:for|in) (?:each|the chosen|the target) year"
    r"|(?:reference|gold) answers? for (?:each|the chosen|the target) (?:date|year))\b", re.I,
)
_NEGATION_NOTICE = re.compile(
    r"\b(?:do(?:es)? not|did not|cannot|can not|not enough to|rather than|is not proof|is not evidence)"
    r"\b[^;.!?]{0,60}\b(?:show|prove|establish|imply|mean|demonstrate|correctness|accuracy)\b", re.I,
)


def method_review_issues(report, question=""):
    """Flag narrow decision-rule defects, not missing facts in a published study."""
    paragraphs, fence = [], ""
    body = []
    for line in report.splitlines():
        marker = re.match(r"^\s*(\x60{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = ""
            body.append("")
        elif fence or line.lstrip().startswith(">"):
            continue
        elif re.match(r"^##[ \t]+(?:References|Sources)\s*$", line, re.I):
            break
        elif not line.lstrip().startswith("#"):
            body.append(line)
        else:
            body.append("")
    for paragraph in re.split(r"\n\s*\n", "\n".join(body)):
        # Include ordinary hyphenated prose and preserve punctuation used by
        # the narrow implications. Headings, block quotes and code are excluded.
        paragraphs.append(re.sub(r"\*{1,2}|\[\d+\]", "", " ".join(paragraph.split())))
    sentences = [s for p in paragraphs for s in re.split(r"(?<=[.!?])\s+", p) if s]
    full = "\n".join(paragraphs)
    faults = {}
    retrieval = _retrieval_qa(question or full)
    for line in sentences:
        if (re.search(r"\bif\b[^,;.!?]{0,160}" + _NO_SIGNIFICANCE
                      + r"[^,;.!?]{0,120},\s*(?:then\s+)?" + _NO_BENEFIT, line, re.I)
                or re.search(_NO_SIGNIFICANCE + r"(?:\s+(?:result|difference|effect|gain|benefit))?"
                             r"\s*(?:,?\s*(?:therefore|so|thus)|\s+(?:proves?|shows?|means?|"
                             r"establishes?|demonstrates?|implies?))\s+(?:that\s+)?" + _NO_BENEFIT, line, re.I)):
            faults["non_significance_is_not_no_benefit"] = (
                "An inconclusive significance test does not establish no benefit. "
                "Compare the paired effect and its interval to a prespecified practical threshold.")
        if (retrieval and _CONTROL_CHOICE.search(line)
                and re.search(r"\b(?:two (?:conditions|arms)|baseline|condition [ab])\b", line, re.I)
                and not re.search(r"\b(?:not interchangeable|not equivalent|different purposes|separate arms)\b", line, re.I)):
            faults["separate_retrieval_controls"] = (
                "No context and random context are different controls. Test them separately; "
                "match the random-context arm to the retrieved passage count and token budget.")
        if (re.search(r"\bsignificant (?:improvement|gain|benefit)\b[^;.!?]{0,90}"
                      r"\bbefore (?:deploying|keeping|adopting|rolling out)\b", line, re.I)
                and not (_EFFECT_RULE.search(full) and _INTERVAL.search(full))):
            faults["material_effect_and_uncertainty"] = (
                "This deployment rule cites statistical significance without a practical effect threshold "
                "and paired uncertainty interval. Define both before comparing alternatives.")
    if retrieval and not _TIMED_TRUTH.search(full):
        for paragraph in paragraphs:
            if not (_INDEX_AGE.search(paragraph) and _FLIPS.search(paragraph)):
                continue
            inverted = re.search(
                r"\bflip rate\b[^.!?]{0,30}\b(?:shows?|proves?|means?|measures?|confirms?)\b"
                r"[^.!?]{0,70}\b(?:accuracy|correctness|more accurate|correct answer)\b", paragraph, re.I,
            )
            # Merely reporting flips or explicitly using them as a sensitivity
            # diagnostic is valid. The latter needs no accuracy guard on its own.
            quality_goal = re.search(r"\b(?:helping|useful|(?:answer )?quality|(?:answer )?accuracy|correctness)\b",
                                     question or "", re.I)
            offered_check = re.search(r"\b(?:repeat|check whether|test index|evaluate)\b", paragraph, re.I)
            sensitivity_only = re.search(
                r"\b(?:sensitivity (?:only|diagnostic)|only (?:as a |a )?sensitivity|"
                r"only to (?:measure|diagnose) sensitivity|not (?:a measure of )?(?:accuracy|correctness))\b",
                paragraph, re.I,
            )
            if not sensitivity_only and (inverted and not _NEGATION_NOTICE.search(paragraph)
                                         or (quality_goal and offered_check)):
                faults["year_specific_correctness"] = (
                    "An index-age comparison needs correctness against reference answers for the chosen "
                    "as-of date or year, with other settings held fixed. Report flips separately as sensitivity.")
                break
    return [{"code": code, "issue": issue} for code, issue in faults.items()]


# Equal 10-point dimensions match the offline editorial scorecards (100 total).
RUBRIC = {
    "accuracy": "Every central assertion survives a check against original evidence.",
    "traceability": "Citations support the exact statement, figure, unit and context.",
    "rigor": "Methods, comparison controls, uncertainty and replication limits are clear.",
    "insight": "The synthesis adds a defensible interpretation beyond source summaries.",
    "completeness": "Every part of the question, counterevidence and limits are addressed.",
    "audience_value": "A defined reader can make a concrete, justified decision.",
    "structure": "The opening answers the question; each section advances it.",
    "prose": "Precise, readable, economical language without recycled claims.",
    "polish": "Title, formatting, references and figures are ready for an editor.",
    "ethics": "Attribution, permissions, disclosures and author responsibility are clear.",
}
THRESHOLD = 80


def has_text(papers):
    return any(isinstance(p.get(field), str) and p[field].strip()
               for p in papers or [] if isinstance(p, dict)
               for field in ("abstract", "extended"))


def is_gap(crew):
    return (bool(getattr(crew, "article_quality", False))
            and getattr(crew, "task_kind", "") == "survey"
            and not has_text(getattr(crew, "papers", None)))


def gap_rule(crew):
    timing = re.search(r"\b(?:faster|fastest|quicker|quickest|speedups?|latency|throughput|"
                       r"timings?|run[- ]?time|wall[- ]?clock|execution time)\b",
                       getattr(crew, "question", "") or "", re.I)
    return GAP_RULE + (PERFORMANCE_RULE if timing else "")


def abstract_pair(papers):
    return (len(papers or []) == 2
            and all(isinstance(p.get("abstract"), str) and p["abstract"].strip()
                    and not str(p.get("extended") or "").strip() for p in papers))


def survey_rule(crew, section="", part=1):
    """Bound the genre and give each section a single job; never fetch new evidence."""
    if getattr(crew, "task_kind", "") != "survey":
        return ""
    scope = (" Use full-paper numbers only when a supplied, verified passage gives those figures "
             "with their conditions. A title or link does not establish them.")
    papers = getattr(crew, "papers", None) or []
    if any(p.get("snapshot_scope") == "verified_paraphrase" for p in papers):
        scope += (" The additional text consists of source-linked paraphrases, not verbatim "
                  "quotations or full papers. Use only explicit facts and conditions in these "
                  "notes and abstracts. Never imply a full-paper review or quote a paraphrase.")
    paired = abstract_pair(papers)
    compact = getattr(crew, "editorial_profile", "") == "explainer"
    if not paired and not compact:
        return scope
    scope += (" This is a technical explainer, not a systematic survey. Distinguish a "
              "component from a full system: compatibility is a hypothesis unless documented.")
    if paired:
        scope += (" Use only the two abstracts. Write 'the abstract does not report ...', not "
                  "'the paper did not test ...'. Mention missing evidence once, where it matters.")
    if compact:
        scope += (" Answer the practical question before background. Give each finding one home. "
                  "Never pad to meet the target or echo a section's opening as its closing.")
    # The Report renderer and claim extractor support bullets, not pipe tables.
    comparison = "What the evidence supports" if compact else "Analysis and Comparison"
    grid = (f"Present one compact comparison in {comparison} only: parallel "
            "bullet rows separated by a blank line, each with approach, outcome or metric, "
            "baseline, scope and [n]. No pipe table. Omit unknown values. Below the rows "
            "explain the decision consequence instead of repeating their content.")
    if not section:
        return scope + " Start with the practical takeaway. " + grid
    roles = {
        "Abstract": "Lead with the practical takeaway. State the actual evidence scope once.",
        "What the evidence supports": grid,
        "1. Introduction": "Open with the reader's decision. Show why the outcomes might differ.",
        "2. Literature Overview": "Map each mechanism to its role and output. Reserve figures for the comparison rows.",
        "3. Analysis and Comparison": (grid if part == 1 else "Interpret the existing rows; do not reproduce them."),
        "4. Gaps and Future Work": "Design a matched test varying one component while holding the others fixed.",
        "5. Limitations": "Identify the missing control or measurement that changes the inference; avoid blanket negatives.",
        "6. Conclusion": "Give a conditional recommendation and a concrete reason to revisit it. No repeated figures.",
    }
    if re.search(r"\b(?:retriev\w+|RAG)\b", getattr(crew, "question", "") or "", re.I):
        scope += (" Separate passage retrieval from a downstream reader or generator. A retriever "
                  "could be a component in a larger pipeline; do not assert its specific identity "
                  "from a generic description. Dense embeddings describe representations, not denser "
                  "passages. Do not conflate retrieval success, answer accuracy and factuality. "
                  "A system-level difference does not isolate the effect of one component.")
    return scope + " " + roles.get(section, "")


def is_explainer(crew):
    return (getattr(crew, "editorial_profile", "") == "explainer"
            and not is_gap(crew))


def explainer_limit(target):
    return min(EXPLAINER_MAX_WORDS, int(target * 1.20))


def reviewer_rule(crew):
    if is_gap(crew):
        return gap_rule(crew)
    if is_explainer(crew):
        return ("Review a technical explainer, not a systematic survey. No abstract required. "
                "Check that the opening answers the reader's decision, the evidence section "
                "distinguishes metrics and sources, and the proposed test has a criterion. "
                + EVIDENCE_RULE + survey_rule(crew, "What the evidence supports") + method_rule(crew))
    abstract = ("" if getattr(crew, "task_kind", "") == "forecast"
                else "Check the abstract: one prose paragraph of 150-220 words. ")
    return (abstract + EVIDENCE_RULE + survey_rule(crew)
            + " Flag unsupported claims with the specific draft passage "
            "and reason; do not mark a source-reported fact absent without checking the excerpt.")


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _ratings(scores, digest):
    """External, version-bound scorecard; never take totals or verdicts on trust."""
    if not isinstance(scores, dict) or scores.get("report_sha256") != digest:
        return None
    criteria = scores.get("criteria")
    if not isinstance(criteria, dict) or set(criteria) != set(RUBRIC):
        return None
    ratings = {}
    for key, item in criteria.items():
        if not isinstance(item, dict):
            return None
        mark, reason = item.get("score"), item.get("reason")
        if (type(mark) not in (int, float) or not 0 <= mark <= 10
                or not isinstance(reason, str) or not reason.strip()):
            return None
        ratings[key] = mark
    return ratings


def _audit_stops(audit, digest, report):
    if not isinstance(audit, dict) or audit.get("report_sha256") != digest:
        return ["missing_or_stale_claim_audit"]
    rows = audit.get("claims")
    stops = []
    if (audit.get("coverage_complete") is not True or audit.get("unresolved")
            or audit.get("assignment_errors") or not isinstance(rows, list) or not rows
            or any(type(audit.get(key)) is not int or audit[key] != len(rows)
                   for key in ("assigned", "assessed"))):
        stops.append("incomplete_claim_audit")
    if type(audit.get("issues")) is not int or audit["issues"] != 0 or any(
            not isinstance(row, dict) or row.get("verdict") != "supported"
            or row.get("grounded") is not True or row.get("entailment_issue")
            or not isinstance(row.get("claim"), str) or not row["claim"].strip() or row["claim"] not in report
            or not isinstance(row.get("quote"), str) or not row["quote"].strip()
            or any(row.get(key) is not True for key in ("claim_found", "quote_found", "citation_matches"))
            for row in (rows if isinstance(rows, list) else [])):
        stops.append("unresolved_or_unsupported_claims")
    return stops


def assess(report, checks, *, audit=None, question="", gap=False, scores=None):
    """Return JSON-compatible review metadata. Do not change the draft or accept a gate."""
    digest = _hash(report)
    ratings = _ratings(scores, digest)
    total = sum(ratings.values()) if ratings is not None else None
    stops = _audit_stops(audit, digest, report)
    if not report.strip() or not re.search(r"(?m)^#[ \t]+[^#\s].*$", report):
        stops.append("missing_title")
    for key in ("missing_sections", "empty_sections", "duplicate_sections", "duplicate_paragraphs",
                "editorial_issues", "bad_citations", "imported_reference_issues", "claim_issues"):
        if checks.get(key):
            stops.append(key)
    if (checks.get("passed") is not True or checks.get("claim_review_completed") is not True
            or checks.get("reviewer_accepted") is not True or checks.get("english_only") is not True):
        stops.append("draft_checks_incomplete")
    task = checks.get("task_validation") or {}
    if (not isinstance(task, dict) or task.get("passed") is not True or task.get("issues")
            or task.get("report_sha256") != digest):
        stops.append("missing_or_stale_task_validation")
    methods = (method_review_issues(report, question) if checks.get("explainer_length") and not gap else [])
    if methods:
        stops.append("method_review_required")
    if ratings and min(ratings["accuracy"], ratings["traceability"], ratings["ethics"]) < 8:
        stops.append("critical_rubric_below_eight")
    if gap:
        stops.append("evidence_gap_not_a_supported_article")
    status = ("blocked" if stops else "unscored" if total is None else
              "needs_revision" if total < THRESHOLD else "ready_for_editor")
    return {
        "schema": 1, "status": status, "report_sha256": digest, "question_sha256": _hash(question or ""),
        "genre": "evidence_gap" if gap else "article", "hard_stops": stops,
        "rubric": RUBRIC.copy(), "points_per_criterion": 10, "threshold": THRESHOLD,
        "ratings": ratings, "total": total, "ready_for_editor": status == "ready_for_editor",
        **({"method_findings": methods} if methods else {}),
        "publication_ready": False, "human_author_required": True,
        "manual_checks": [
            "Independently verify every central claim and comparison against the original material; "
            "the automated source audit covers selected claims only.",
            "A responsible human author must verify attribution, rights, conflicts, AI disclosure "
            "and venue rules, and approve the final version outside this workflow.",
        ],
    }
