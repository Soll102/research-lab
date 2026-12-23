"""Deterministic checks for explicit user output constraints, separate from article QC.

Passing these checks does not establish factual correctness. Keep failed
requirements visible even when an article's presentation scores well.
"""
from __future__ import annotations

import ast
import csv
import io
import json
import re
import textwrap

REASONING_POLICY = (
    "Answer the actual user question concretely. Deductive reasoning, arithmetic from "
    "the supplied values, and extraction from user-provided text are not empirical "
    "experiments and do not require a retrieved paper. Show the derivation and label "
    "its input as the problem statement; never attribute it to an unread paper or "
    "claim code was executed. Keep deductions distinct from source-reported findings "
    "and new measurements. Fictional passages supplied for extraction or creative "
    "tasks remain task inputs, even when their dates or characters are fictional. "
    "Do not substitute a proposed experiment or a statement about missing literature "
    "for a solvable calculation or text extraction. Preserve the chosen article "
    "structure, while making any conflict with the original requested output explicit. "
    "If the user requests a function or program, include the actual complete implementation "
    "as an explicitly unexecuted code listing. Providing code is distinct from executing "
    "it and is allowed when experiments are disabled. Do not claim an implementation "
    "was provided when the article contains only a conceptual description. "
    "Label deductions with plain prose such as 'from the problem statement'. Do not "
    "attach paper citations to a calculation absent from that paper, and never use "
    "[KNOWLEDGE SYNTHESIS], [SYNTHESIS] or other generated-stage labels as evidence citations. "
    "A limited or empty retrieved corpus does not prove that no published research or "
    "correctness proofs exist. State what this bounded retrieval found; do not turn "
    "missing evidence into a universal novelty or absence claim."
)


def unwrap_markdown(text: str) -> str:
    wrapper = re.fullmatch(r"\s*```(?:markdown|md)\s*\n(.*)\n```\s*", text or "", re.S | re.I)
    return wrapper.group(1) if wrapper else (text or "")


def implementation_blocks(text: str) -> list[tuple[str, str]]:
    excluded = {"markdown", "md", "text", "txt", "plaintext", "json", "yaml", "yml", "csv",
                "pseudocode", "algorithm", "mermaid", "dot", "bibtex", "latex", "tex", "diff"}
    blocks = re.findall(r"(?ms)^[ \t]*```([^\n`]*)\n(.*?)^[ \t]*```[ \t]*(?=\n|$)", unwrap_markdown(text))
    return [(lang, code) for lang, code in blocks if lang.strip().lower() not in excluded and code.strip()]


# Match direct English output requirements, not any range mentioned in the topic.
_COUNT = r"(?:[0-9]{1,3}(?:,[0-9]{3}){1,2}|[0-9]{1,9})"
_BOUNDS = (rf"(?:between[ \t]+)?(?P<lower>{_COUNT})[ \t]*"
           rf"(?:[-\u2010\u2011\u2013\u2014]|to\b|and\b)[ \t]*(?P<upper>{_COUNT})")
_WRITE = r"(?:write|draft|compose|produce|create|generate|prepare|deliver|provide|return)"
_ARTIFACT = (r"(?:(?:technical|research|brief|concise|short|long|blog)\s+){0,3}"
             r"(?:explainer|article|essay|report|summary|answer|response|note|review|overview|analysis|post|paper)")
_WORD_RANGES = (
    re.compile(rf"\b{_WRITE}\s+(?:(?:a|an|the)\s+)?{_BOUNDS}[-\u2010\u2011 \t]+words?\s+(?:English\s+)?{_ARTIFACT}\b", re.I),
    re.compile(
        rf"(?:\b(?:write|answer|respond|reply)\s+in\s+"
        rf"|\b{_WRITE}\s+(?:(?:a|an|the)\s+)?{_ARTIFACT}\s+(?:of|in)\s+"
        rf"|\b(?:keep|limit)\s+(?:it|(?:(?:the|your|this)\s+)?{_ARTIFACT})\s+(?:(?:to|within)\s+)?"
        rf"|(?m:^[ \t]*(?:length|word count)[ \t]*:[ \t]*)){_BOUNDS}[ \t]+words?\b", re.I),
)
_BULLET_REQUEST = re.compile(
    r"\b(?:keep|include|provide|use|write|present|show|put|format|give)\s+"
    r"(?:(?:the\s+)?comparison\s+(?:as|in)\s+)?(?:exactly\s+)?(?:a\s+single|single|one)\s+"
    r"(?:(?:short|concise|compact)\s+)?(?:(?:bulleted\s+)?comparison(?:\s+bullet)?\s+(?:block|list)"
    r"|bullet(?:ed)?\s+(?:block|list))\b[^.!?\n]{0,48}", re.I)
_TABLE = r"(?:markdown\s+|pipe[-\s]+)?tables?\b"
_NO_MARKDOWN_TABLE = re.compile(
    rf"(?:^|[,;/]\s*|[.!?]\s+|\n\s*)(?:no|not\s+a)\s+{_TABLE}"
    rf"|\b(?:do\s+not|don['\u2019]t|never)\s+(?:use|include|output|return|give)\s+(?:(?:a|any)\s+)?{_TABLE}"
    rf"|\b(?:avoid|rather\s+than|instead\s+of)\s+(?:a\s+)?{_TABLE}", re.I)


def _requested_ranges(prompt: str) -> list[tuple[int, int]]:
    return list(dict.fromkeys(
        (int(m["lower"].replace(",", "")), int(m["upper"].replace(",", "")))
        for pattern in _WORD_RANGES for m in pattern.finditer(prompt)
    ))


def _comparison_bullets(blocks) -> list[int]:
    """Count Markdown list groups in comparison/evidence sections or after comparison labels."""
    from .crew_editorial import EXPLAINER_ALIASES, EXPLAINER_HEADINGS

    headings = {EXPLAINER_HEADINGS[1].casefold(), *EXPLAINER_ALIASES[1]}
    groups, comparison_groups, items = [], [], []
    heading_level = None
    comparison_lead = saw_label = False
    for block in [*blocks, None]:
        if block is not None and block.kind == "bullet":
            items.append(block.indent)
            continue
        if items:
            count = items.count(min(items))  # a nested item isn't a separate alternative
            groups.append(count)
            if heading_level is not None or comparison_lead:
                comparison_groups.append(count)
            items.clear()
        if block is None:
            break
        comparison_lead = False
        if block.kind == "head":
            if heading_level is not None and block.level <= heading_level:
                heading_level = None
            title = block.text.casefold().strip(" *_:")
            if title in headings or re.search(r"\bcomparisons?\b", title):
                heading_level, saw_label = block.level, True
        elif block.kind == "para":
            label = block.text.rsplit("\n", 1)[-1].casefold().strip(" *_:")
            if label in headings or re.fullmatch(r"(?:the\s+)?comparison(?:\s+block)?", label):
                comparison_lead = saw_label = True
    # For an unlabelled response, only a unique bullet group is unambiguous.
    return groups if not saw_label and len(groups) == 1 else comparison_groups


def _pipe_cells(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip())
    if len(cells) < 2:
        return []
    if not cells[0]:
        cells = cells[1:]
    if cells and not cells[-1]:
        cells = cells[:-1]
    return [cell.strip() for cell in cells]


def _has_pipe_table(blocks) -> bool:
    """A rendered Markdown table needs an adjacent pipe header and delimiter row."""
    for block in blocks:
        if block.kind != "para":
            continue
        lines = block.text.splitlines()
        for header, line in zip(lines, lines[1:]):
            columns = _pipe_cells(line)
            if (columns and all(re.fullmatch(r":?-+:?", cell) for cell in columns)
                    and len(_pipe_cells(header)) == len(columns)):
                return True
    return False


def _visible_directives(prompt: str) -> str:
    from .chat import blocks_of

    # Don't treat fenced or quoted examples as output directives.
    visible = "\n".join(block.text for block in blocks_of(prompt) if block.kind not in {"code", "quote"})
    return re.sub(r"\x60+[^\x60\n]+\x60+", " ", visible)


def _requested_maximums(visible: str) -> list[int]:
    prefix = (rf"(?:^|[.!?;]\s*|\n\s*|"
              rf"\b(?:keep|limit)\s+(?:it|(?:(?:the|your|this)\s+)?{_ARTIFACT})\s+(?:to\s+)?|"
              rf"\b(?:write|answer|respond|reply)\s+in\s+|"
              rf"\b{_WRITE}\s+(?:(?:a|an|the)\s+)?{_ARTIFACT}\s+(?:of|in)\s+)")
    matches = re.finditer(
        prefix + rf"(fewer\s+than|less\s+than|under|at\s+most|no\s+more\s+than)\s+({_COUNT})\s+words\b",
        visible, re.I)
    return list(dict.fromkeys(
        int(match[2].replace(",", "")) - int(match[1].split()[0].lower() in {"fewer", "less", "under"})
        for match in matches))


def word_limits(question: str) -> list[tuple[int | None, int]]:
    """Exactly the explicit word constraints the final task check recognizes."""
    visible = _visible_directives(question or "")
    return [*_requested_ranges(visible), *((None, n) for n in _requested_maximums(visible))]


def _explicit_format_checks(visible: str, text: str, requirements: list, issues: list) -> None:
    from .chat import blocks_of
    from .crew_article import word_count

    ranges = _requested_ranges(visible)
    for lower, upper in ranges:
        count = word_count(text)
        requirement = {"kind": "word_range", "min_words": lower, "max_words": upper, "observed": count}
        requirements.append(requirement)
        if lower > upper:
            issues.append(f"Requested an invalid word range: minimum {lower} exceeds maximum {upper}.")
        elif not lower <= count <= upper:
            requirement["issue"] = f"Requested {lower}\u2013{upper} words; response contains {count}."
            issues.append(requirement["issue"])
    comparison = any(re.search(r"\b(?:comparison|comparing)\b", m[0], re.I)
                     and re.search(r"\bbullet(?:s|ed)?\b", m[0], re.I)
                     for m in _BULLET_REQUEST.finditer(visible))
    no_tables = bool(_NO_MARKDOWN_TABLE.search(visible))
    if not comparison and not no_tables:
        return
    blocks = blocks_of(unwrap_markdown(text))
    if comparison:
        groups = _comparison_bullets(blocks)
        requirements.append({"kind": "single_comparison_bullet_block",
                             "observed_blocks": len(groups), "observed_items": sum(groups)})
        if len(groups) != 1 or groups[0] < 2:
            issues.append("Requested one comparison block containing at least two separate unordered bullets.")
    if no_tables:
        table_present = _has_pipe_table(blocks)
        requirements.append({"kind": "no_markdown_table", "table_present": table_present})
        if table_present:
            issues.append("Requested no Markdown table; found a pipe table in the response.")


def check(question: str, response: str) -> dict:
    prompt = question or ""
    text = response or ""
    issues = []
    from .crew_claims import generated_citation_issues
    issues.extend(generated_citation_issues(text, "paper"))
    requirements = []
    visible = _visible_directives(prompt)
    _explicit_format_checks(visible, text, requirements, issues)
    maximums = _requested_maximums(visible)
    if maximums:
        from .crew_article import word_count
        words = word_count(text)
        for limit in maximums:
            row = {"kind": "max_words", "limit": limit, "observed": words}
            requirements.append(row)
            if words > limit:
                row["issue"] = f"Requested at most {limit} words; response contains {words}"
                issues.append(row["issue"])
    json_only = bool(re.search(
        r"(?:return|output|answer|respond|generate)[^.\n]{0,130}(?:as\s+(?:a\s+)?JSON|in\s+(?:the\s+)?JSON\s+format|JSON\s+(?:array|object|dictionary|string))",
        prompt, re.I))
    if json_only:
        requirements.append({"kind": "json"})
        try:
            data = json.loads(text)
            if re.search(r"JSON array of integers", prompt, re.I) and not (
                    isinstance(data, list) and all(type(n) is int for n in data)):
                issues.append("Requested a JSON array of integers")
        except (ValueError, TypeError):
            issues.append("Requested JSON output; response contains non-JSON article prose or Markdown")
    if re.search(r"(?:return|output|present)[^.\n]{0,100}(?:CSV string|in CSV format)", prompt, re.I):
        requirements.append({"kind": "csv"})
        try:
            rows = list(csv.reader(io.StringIO(text), strict=True))
            widths = {len(row) for row in rows if row}
            if re.search(r"^\s*(?:#|>|```)", text, re.M) or len(widths) != 1 or not widths or min(widths) < 2:
                issues.append("Requested CSV output; response contains article prose, Markdown or inconsistent columns")
        except csv.Error:
            issues.append("Requested CSV output; response is not valid CSV")
    if re.search(r"(?:list|output)\s+only[^.\n]*line.by.line|refrain from uttering any extraneous words|one\s+book\s+per\s+line|each\s+word\s+on\s+a\s+separate\s+line", prompt, re.I):
        requirements.append({"kind": "lines_only"})
        if re.search(r"^\s*(?:#|>|```)", text, re.M) or "\n\n" in text.strip():
            issues.append("Requested only line-by-line answers; response contains article structure or extra prose")
    if re.search(r"(?:develop|write|implement)[^.\n]*(?:Python program|a function|a program|C\+\+ program|a (?:simple )?website|a (?:simple )?webpage)", prompt, re.I):
        requirements.append({"kind": "code"})
        blocks = implementation_blocks(text)
        if not blocks:
            issues.append("Requested an implementation; response has no code block")
        for lang, code in blocks:
            if lang.strip().lower() in {"python", "python3", "py"}:
                try:
                    ast.parse(textwrap.dedent(code))
                except SyntaxError as exc:
                    issues.append(f"Python implementation has a syntax error on line {exc.lineno}: {exc.msg}")
    # Keep the legacy no-known-violation flag for gates; new renderers should use
    # assessment_status, since having nothing to check is not an affirmative pass.
    passed = bool(text.strip()) and not issues
    status = ("failed" if not passed else "passed" if requirements else "unassessed")
    return {"schema": 1, "requirements": requirements, "issues": issues,
            "assessment_status": status,
            "passed": passed,
            "scope": "Explicit output constraints, Python syntax and generated-source citation labels; semantic correctness needs independent review"}


def validate_implementation(question: str, response: str) -> None:
    """Reject a missing or syntactically broken listing, without executing it."""
    result = check(question, response)
    defects = [s for s in result["issues"] if s.startswith("Requested an implementation") or s.startswith("Python implementation")]
    if defects:
        raise ValueError("Implementation requirement: " + "; ".join(defects)
                         + ". Include the complete unexecuted code listing in the requested article.")



def prepare_goal_contract(question: str, requirements, section_titles) -> dict:
    """Check the experimental routing schema, not whether the goals are correct.

    A human/runner supplies requirements already present in the original task.
    The model is not allowed to generate or silently alter this routing contract.
    """
    import hashlib
    if not isinstance(requirements, list) or not 1 <= len(requirements) <= 8:
        raise ValueError("Goal contract needs 1-8 explicit required questions")
    allowed = set(section_titles) - {"Abstract", "References", "Sources", "5. Results"}
    rows, ids, questions = [], set(), set()
    for item in requirements:
        if not isinstance(item, dict):
            raise ValueError("Each required question must be an object")
        fields = ("id", "question", "owner_section", "deliverable")
        if set(item) != set(fields) or any(not isinstance(item[k], str) or not item[k].strip() for k in fields):
            raise ValueError("Each required question needs only id, question, owner_section and deliverable strings")
        row = {key: item[key].strip() for key in fields}
        if not re.fullmatch(r"Q[1-9][0-9]?", row["id"]):
            raise ValueError("Goal question id must be Q1-Q99")
        normalized_question = " ".join(row["question"].split()).casefold()
        if row["id"] in ids or normalized_question in questions:
            raise ValueError("Each required question must have exactly one owner")
        if row["owner_section"] not in allowed:
            raise ValueError("Goal owner must be an actual prose body section: " + row["owner_section"])
        if max(len(row["question"]), len(row["deliverable"])) > 600:
            raise ValueError("Goal questions and deliverables are limited to 600 characters each")
        ids.add(row["id"])
        questions.add(normalized_question)
        rows.append(row)
    result = {"schema": 1, "mode": "experimental_opt_in", "required_questions": rows,
              "question_sha256": hashlib.sha256(question.encode("utf-8")).hexdigest(),
              "scope": "Explicit routing only; alignment, source support and semantic completion need human review"}
    result["contract_sha256"] = hashlib.sha256(json.dumps(result, sort_keys=True,
                                                          ensure_ascii=False).encode("utf-8")).hexdigest()
    return result


def goal_coverage(report: str, contract: dict) -> dict:
    """A review worksheet, never a lexical proxy for a successful answer.

    Correct headings, echoed questions and valid citation IDs do not establish
    semantic coverage. This receipt never sets task passed or publication ready.
    """
    import hashlib
    # Code examples containing headings are not prose sections.
    visible = re.sub(r"(?ms)^```[^\n]*\n.*?^```[ \t]*$", "", report)
    matches = list(re.finditer(r"(?m)^##[ \t]+([^\n]+)$", visible))
    sections = {}
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(visible)
        sections.setdefault(match[1].strip(), []).append(visible[match.end():end].strip())
    rows = []
    for goal in contract["required_questions"]:
        bodies = sections.get(goal["owner_section"], [])
        row = dict(goal, owner_occurrences=len(bodies), owner_has_prose=bool(len(bodies) == 1 and bodies[0]),
                   answer_status="unassessed", source_support_status="unassessed")
        if len(bodies) == 1:
            row["owner_body_sha256"] = hashlib.sha256(bodies[0].encode("utf-8")).hexdigest()
        rows.append(row)
    return {"schema": 1, "contract_sha256": contract["contract_sha256"],
            "report_sha256": hashlib.sha256(report.encode("utf-8")).hexdigest(),
            "assessment_status": "unassessed", "requires_human_review": True,
            "required_questions": rows,
            "scope": "Section presence only; inspect the assigned answer, evidence and remaining gap before approving"}
