"""Conservative rejection checks for source support; never infer agreement from word overlap."""
from __future__ import annotations

import json
import re
from decimal import Decimal, DecimalException, ROUND_HALF_UP, localcontext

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


# Necessary value checks, never sufficient evidence of claim entailment. A
# value may still be attributed to the wrong method, metric or population.
_PERCENT = re.compile(
    r"(?<![\w.,/+-])([+-]?\d+(?:\.\d+)?)\s*(?:%|per\s+cent\b|percent\b(?!\s+points))", re.I)
_FRACTION = re.compile(
    r"(?<![\w./])(\d+(?:\.\d+)?)\s*(?:/|out\s+of)\s*(\d+(?:\.\d+)?)(?![\w/]|\.\d)", re.I)
_TEMPORAL_YEAR = re.compile(
    r"\b(?:in|during|since|from|until|through|throughout|year|by)\s+((?:19|20)\d{2})\b"
    r"|\b(?:19|20)\d{2}\s*(?:-|to|through)\s*((?:19|20)\d{2})\b", re.I)


def _numeric_support_issue(claim, quotes):
    """Abstain on missing direct values; do not claim contradiction or proof.

    Explicit ratios may round to a stated percentage. Other derived arithmetic,
    units, negated/hypothetical assertions and same-source attribution remain
    the semantic reviewer's responsibility.
    """
    if _DENIAL.search(claim) or _OPEN.search(claim):
        return ""
    evidence = " ".join(quotes)
    numbers = _PERCENT.findall(claim)
    if numbers:
        available = {Decimal(value) for value in _PERCENT.findall(evidence)}
        ratios = _FRACTION.findall(evidence)
        for value in numbers:
            wanted = Decimal(value)
            if wanted in available:
                continue
            derived = False
            for numerator, denominator in ratios:
                try:
                    with localcontext() as context:
                        context.prec = 50
                        denominator = Decimal(denominator)
                        if not denominator:
                            continue
                        percentage = Decimal(numerator) * 100 / denominator
                        # Rounding only applies to explicit fractions, not to
                        # different directly reported percentages (4 != 4.4%).
                        derived = percentage.quantize(
                            Decimal(1).scaleb(wanted.as_tuple().exponent),
                            rounding=ROUND_HALF_UP) == wanted
                except DecimalException:
                    continue
                if derived:
                    break
            if not derived:
                return (f"Selected excerpts do not directly establish {value}% or an "
                        "explicit ratio that rounds to it. Supply the calculation or "
                        "matching result, or narrow the claim; citation presence alone "
                        "does not establish numerical support.")
    years = {year for pair in _TEMPORAL_YEAR.findall(claim) for year in pair if year}
    for year in sorted(years):
        if not re.search(r"\b" + re.escape(year) + r"\b", evidence):
            return (f"Selected excerpts do not establish the claim's stated year {year}. "
                    "Supply dated evidence or narrow the temporal claim.")
    return ""


def _topics(text):
    return set(re.findall(r"\b[a-z]{5,}\b", text.casefold())) - _GENERIC


def _semantic_support_issue(claim, evidence, paper_ids=()):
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


# Deliberately small English numeric grammar. Unknown entities/metrics are
# exposed as unassessed fields, never filled by an LLM or word-overlap score.
_QUANTITY = re.compile(
    r"(?<![\w.,/+-])(?P<value>[+-]?\d+(?:\.\d+)?)\s*"
    r"(?P<unit>percentage\s+points?\b|percent\s+points?\b|pp\b|%|"
    r"per\s+cent\b|percent\b|milliseconds?\b|microseconds?\b|seconds?\b|"
    r"minutes?\b|ms\b|us\b|s\b)", re.I)
_RANGE = re.compile(
    r"(?<![\w.,/+-])(?P<low>\d+(?:\.\d+)?)\s*(?P<unit1>%|percent|percentage points?|pp)?"
    r"\s*(?:[-\u2013\u2014]|to)\s*(?P<high>\d+(?:\.\d+)?)\s*"
    r"(?P<unit2>percentage\s+points?\b|pp\b|%|percent\b)", re.I)
_CLAUSE_BREAK = re.compile(
    r";\s*|\n+|(?<=[.!?])\s+(?=[A-Z])|,?\s+(?:whereas|while|but|yet|versus|vs\.?|"
    r"compared\s+(?:with|to))\s+|\s+and\s+(?=(?:the\s+)?"
    r"(?:accuracy|latency|precision|recall|failure|error|throughput|memory)\b)", re.I)
_METRICS = (
    ("failure_rate", r"\bfailures?(?:\s+rate)?\b"),
    ("error_rate", r"\berror(?:\s+rate)?\b"),
    ("accuracy", r"\baccuracy\b"), ("precision", r"\bprecision\b"),
    ("recall", r"\brecall\b"), ("f1", r"\bf1(?:[ -]score)?\b"),
    ("latency", r"\b(?:latency|response\s+time)\b"),
    ("duration", r"\b(?:duration|runtime|run\s+time)\b"),
    ("throughput", r"\bthroughput\b"), ("memory", r"\bmemory\b"),
    ("speed", r"\b(?:speed|faster|slower)\b"),
)
_ENTITY = re.compile(
    r"\b(?:new|baseline|control|treatment|proposed|old)\s+"
    r"(?:method|model|system|group|cohort|variant|pipeline)\b|\bbaseline\b|"
    r"\b(?:model|method|system|cohort|group)\s+[a-z]\b|"
    r"\b(?:single|multi)(?:[ -]dataset)?[ -]DPR\b|\bBM25\b|\bDPR\b", re.I)
_DATASET = re.compile(r"\b(?:Natural Questions|NQ|TriviaQA|SQuAD|WebQuestions|CuratedTREC|TREC)\b", re.I)
_YEAR = re.compile(r"(?<![\w])(?:19|20)\d{2}(?![\w])")
_NONASSERTED = re.compile(r"\b(?:if|hypothetical|hypothetically|assum(?:e|ed|ing)|would|might|could)\b", re.I)
_BINDING_FIELDS = ("entity", "metric", "population", "time", "direction")
_INCREASE = r"increas(?:e|ed|es)|ris(?:e|es)|rose|gain(?:ed|s)?"
_DECREASE = r"decreas(?:e|ed|es)|reduc(?:tion|ed)|declin(?:e|ed|es)|drop(?:ped|s)?|fell"
_DIRECTION_AFTER = re.compile(
    rf"\s+(?P<direction>{_INCREASE}|{_DECREASE})\s+in\s+(?:the\s+)?$", re.I)
_DIRECTION_BEFORE = re.compile(
    rf"(?:the\s+)?(?P<direction>{_INCREASE}|{_DECREASE})\s+by\s+$", re.I)



def _clauses(text):
    start = 0
    for match in list(_CLAUSE_BREAK.finditer(text)) + [None]:
        end = match.start() if match else len(text)
        if text[start:end].strip():
            yield start, end, text[start:end]
        start = match.end() if match else end


def _distance(a, b, c, d):
    return max(c - b, a - d, 0)


def _bindings(clause, start, end):
    """Return only locally visible labels with exact offsets into the clause."""
    fields = {name: [] for name in _BINDING_FIELDS}
    anchors = []
    for match in _ENTITY.finditer(clause):
        key = re.sub(r"[ -]+", "_", match[0].casefold())
        key = re.sub(r"^(new|baseline|control|treatment|proposed|old)_(?:method|model|system|group|cohort|variant|pipeline)$", r"\1", key)
        # A named comparator is not necessarily the measured subject (e.g.
        # "our retriever outperforms Lucene-BM25"). Leave subject unresolved
        # rather than falsely binding that result to the baseline itself.
        comparator = re.search(r"\b(?:than|over|outperform\w*)\s+(?:(?:a|an|the|strong|lucene)[ -])*?$",
                               clause[:match.start()], re.I)
        if not comparator:
            fields["entity"].append(key)
        anchors.append({"field": "comparator" if comparator else "entity", "value": key,
                        "start": match.start(), "end": match.end()})
    # Multiple explicitly named entities in one clause need semantic/relation
    # review. Do not choose whichever subject gives a convenient value match.
    metrics = [(key, match) for key, pattern in _METRICS
               for match in re.finditer(pattern, clause, re.I)]
    if metrics:
        nearest = min(_distance(start, end, m.start(), m.end()) for _, m in metrics)
        for key, match in metrics:
            if _distance(start, end, match.start(), match.end()) == nearest:
                fields["metric"].append(key)
                anchors.append({"field": "metric", "value": key, "start": match.start(), "end": match.end()})
    if len(fields["metric"]) == 1 and len(metrics) == 1:
        _, metric_match = metrics[0]
        if metric_match.start() >= end:
            offset = end
            change = _DIRECTION_AFTER.fullmatch(clause[end:metric_match.start()])
        else:
            offset = metric_match.end()
            change = _DIRECTION_BEFORE.fullmatch(clause[offset:start].lstrip())
            offset += len(clause[metric_match.end():start]) - len(clause[metric_match.end():start].lstrip())
        if change:
            name = "increase" if re.fullmatch(_INCREASE, change["direction"], re.I) else "decrease"
            fields["direction"].append(name)
            anchors.append({"field": "direction", "value": name, "start": offset + change.start("direction"),
                            "end": offset + change.end("direction")})
    # Top-k is part of metric scope; 20 is not a measured accuracy value.
    for match in re.finditer(r"\btop[ -](\d+)\b", clause, re.I):
        key = "top_" + match[1]
        fields["metric"].append(key)
        anchors.append({"field": "metric", "value": key, "start": match.start(), "end": match.end()})
    for field, pattern in (("population", _DATASET), ("time", _YEAR)):
        for match in pattern.finditer(clause):
            if field == "time" and not (
                re.search(r"\b(?:in|during|since|from|until|through|throughout|year|by)\s+$", clause[:match.start()], re.I)
                or re.match(r"\s+(?:cohort|dataset|evaluation|trial|measurement|results?)\b", clause[match.end():], re.I)
            ):
                continue  # a publication year is not necessarily a measurement date
            key = match[0].casefold()
            if key == "natural questions":
                key = "nq"
            fields[field].append(key)
            anchors.append({"field": field, "value": key, "start": match.start(), "end": match.end()})
    return {k: sorted(set(v)) for k, v in fields.items()}, anchors


def _unit(value, unit):
    unit = " ".join(unit.casefold().split())
    if unit in {"pp", "percent point", "percent points", "percentage point", "percentage points"}:
        return "percentage_point", value
    if unit in {"%", "percent", "per cent"}:
        return "percent", value
    scales = {"ms": "0.001", "us": "0.000001", "s": "1"}
    scale = scales.get(unit)
    if scale is None:
        scale = "0.001" if unit.startswith("milli") else "0.000001" if unit.startswith("micro") else "60" if unit.startswith("minute") else "1"
    return "second", value * Decimal(scale)


def _quantity_records(text):
    records = []
    for left, right, clause in _clauses(text):
        ranges = [m for m in _RANGE.finditer(clause)
                  if not re.search(r"\bfrom\s*$", clause[:m.start()], re.I)]
        for match in ranges:
            unit, low = _unit(Decimal(match["low"]), match["unit1"] or match["unit2"])
            last_unit, high = _unit(Decimal(match["high"]), match["unit2"])
            if unit != last_unit:
                continue
            # "9%-19% absolute improvement" means percentage points, not a
            # relative percentage. Do not apply this to an absolute error rate.
            absolute = re.match(r"\s+absolute\s+(?:improvement|gain|increase|decrease|reduction|in\s+terms\s+of)\b", clause[match.end():], re.I)
            if unit == "percent" and absolute:
                unit = "percentage_point"
            fields, anchors = _bindings(clause, match.start(), match.end())
            records.append({"text": match[0], "value": match["low"], "unit": match["unit2"],
                            "canonical_unit": unit, "canonical_value": str(low), "canonical_high": str(high),
                            "start": left + match.start(), "end": left + match.end(),
                            "clause": clause, "clause_start": left, "clause_end": right,
                            "fields": fields, "field_spans": [dict(a, start=left+a["start"], end=left+a["end"]) for a in anchors],
                            "assertion": "unassessed" if _DENIAL.search(clause) or _OPEN.search(clause) or _NONASSERTED.search(clause) else "direct"})
        for match in _QUANTITY.finditer(clause):
            if any(match.start() < r.end() and match.end() > r.start() for r in ranges):
                continue
            unit, canonical = _unit(Decimal(match["value"]), match["unit"])
            fields, anchors = _bindings(clause, match.start(), match.end())
            records.append({"text": match[0], "value": match["value"], "unit": match["unit"],
                            "canonical_unit": unit, "canonical_value": str(canonical),
                            "start": left + match.start(), "end": left + match.end(),
                            "clause": clause, "clause_start": left, "clause_end": right,
                            "fields": fields, "field_spans": [dict(a, start=left+a["start"], end=left+a["end"]) for a in anchors],
                            "assertion": "unassessed" if _DENIAL.search(clause) or _OPEN.search(clause) or _NONASSERTED.search(clause) else "direct"})
        for match in _FRACTION.finditer(clause):
            fields, anchors = _bindings(clause, match.start(), match.end())
            records.append({"text": match[0], "value": match[1], "denominator": match[2],
                            "unit": "ratio", "canonical_unit": "percent", "canonical_value": None,
                            "start": left+match.start(), "end": left+match.end(),
                            "clause": clause, "clause_start": left, "clause_end": right,
                            "fields": fields, "field_spans": [dict(a, start=left+a["start"], end=left+a["end"]) for a in anchors],
                            "assertion": "unassessed" if _DENIAL.search(clause) or _OPEN.search(clause) or _NONASSERTED.search(clause) else "direct"})
    return records


def _same_value(wanted, found):
    if wanted["canonical_unit"] != found["canonical_unit"]:
        return False
    if wanted.get("canonical_high") != found.get("canonical_high"):
        return False
    if found["canonical_value"] is not None:
        return Decimal(wanted["canonical_value"]) == Decimal(found["canonical_value"])
    try:
        with localcontext() as context:
            context.prec = 50
            denominator = Decimal(found["denominator"])
            if not denominator:
                return False
            value = Decimal(found["value"]) * 100 / denominator
            return value.quantize(Decimal(1).scaleb(Decimal(wanted["value"]).as_tuple().exponent),
                                  rounding=ROUND_HALF_UP) == Decimal(wanted["value"])
    except DecimalException:
        return False


def _conflicting_fields(wanted, found):
    conflicts = []
    for key in _BINDING_FIELDS:
        a, b = set(wanted["fields"][key]), set(found["fields"][key])
        if a and b and a != b:
            conflicts.append(key)
    return conflicts


def _explicit_calculation(wanted, records):
    """Only arithmetic from explicit from-X%-to-Y% endpoints, not a source proof.

    The endpoints themselves are separately audited. No guessed baseline,
    arbitrary expression evaluation or implicit percentage/point conversion.
    """
    clause = wanted["clause"]
    match = re.search(r"\bfrom\s+([+-]?\d+(?:\.\d+)?)\s*%\s+to\s+([+-]?\d+(?:\.\d+)?)\s*%", clause, re.I)
    if not match:
        return False
    base, new = map(Decimal, match.groups())
    if wanted["canonical_unit"] == "percentage_point":
        result = new - base
    elif wanted["canonical_unit"] == "percent" and re.search(r"\brelative\b", clause, re.I) and base:
        with localcontext() as context:
            context.prec = 50
            result = (new - base) * 100 / base
    else:
        return False
    # Require both operand values in selected source records too. This only
    # validates arithmetic; it cannot settle subject/dataset attribution.
    if not all(any(r["canonical_unit"] == "percent" and r["canonical_value"] is not None
                   and Decimal(r["canonical_value"]) == v and r["assertion"] == "direct"
                   for r in records) for v in (base, new)):
        return False
    try:
        value = Decimal(wanted["value"])
        return result.quantize(Decimal(1).scaleb(value.as_tuple().exponent), rounding=ROUND_HALF_UP) == value
    except DecimalException:
        return False


def _observation_quantities(quote, source_ref):
    """Read the approved value and unit from one complete, addressed JSON row."""
    if not source_ref:
        return []
    try:
        row = json.loads(quote)
    except ValueError:
        return []
    if (not isinstance(row, dict) or json.dumps(row, ensure_ascii=False) != quote
            or row.get("origin") != "user_reported" or row.get("trial_status") != "succeeded"
            or source_ref != f"M:{row.get('id')}"):
        return []
    value, unit = row.get("value"), row.get("unit")
    if not isinstance(value, str) or not isinstance(unit, str) or not _QUANTITY.fullmatch(f"{value} {unit}"):
        return []
    # Bind offsets to the exact selected quote. A value in a note, nested
    # object or another observation must never supply the measurement.
    spans = []
    for key, literal in (("value", value), ("unit", unit)):
        prefix = f'"{key}": "'
        field = prefix + literal + '"'
        if quote.count(field) != 1:
            return []
        start = quote.index(field) + len(prefix)
        spans.append((start, start + len(literal)))
    start, end = min(a for a, _ in spans), max(b for _, b in spans)
    canonical_unit, canonical = _unit(Decimal(value), unit)
    fields, anchors = _bindings(quote, start, end)
    return [{"text": quote[start:end], "value": value, "unit": unit,
             "canonical_unit": canonical_unit, "canonical_value": str(canonical),
             "start": start, "end": end, "clause": quote, "clause_start": 0, "clause_end": len(quote),
             "fields": fields, "field_spans": anchors, "assertion": "direct"}]


def quantity_grounding(claim, evidence, *, observation_refs=None):
    """Explain local quantity bindings without ever proving semantic support.

    Offsets are exact within claim/selected quotation, not guessed source text.
    This limited English grammar abstains on explicit mismatches; unsupported
    constructions remain unassessed and still need the semantic reviewer.
    """
    sources = []
    observations = {}
    for index, (paper_idx, quote) in enumerate(evidence):
        if observation_refs and index in observation_refs:
            records = _observation_quantities(quote, observation_refs[index])
            if records:
                observation = json.loads(quote)
                observations[observation["id"]] = observation
        else:
            records = _quantity_records(quote)
        for record in records:
            sources.append(dict(record, evidence_index=index, paper_idx=paper_idx))
    rows, issues = [], []
    from .research_results import check_difference
    difference = check_difference(claim, observations)
    if difference is False:
        issues.append("The equation does not match the two selected, comparable observation records.")
    for wanted in _quantity_records(claim):
        if wanted["canonical_value"] is None:  # ratio claims need semantic review
            continue
        row = dict(wanted, status="unassessed", evidence=[])
        rows.append(row)
        if difference and wanted["start"] > claim.index("="):
            row.update(status="calculation_only", reason="Exact difference of two quoted observations. "
                       "This value was calculated, not measured.")
            continue
        if wanted["assertion"] != "direct":
            row["reason"] = "Negation, uncertainty or conditional scope requires semantic review."
            continue
        candidates = [s for s in sources if s["assertion"] == "direct" and _same_value(wanted, s)]
        row["evidence"] = [dict(s, conflicting_fields=_conflicting_fields(wanted, s)) for s in candidates]
        compatible = [s for s in candidates if not _conflicting_fields(wanted, s)
                      and (not wanted["fields"]["time"] or s["fields"]["time"])]
        if compatible:
            complete = all(wanted["fields"][key] and all(s["fields"][key] for s in compatible)
                           for key in ("entity", "metric"))
            row["status"] = "no_mismatch_detected" if complete else "partially_bound"
            row["reason"] = "Matching value and visible labels are necessary, not semantic proof."
        elif _explicit_calculation(wanted, sources):
            row["status"] = "calculation_only"
            row["reason"] = "Explicit endpoint arithmetic matches; attribution still requires semantic review."
        else:
            # Don't claim that a compound comparison is false merely because
            # each source sentence names only one of its operands.
            compound = any(len(wanted["fields"][key]) > 1 for key in ("entity", "population", "time"))
            if compound and candidates:
                row["reason"] = "Compound relation needs semantic review; individual operands are not a relation proof."
                continue
            row["status"] = "unresolved"
            labels = sorted({field for s in candidates for field in _conflicting_fields(wanted, s)})
            row["reason"] = ("Selected excerpts do not establish the quantity-to-" + "/".join(labels) + " binding."
                             if labels else "Selected excerpts do not directly establish this value with its stated unit.")
            issues.append(row["text"] + ": " + row["reason"])
    return {"schema": 1, "scope": "local numeric binding checks only; never semantic proof",
            "semantic_support": "not_determined", "quantities": rows, "issues": issues}


def support_assessment(claim, evidence, paper_ids=(), *, observation_refs=None):
    evidence = list(evidence)
    quantities = quantity_grounding(claim, evidence, observation_refs=observation_refs)
    issue = quantities["issues"][0] if quantities["issues"] else ""
    # Preserve the non-numeric explicit-year regression. Numeric dates are
    # checked per local fact above so unrelated years cannot donate support.
    if not issue and not quantities["quantities"]:
        issue = _numeric_support_issue(claim, [quote for _, quote in evidence])
    if not issue:
        issue = _semantic_support_issue(claim, evidence, paper_ids)
    return {"issue": issue, "quantity_grounding": quantities}


def support_issue(claim, evidence, paper_ids=()):
    """Backward-compatible abstention reason; a blank is never a proof."""
    return support_assessment(claim, evidence, paper_ids)["issue"]
