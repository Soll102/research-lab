"""Validate internal revision findings without assigning manuscript scores."""
import re


def draft_structure(report, kind, *, gap=False):
    """Measure the actual manuscript, independently of quoted plans or model reviews."""
    from . import crew_article as ARTICLE, crew_claims as CLAIMS, crew_revision as REVISION
    _, sections = REVISION.split_sections(report, kind)
    rows = []
    for section in sections:
        body = re.sub(r"^##[^\n]*\n*", "", section["text"]).strip()
        row = {"id":section["id"], "heading":section["title"],
               "body_words":ARTICLE.word_count(body),
               "word_count_policy":"Hyphenated/apostrophe compounds count as one word",
               "citations":sorted(CLAIMS.citation_indices(section["text"]))}
        if section["id"] == "tom_tat":
            row["prose_paragraphs"] = len([p for p in re.split(r"\n\s*\n", body) if p.strip()])
            row["format_issues"] = [] if gap else ARTICLE.section_issues(section["text"], section["title"], kind)
        rows.append(row)
    return rows


def draft_excerpt_options(report, kind):
    from . import crew_revision as REVISION
    _, sections = REVISION.split_sections(report, kind)
    rows = []
    for section in sections:
        for excerpt in re.split(r"\n\s*\n", section["text"]):
            if (len(excerpt.strip()) >= 20 and len(re.findall(r"\w+", excerpt)) >= 4
                    and not (excerpt.lstrip().startswith("##") and "\n" not in excerpt.strip())):
                rows.append({"excerpt_ref":f"D{len(rows)+1}", "section":section["id"], "excerpt":excerpt})
    return rows


def preserving_validator():
    adverse = False
    findings = []
    scoped_findings = {}

    def validate(raw):
        nonlocal adverse
        from .crew import extract_json
        data = extract_json(raw, {}) if isinstance(raw, str) else raw
        if isinstance(raw, str) and re.search(r'"verdict"\s*:\s*"(?:Revise|Reject)"', raw, re.I):
            adverse = True
        if isinstance(data, dict):
            verdict = str(data.get("verdict") or "").strip().casefold()
            adverse = adverse or verdict in {"revise", "reject"}
            if isinstance(data.get("must_fix"), list):
                findings.extend(x for x in data["must_fix"] if isinstance(x, str) and x.strip())
            if isinstance(data.get("section_fixes"), list):
                for fix in data["section_fixes"]:
                    if not isinstance(fix, dict) or not isinstance(fix.get("section"), str) or not fix["section"].strip():
                        continue
                    if isinstance(fix.get("issues"), list):
                        issues = [x for x in fix["issues"] if isinstance(x, str) and x.strip()]
                        if issues:
                            adverse = True
                            scoped_findings.setdefault(fix["section"], []).extend(issues)
        if not isinstance(data, dict) or str(data.get("verdict") or "").strip().casefold() not in {"accept", "revise", "reject"}:
            raise ValueError("Review needs a complete JSON object with Accept or Revise verdict")
        must = data.get("must_fix")
        if not isinstance(must, list) or any(not isinstance(x, str) or not x.strip() for x in must):
            raise ValueError("Reviewer must_fix must contain nonempty strings")
        fixes = data.get("section_fixes", [])
        if not isinstance(fixes, list) or any(not isinstance(f, dict) or not isinstance(f.get("section"), str)
                or not f["section"].strip() or not isinstance(f.get("issues"), list)
                or any(not isinstance(x, str) or not x.strip() for x in f["issues"]) for f in fixes):
            raise ValueError("Section fixes require explicit section IDs and issue lists")
        result = {k: v for k, v in data.items() if k not in
                  {"scores", "total", "review_score", "reported_total", "total_normalized", "prior_score"}}
        result.update(scored=False, assessment_kind="internal_revision_findings")
        result["must_fix"] = list(dict.fromkeys(must + findings))
        merged_fixes = {f["section"]: dict(f) for f in fixes}
        for section, issues in scoped_findings.items():
            fix = merged_fixes.setdefault(section, {"section": section, "issues": []})
            fix["issues"] = list(dict.fromkeys(fix["issues"] + issues))
        result["section_fixes"] = list(merged_fixes.values())
        result["verdict"] = "Revise" if adverse or result["must_fix"] else "Accept"
        return result
    return validate


def _false_exclusion_conflict(issue, section_text, results):
    """Reject only an exclusion-conflict allegation disproved by the exact run table."""
    if not isinstance(results, dict):
        return False
    claimed = re.search(r"exclusion counts\s*\(([^)]+)\)\s+conflict with arithmetic",issue,re.I)
    equations = [tuple(map(int,m)) for m in re.findall(r"\b(\d+)\s*[-−]\s*(\d+)\s*=\s*(\d+)\b",issue)]
    if not claimed or not equations:
        return False
    from . import crew_results as RESULTS
    expected_lines = [line for line in RESULTS.render(results).splitlines() if line.startswith("|")]
    actual_lines = [line for line in section_text.splitlines() if line.startswith("|")]
    if not expected_lines or actual_lines != expected_lines:
        return False
    triples = set()
    for _,rows in RESULTS.tables(results.get("metrics") or {}):
        keyed = {(r.get("group"),r.get("turn"),r.get("setup")):r for r in rows}
        for (group,turn,setup),row in keyed.items():
            s1 = keyed.get((group,turn,"S1"))
            if setup=="S2" and s1 and all(RESULTS.number(v) for v in
                    (s1.get("eligible"),row.get("eligible"),row.get("excluded_from_S1"))):
                triple = s1["eligible"],row["eligible"],row["excluded_from_S1"]
                if triple[0]-triple[1]==triple[2]:
                    triples.add(triple)
    counts = set(map(int,re.findall(r"\d+",claimed[1])))
    return bool(counts) and counts == {e[2] for e in equations} and all(e in triples for e in equations)


_PASSAGE = re.compile(r"\n?\[([^\n]*) chars (\d+):(\d+)\]\n")
_COUNT = re.compile(
    r"\b(?:count|number|figure|total)\s+(?:of\s+)?['\"‘’“”]?"
    r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
    r"[^.!?\n]{0,25}\b(?:not (?:verifiable|verified|stated|reported|supported)|"
    r"cannot be verified|unverifiable)\b", re.I)


def _paper_excerpts(passages):
    """Read only the exact chunks sent to this reviewer, not unseen source text."""
    pos = 0
    while match := _PASSAGE.match(passages, pos):
        size = int(match[3]) - int(match[2])
        pos = match.end() + size
        if size < 1 or pos > len(passages):
            return
        key = re.search(r" \| (paper_abstract|paper_fulltext) \| paper \[(\d+)\] \| ", match[1])
        if key:
            yield int(key[2]), key[1], passages[match.end():pos]


def _false_count_omission(issue, excerpts, passages):
    """Dispute a missing count only when the same cited text contains its exact object."""
    match = _COUNT.search(issue)
    if not match or not passages:
        return False
    from .crew_claims import citation_indices
    cited = citation_indices(issue)
    if len(cited) != 1:
        return False

    def words(text):
        return re.findall(r"\w+", text.casefold())

    def contains(phrase, text):
        return " " + phrase + " " in " " + " ".join(words(text)) + " "

    count = match[1].casefold()
    # Require the count and at least two object words in both issue and
    # manuscript. "Three" elsewhere (another metric or paper) is not enough.
    issue_words = words(issue[:match.start()])
    for excerpt in excerpts:
        for sentence in re.split(r"(?<=[.!?])\s+", excerpt):
            if citation_indices(sentence) != cited:
                continue
            for i, word in enumerate(issue_words):
                if word != count:
                    continue
                phrase = next((" ".join(issue_words[i:i+n])
                               for n in range(min(8, len(issue_words)-i), 2, -1)
                               if contains(" ".join(issue_words[i:i+n]), sentence)), "")
                if not phrase:
                    continue
                for ref, kind, text in passages:
                    if ref not in cited or ("abstract" in issue.casefold() and kind != "paper_abstract"):
                        continue
                    for line in re.split(r"(?<=[.!?])\s+", text):
                        if contains(phrase, line) and not re.search(
                                r"\b(?:no|not|never|plan|planned|aim|would|could|hypothes\w+)\b", line, re.I):
                            return True
    return False


_UNEXPANDED = re.compile(
    r"\b(?:(?i:never|does not|fails? to) (?:explicitly )?"
    r"(?:expands?|spells? out|defines? what) (?P<abbr>[A-Z][A-Z0-9]{1,7})"
    r"(?: stands for(?: or its full expansion)?)?|"
    r"(?P<subject>[A-Z][A-Z0-9]{1,7}) (?:is|was) (?:never|not) (?:explicitly )?"
    r"(?:expanded|spelled out))\b")
_UNNAMED = re.compile(
    r"\b(?:citing|reporting|giving) (?P<value>\d+(?:\.\d+)?%?) (?:alone )?"
    r"without naming (?P<label>[A-Z]\w+(?:-\w+)+)\b", re.I)
_MISSING_NAME = re.compile(
    r"\b(?P<label>[A-Z][A-Za-z0-9]+(?:-[A-Za-z0-9]+)+) (?:is|was) never (?:named|mentioned)\b")
_PAGES = r"pp?\.\s*(\d+)\s*[-\u2010-\u2014]\s*(\d+)"
_PAGE_DOUBT = re.compile(
    r"\b(?:The )?([\w-]+(?: [\w-]+){0,2}) (?:paragraph|row|claim|passage) cites (" + _PAGES + r")"
    r"(?: (?:while|but) the supplied (?:passage|notes?|excerpt) (?:locates|places) "
    r"[^;\n]{1,110}; (?:exact )?page attribution|; (?:exact )?page attribution)"
    r" (?:cannot be verified|is (?:unverified|unsupported)) (?:from|by) the supplied "
    r"(?:excerpts?|passages?|notes?)(?: alone)?", re.I)


def _expansion(body, acronym):
    for hit in re.finditer(r"\(" + re.escape(acronym) + r"\)", body):
        words = list(re.finditer(r"[A-Za-z0-9]+", body[:hit.start()].rstrip()))[-len(acronym):]
        if "".join(w[0][0].upper() for w in words) != acronym:
            continue
        title = body[words[0].start():hit.start()].strip()
        if re.fullmatch(r"[A-Za-z0-9 \t\u2010-\u2014-]+", title):
            return title
    return ""


def _verified_page(match, body, passages):
    """Require the exact span, cited paper, topic and nearby facts, not just a page number."""
    from .crew_claims import citation_indices
    topic = set(re.findall(r"[a-z]{4,}", match[1].casefold()))
    pages = match[3], match[4]
    def terms(text):
        return set(re.findall(r"[a-z]{4,}|\d{2,}", text.casefold()))

    for line in body.splitlines():
        if pages not in re.findall(_PAGES, line, re.I):
            continue
        refs = citation_indices(line)
        if len(refs) != 1:
            continue
        for ref, _, text in passages:
            if ref not in refs:
                continue
            for loc in re.finditer(_PAGES, text, re.I):
                if loc.groups() != pages:
                    continue
                item = re.split(r"(?<=[.!?])\s+", text[:loc.start()])[-1]
                facts = re.split(r"(?<=[.!?])\s+", text[loc.end():])[0]
                overlap = (terms(facts) & terms(line)) - topic - {"with", "model", "using", "from", "were"}
                if (topic & terms(item) & terms(line) and any(x.isdigit() for x in overlap)
                        and any(x.isalpha() for x in overlap)):
                    return ref
    return None


def _reconcile_objections(result, report, passages):
    """Narrow demonstrably false objections only. Never upgrade a reviewer verdict."""
    body = re.split(r"(?im)^#{1,6}\s+(?:\d+\.?\s*)?(?:references|bibliography|sources)\b", report)[0]
    body = re.sub(r"(?ms)^ *(```|~~~).*?^ *\1[^\n]*", "", body)
    body = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(("#", ">")))
    evidence = []

    def reconcile(text, excerpt=None):
        if not isinstance(text, str):
            return text
        before = text

        def correct(match):
            # A definition elsewhere does not rebut a finding scoped to a
            # particular paragraph, section, or first use.
            if re.match(r" (?:in|at|on|before|after|until|when)\b", text[match.end():], re.I):
                return match[0]
            if (excerpt is None and match.re is not _PAGE_DOUBT
                    and re.search(r"\b(?:title|abstract|paragraph|introduction|section(?: [\w-]+)?|summary) $",
                                  text[:match.start()], re.I)):
                return match[0]
            disproved = True
            scope = body if excerpt is None or re.search(
                r"\b(?:draft|article|manuscript) (?:never|does not|fails to)\b", text, re.I) else excerpt
            if match.re is _UNEXPANDED:
                abbr = match["abbr"] or match["subject"]
                title = _expansion(scope, abbr)
                if not title:
                    return match[0]
                finding = f"{abbr} is expanded as {title}" if match["subject"] else f"expands {abbr} as {title}"
            elif match.re is _MISSING_NAME:
                if not re.search(r"(?<![\w-])" + re.escape(match["label"]) + r"(?![\w-])", scope):
                    return match[0]
                finding = f"{match['label']} is named in the draft"
            elif match.re is _UNNAMED:
                value, label = match["value"], match["label"]
                occurrences = list(re.finditer(r"(?<![\w.])" + re.escape(value) + r"(?!\w|\.\d)", scope))
                named = [bool(re.search(r"\b" + re.escape(label) + r"\b[^\d.!?\n]{0,100}$",
                                        scope[:m.start()])) for m in occurrences]
                if not any(named) or (named[0] and not all(named)):
                    return match[0]
                disproved = all(named)
                finding = (f"reporting {value} as {label}" if disproved else
                           f"citing {value} without the {label} label at first use (it is named later)")
            else:
                ref = _verified_page(match, scope, passages)
                if ref is None:
                    return match[0]
                finding = (f"The supplied passage [{ref}] places {match[1]} at {match[2]} "
                           "(not independently checked against the original pages)")
            evidence.append({"objection": match[0], "correction": finding})
            # Only remove a whole actionable issue if the entire issue is
            # disproved. Other clauses, including ordering and citations, stay.
            if excerpt is not None and disproved and re.fullmatch(
                    r"(?i)(?:the (?:draft|article|manuscript) )?" + re.escape(match[0]) + r"[.!]?", text):
                return ""
            return finding

        for pattern in (_UNEXPANDED, _MISSING_NAME, _UNNAMED, _PAGE_DOUBT):
            text = pattern.sub(correct, text)
        if text != before and re.fullmatch(r"(?i)(?:the (?:draft|article|manuscript) )?[.!]?", text):
            return ""
        return text

    if "note" in result:
        result["note"] = reconcile(result["note"])
    for fix in result["section_fixes"]:
        # Merged section findings no longer have a unique per-issue excerpt.
        local = fix["excerpt"] if len(fix["retained_excerpts"]) == 1 else ""
        fix["issues"] = [v for issue in fix["issues"] if (v := reconcile(issue, local))]
    if evidence:
        result["review_evidence_checks"] = evidence
        result["section_fixes"] = [f for f in result["section_fixes"] if f["issues"]]
        result["must_fix"] = list(dict.fromkeys(i for f in result["section_fixes"] for i in f["issues"]))
    return result


_QUOTED_RESULT = re.compile(
    r"\b(?:lists?|states?|reports?|quotes?|claims?|gives?|presents?|cites?)\s+"
    r"(?P<context>[^.!?;\n]{0,96}?\bas\s+)?"
    r"""['"‘“](?P<value>\d+(?:\.\d+)?\s*(?:%|×|x))['"’”]""", re.I)


def _unanchored_result(issue, excerpts):
    """Check literal numerical attributions, not requests to add a missing value."""
    if re.search(r"\b(?:omit\w*|should|missing|instead|fails?|must|add|rather|not|never|doesn't|without reporting)\b",
                 issue, re.I):
        return False
    for match in _QUOTED_RESULT.finditer(issue):
        value = re.sub(r"\s+", "", match["value"].lower()).replace("×", "x")
        pattern = r"(?<![\d.])" + re.escape(value[:-1]) + r"\s*" + (r"[×x]" if value[-1] == "x" else "%")
        if not any(re.search(pattern, text, re.I) for text in excerpts):
            return True
    return False


_ABSTRACT_FORMAT_OBJECTION = re.compile(
    r"(?:exceeds?|above|over|more than)[^.!?\n]{0,45}220|(?:multiple|multi[- ]?)\s*paragraph"
    r"|(?:below|under|fewer than|less than)\s+150\s+words"
    r"|(?:below|under)\s+(?:the\s+)?required\s+150\s*(?:-|to)\s*220\b"
    r"|outside\b[^.!?\n]{0,50}\b150\s*(?:[-–—]|to)\s*220\b", re.I)


def _retained_format_clauses(issue):
    """Do not erase a goal/evidence critique bundled with a false format finding."""
    parts = re.split(r";\s*|(?<=[.!?])\s+", issue)
    retained = []
    for part in parts:
        # If two concerns cannot be separated safely, leave the issue for review.
        semantic = re.search(r"\b(?:evidence|comparison|analysis|claims?|sources?|"
                             r"original question|requested|objective|limitations?)\b", part, re.I)
        format_only = _ABSTRACT_FORMAT_OBJECTION.search(part) and not semantic
        repair_only = re.fullmatch(
            r"expand to at least 150 words(?: while remaining one paragraph)?[.!]?",
            part.strip(), re.I)
        if not format_only and not repair_only:
            retained.append(part.strip())
    return [part for part in retained if part]


def grounded_validator(report, kind, measurement_results=None, *, source_passages="", gap=False):
    """Require actionable review findings to address actual current article text.

    A valid anchored adverse finding survives JSON repair. An unanchored
    allegation cannot become a persistent finding about another draft.
    """
    from . import crew_revision as REVISION
    from .crew import extract_json
    _, sections = REVISION.split_sections(report, kind)
    lookup = {key.casefold(): s for s in sections for key in (s["id"], s["title"])}
    structure = {s["id"]: s for s in draft_structure(report, kind, gap=gap)}
    options = {r["excerpt_ref"]:r for r in draft_excerpt_options(report, kind)}
    preserve = preserving_validator()
    anchors = {}
    passages = list(_paper_excerpts(source_passages))
    binding_repair_requested = False
    unresolved_bindings = []

    def binding(fix):
        if not isinstance(fix, dict) or not isinstance(fix.get("section"), str):
            raise ValueError("Each finding needs an actual section ID and draft excerpt")
        section = lookup.get(fix["section"].casefold())
        excerpt = fix.get("excerpt")
        if "excerpt_ref" in fix:
            option = options.get(fix["excerpt_ref"]) if isinstance(fix["excerpt_ref"], str) else None
            if option is None or section is None or option["section"] != section["id"]:
                raise ValueError("Choose a supplied D1/D2 excerpt_ref belonging to this exact draft section")
            excerpt = option["excerpt"]
        if section is None or not isinstance(excerpt, str) or len(excerpt.strip()) < 20 or excerpt not in section["text"]:
            raise ValueError("Finding excerpt must quote at least 20 exact characters from its CURRENT DRAFT section")
        retained = fix.get("retained_excerpts", [])
        if not isinstance(retained, list) or any(not isinstance(x, str) or len(x.strip()) < 20
                or x not in section["text"] for x in retained):
            raise ValueError("Every retained review excerpt must still match its current section")
        issues = fix.get("issues")
        if not isinstance(issues, list) or any(not isinstance(x, str) or not x.strip() for x in issues):
            raise ValueError("Scoped findings require nonempty issue strings")
        return section, excerpt, retained, issues

    def validate(raw):
        nonlocal binding_repair_requested
        data = extract_json(raw, {}) if isinstance(raw, str) else raw
        if not isinstance(data, dict):
            raise ValueError("Return one complete review JSON")
        fixes = data.get("section_fixes", [])
        must = data.get("must_fix", [])
        if not isinstance(fixes, list) or not isinstance(must, list):
            raise ValueError("Review requires must_fix and section_fixes arrays")
        scoped_issues = set()
        checked_fixes = []
        false_counts = set()
        unanchored = set()
        false_format = set()
        binding_errors = []
        for index, fix in enumerate(fixes):
            try:
                section, excerpt, retained, issues = binding(fix)
            except ValueError as exc:
                # Keep malformed findings as diagnostics, never as evidence or
                # revision instructions guessed into a different section.
                item = fix if isinstance(fix, dict) else {}
                issues = item.get("issues", [])
                issues = [issues] if isinstance(issues, str) else issues
                binding_errors.append({"finding_index": index,
                    "section": item.get("section"), "excerpt_ref": item.get("excerpt_ref"),
                    "issues": [i for i in issues if isinstance(i, str) and i.strip()]
                              if isinstance(issues, list) else [], "reason": str(exc)})
                continue
            for issue in issues:
                if _false_exclusion_conflict(issue,section["text"],measurement_results):
                    raise ValueError("The current run-bound table and the cited subtraction equations confirm these exclusion counts; this arithmetic-conflict allegation is false")
                if re.search(r"Table\s*5\s*/\s*14", issue, re.I) and not re.search(r"Table\s*5\s*/\s*14", report, re.I):
                    raise ValueError("Table 5/14 does not occur in the CURRENT DRAFT; review the article, not the frozen question")
                if not gap and section["id"] == "tom_tat" and not structure["tom_tat"]["format_issues"] and _ABSTRACT_FORMAT_OBJECTION.search(issue):
                    false_format.add((section["id"], issue))
                if _false_count_omission(issue, [excerpt] + retained, passages):
                    false_counts.add((section["id"], issue))
                if _unanchored_result(issue, [excerpt] + retained):
                    unanchored.add((section["id"], issue))
                scoped_issues.add(issue)
            checked_fixes.append({**fix, "section":section["id"], "excerpt":excerpt,
                                  "retained_excerpts":list(dict.fromkeys([excerpt]+retained))})
        invalid_issues = {i for error in binding_errors for i in error["issues"]}
        if any(not isinstance(x, str) or x not in scoped_issues | invalid_issues for x in must):
            raise ValueError("Every must_fix must be copied from an actionable section issue with an exact draft excerpt")
        rejected = false_counts | unanchored | false_format
        reason = ("The reported value you attribute to the draft is absent from the selected excerpt. "
                  "Select the actual paragraph or withdraw the unsupported attribution."
                  if unanchored else
                  "The cited source passage explicitly includes the disputed count and object; recheck the omission allegation")
        if false_format:
            measured = structure["tom_tat"]["body_words"]
            reason = (f"Measured current abstract has {measured} words in one paragraph and satisfies "
                      "150–220 words. Withdraw the false format allegation.")
        if rejected:
            # A provider retry must not erase unrelated adverse findings.
            for fix in checked_fixes:
                fix["issues"] = [
                    clause for i in fix["issues"]
                    for clause in (_retained_format_clauses(i)
                                   if (fix["section"], i) in false_format else
                                   [] if (fix["section"], i) in rejected else [i])]
            checked_fixes = [f for f in checked_fixes if f["issues"]]
            if not checked_fixes:
                raise ValueError(reason)
        for fix in checked_fixes:
            saved = anchors.setdefault(fix["section"], [])
            saved.extend(x for x in fix["retained_excerpts"] if x not in saved)
        derived_must = list(dict.fromkeys(x for f in checked_fixes for x in f["issues"]))
        result = preserve({**data, "must_fix":derived_must, "section_fixes":checked_fixes})
        # Preserve unresolved state when validating the normalized result again
        # (crew.ask and node_reviewer both validate), including a cached review.
        previous = data.get("review_binding")
        archived = previous.get("unresolved_findings", []) if isinstance(previous, dict) else []
        for error in binding_errors + (archived if isinstance(archived, list) else []):
            if isinstance(error, dict) and error not in unresolved_bindings:
                unresolved_bindings.append(dict(error))
        valid_issues = set(derived_must)
        unresolved_bindings[:] = [e for e in unresolved_bindings
            if not (isinstance(e.get("issues"), list) and e["issues"]
                    and all(isinstance(i, str) and i in valid_issues for i in e["issues"]))]
        if binding_errors and not binding_repair_requested:
            binding_repair_requested = True
            addresses = "; ".join(f"{ref}={row['section']}" for ref, row in options.items())
            raise ValueError(binding_errors[0]["reason"] + ". One binding repair is allowed. "
                "Copy section and excerpt_ref from the same supplied row; issues must be an array. "
                "Keep every valid finding. Allowed excerpt_ref=section: " + addresses)
        if rejected:
            raise ValueError(reason + " Please retain the other findings.")
        for fix in result["section_fixes"]:
            fix["excerpt"] = anchors[fix["section"]][0]
            fix["retained_excerpts"] = anchors[fix["section"]]
        result = _reconcile_objections(result, report, passages)
        incomplete = bool(unresolved_bindings) or data.get("review_complete") is False
        result["review_complete"] = not incomplete
        result["review_status"] = "incomplete" if incomplete else "complete"
        result["review_binding"] = {"repair_requested": binding_repair_requested,
            "unresolved_findings": list(unresolved_bindings),
            "scope": "Invalid findings are quarantined, not verified or silently corrected."}
        if incomplete:
            # Revise drives the existing readiness/human gate even if no valid
            # issue survives. An invalid finding never becomes an acceptance.
            result["verdict"] = "Revise"
            result["revision_scope_unresolved"] = True
        return result
    return validate
