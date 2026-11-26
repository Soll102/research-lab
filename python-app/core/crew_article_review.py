"""Accounted scored-review validation without manufactured approval."""
import re


def draft_structure(report, kind):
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
            row["format_issues"] = ARTICLE.section_issues(section["text"], section["title"], kind)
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


def preserving_validator(require_scores=False):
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
        total = data.get("total")
        if type(total) not in (int, float) or not 0 <= total <= 100:
            raise ValueError("Reviewer score must be a finite number from 0 to 100")
        must = data.get("must_fix")
        if not isinstance(must, list) or any(not isinstance(x, str) or not x.strip() for x in must):
            raise ValueError("Reviewer must_fix must contain nonempty strings")
        scores = data.get("scores")
        if require_scores or scores is not None:
            keys = ("novelty", "method", "clarity", "honesty")
            if not isinstance(scores, dict) or any(type(scores.get(k)) not in (int, float)
                    or not 0 <= scores[k] <= 25 for k in keys):
                raise ValueError("Scored review needs four finite components in 0..25")
            if abs(sum(scores[k] for k in keys) - total) > 1e-8:
                raise ValueError("Reviewer total must equal the four component scores")
        fixes = data.get("section_fixes", [])
        if not isinstance(fixes, list) or any(not isinstance(f, dict) or not isinstance(f.get("section"), str)
                or not f["section"].strip() or not isinstance(f.get("issues"), list)
                or any(not isinstance(x, str) or not x.strip() for x in f["issues"]) for f in fixes):
            raise ValueError("Section fixes require explicit section IDs and issue lists")
        result = dict(data)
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


def grounded_validator(report, kind, measurement_results=None):
    """Require actionable review findings to address actual current article text.

    A valid anchored adverse finding survives score/JSON repair. An unanchored
    allegation cannot become a persistent finding about another draft.
    """
    from . import crew_revision as REVISION
    from .crew import extract_json
    _, sections = REVISION.split_sections(report, kind)
    lookup = {key.casefold(): s for s in sections for key in (s["id"], s["title"])}
    structure = {s["id"]: s for s in draft_structure(report, kind)}
    options = {r["excerpt_ref"]:r for r in draft_excerpt_options(report, kind)}
    preserve = preserving_validator(require_scores=True)
    anchors = {}

    def validate(raw):
        data = extract_json(raw, {}) if isinstance(raw, str) else raw
        if not isinstance(data, dict):
            raise ValueError("Return one complete review JSON")
        fixes = data.get("section_fixes", [])
        must = data.get("must_fix", [])
        if not isinstance(fixes, list) or not isinstance(must, list):
            raise ValueError("Review requires must_fix and section_fixes arrays")
        scoped_issues = set()
        checked_fixes = []
        for fix in fixes:
            if not isinstance(fix, dict) or not isinstance(fix.get("section"), str):
                raise ValueError("Each finding needs an actual section ID and draft excerpt")
            section = lookup.get(fix["section"].casefold())
            excerpt = fix.get("excerpt")
            if "excerpt_ref" in fix:
                option = options.get(fix["excerpt_ref"]) if isinstance(fix["excerpt_ref"], str) else None
                if option is None or section is None or option["section"] != section["id"]:
                    raise ValueError("Choose a supplied D1/D2 excerpt_ref belonging to this exact draft section")
                excerpt = option["excerpt"]
            issues = fix.get("issues")
            if section is None or not isinstance(excerpt, str) or len(excerpt.strip()) < 20 or excerpt not in section["text"]:
                raise ValueError("Finding excerpt must quote at least 20 exact characters from its CURRENT DRAFT section")
            retained = fix.get("retained_excerpts", [])
            if not isinstance(retained, list) or any(not isinstance(x, str) or len(x.strip()) < 20
                    or x not in section["text"] for x in retained):
                raise ValueError("Every retained review excerpt must still match its current section")
            if not isinstance(issues, list) or any(not isinstance(x, str) or not x.strip() for x in issues):
                raise ValueError("Scoped findings require nonempty issue strings")
            for issue in issues:
                if _false_exclusion_conflict(issue,section["text"],measurement_results):
                    raise ValueError("The current run-bound table and the cited subtraction equations confirm these exclusion counts; this arithmetic-conflict allegation is false")
                if re.search(r"Table\s*5\s*/\s*14", issue, re.I) and not re.search(r"Table\s*5\s*/\s*14", report, re.I):
                    raise ValueError("Table 5/14 does not occur in the CURRENT DRAFT; review the article, not the frozen question")
                if section["id"] == "tom_tat" and not structure["tom_tat"]["format_issues"] and re.search(
                        r"(?:exceeds?|above|over|more than)[^.!?\n]{0,45}220|(?:multiple|multi[- ]?)\s*paragraph", issue, re.I):
                    raise ValueError("Measured current abstract satisfies 150–220 words and one paragraph; this format allegation is false")
                scoped_issues.add(issue)
            checked_fixes.append({**fix, "section":section["id"], "excerpt":excerpt,
                                  "retained_excerpts":list(dict.fromkeys([excerpt]+retained))})
        if any(not isinstance(x, str) or x not in scoped_issues for x in must):
            raise ValueError("Every must_fix must be copied from an actionable section issue with an exact draft excerpt")
        for fix in checked_fixes:
            saved = anchors.setdefault(fix["section"], [])
            saved.extend(x for x in fix["retained_excerpts"] if x not in saved)
        derived_must = list(dict.fromkeys(x for f in checked_fixes for x in f["issues"]))
        result = preserve({**data, "must_fix":derived_must, "section_fixes":checked_fixes})
        for fix in result["section_fixes"]:
            fix["excerpt"] = anchors[fix["section"]][0]
            fix["retained_excerpts"] = anchors[fix["section"]]
        return result
    return validate
