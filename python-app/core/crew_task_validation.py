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


def check(question: str, response: str) -> dict:
    prompt = question or ""
    text = response or ""
    issues = []
    from .crew_claims import generated_citation_issues
    issues.extend(generated_citation_issues(text, "paper"))
    requirements = []
    maximum = re.search(r"(?:fewer\s+than|less\s+than|under|at\s+most|no\s+more\s+than)\s+(\d+)\s+words", prompt, re.I)
    if maximum:
        value = int(maximum[1])
        exclusive = bool(re.match(r"fewer|less|under", maximum[0], re.I))
        limit = value - int(exclusive)
        requirements.append({"kind": "max_words", "limit": limit})
        words = len(text.split())
        if words > limit:
            issues.append(f"Requested at most {limit} words; response contains {words}")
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
    return {"schema": 1, "requirements": requirements, "issues": issues,
            "passed": bool(text.strip()) and not issues,
            "scope": "Explicit output constraints, Python syntax and generated-source citation labels; semantic correctness needs independent review"}


def validate_implementation(question: str, response: str) -> None:
    """Reject a missing or syntactically broken listing, without executing it."""
    result = check(question, response)
    defects = [s for s in result["issues"] if s.startswith("Requested an implementation") or s.startswith("Python implementation")]
    if defects:
        raise ValueError("Implementation requirement: " + "; ".join(defects)
                         + ". Include the complete unexecuted code listing in the requested article.")
