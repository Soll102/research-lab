"""Read citation identities only from explicitly approved reference materials.

Structured records may be JSON, RIS, or BibTeX. Unstructured reference-role
material remains useful context, but it is never assigned an invented ID or
included in the numbered bibliography.
"""
from __future__ import annotations

import json
import re

from . import crew_metadata as META

_FIELDS = {
    "id", "title", "authors", "year", "published", "updated", "venue",
    "url", "pdf_url", "doi", "arxiv_id", "source", "abstract", "extended",
    "full_text", "text", "content",
}


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON property: {key}")
        value[key] = item
    return value


def _json_records(text):
    try:
        value = json.loads(text, object_pairs_hook=_unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(
                               ValueError("nonfinite JSON value")))
    except (json.JSONDecodeError, ValueError):
        return None
    if (isinstance(value, dict) and type(value.get("schema")) is int and value.get("schema") == 1
            and isinstance(value.get("sources"), list)):
        if set(value) - {"schema", "sources"}:
            return []
        return value["sources"]
    if isinstance(value, dict) and set(value) <= _FIELDS and ("id" in value or "title" in value):
        return [value]
    return []


def _ris_records(text):
    records, current = [], {}
    for line in text.splitlines():
        match = re.match(r"^([A-Z0-9]{2})  -\s?(.*)$", line)
        if not match:
            continue
        tag, value = match.groups()
        if tag == "TY" and current:
            records.append(current)
            current = {}
        if tag == "ER":
            if current:
                records.append(current)
            current = {}
            continue
        if tag == "TY":
            current["_type"] = value.strip()
        else:
            current.setdefault(tag, []).append(value.strip())
    if current:
        records.append(current)
    out = []
    for row in records:
        get = lambda *keys: next((row[k][0] for k in keys if row.get(k)), "")
        source_id = get("ID", "DO")
        authors = row.get("AU", row.get("A1", []))
        year = get("PY", "Y1")[:4] or None
        out.append({"id": source_id, "title": get("TI", "T1"), "authors": authors,
                    "year": year, "venue": get("JO", "JF", "T2"), "url": get("UR"),
                    "doi": get("DO"), "abstract": get("AB", "N2")})
    return out


def _bibtex_value(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == "{" and value[-1] == "}":
        return value[1:-1].strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1].strip()
    return value


def _bibtex_records(text):
    records = []
    start_pattern = re.compile(r"@([A-Za-z]+)\s*([{(])")
    cursor = 0
    while match := start_pattern.search(text, cursor):
        entry_type, opening = match.groups()
        close = "}" if opening == "{" else ")"
        depth, quoted, escaped, end = 1, False, False, match.end()
        while end < len(text) and depth:
            char = text[end]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = not quoted
            elif not quoted and char == opening:
                depth += 1
            elif not quoted and char == close:
                depth -= 1
            end += 1
        cursor = end
        if depth or entry_type.casefold() in {"comment", "preamble", "string"}:
            continue
        body = text[match.end():end - 1]
        key, comma, remainder = body.partition(",")
        if not comma:
            continue
        fields, pos = {}, 0
        while pos < len(remainder):
            field = re.match(r"\s*([A-Za-z][A-Za-z0-9_-]*)\s*=\s*", remainder[pos:])
            if not field:
                break
            name = field.group(1).casefold()
            pos += field.end()
            value_start, nested, in_quote, slash = pos, 0, False, False
            while pos < len(remainder):
                char = remainder[pos]
                if slash:
                    slash = False
                elif char == "\\":
                    slash = True
                elif char == '"' and nested == 0:
                    in_quote = not in_quote
                elif not in_quote and char == "{":
                    nested += 1
                elif not in_quote and char == "}" and nested:
                    nested -= 1
                elif not in_quote and nested == 0 and char == ",":
                    break
                pos += 1
            fields[name] = _bibtex_value(remainder[value_start:pos].replace("#", " "))
            pos += 1
        authors = [part.strip() for part in re.split(r"\s+and\s+", fields.get("author", ""), flags=re.I)
                   if part.strip()]
        records.append({"id": key.strip(), "title": fields.get("title", ""),
                        "authors": authors, "year": fields.get("year") or None,
                        "venue": fields.get("journal") or fields.get("booktitle") or "",
                        "url": fields.get("url", ""), "doi": fields.get("doi", ""),
                        "abstract": fields.get("abstract", "")})
    return records


def parse_material(text: str):
    """Return (records, format); None format means context-only input."""
    if not isinstance(text, str) or not text.strip():
        return [], None
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith(("{", "[")):
        rows = _json_records(stripped)
        if rows:
            return rows, "json"
        if rows == []:
            return [], "json"
    if re.search(r"(?m)^TY  -", stripped):
        return _ris_records(stripped), "ris"
    if re.search(r"(?m)^\s*@[A-Za-z]+\s*[{(]", stripped):
        return _bibtex_records(stripped), "bibtex"
    return [], None


def collect(view: dict):
    """Separate approved citation records from approved context-only materials."""
    records, context_only, issues = [], [], []
    for material in view.get("materials", []):
        if material.get("role") != "reference":
            continue
        rows, source_format = parse_material(material.get("content", ""))
        if source_format is None:
            context_only.append({**material, "classification": "context_only"})
            issues.append(f"Approved reference material '{material.get('id', '')}' has no supported bibliographic metadata; it is context-only.")
            continue
        if not rows:
            context_only.append({**material, "classification": "context_only"})
            issues.append(f"Approved reference material '{material.get('id', '')}' contains no usable source records; it is context-only.")
            continue
        needs_context = False
        for row in rows:
            if not isinstance(row, dict):
                issues.append(f"Approved reference material '{material.get('id', '')}' contains a non-object record; it is context-only.")
                needs_context = True
                continue
            try:
                source = META.normalize(row)
            except (TypeError, ValueError) as exc:
                issues.append(f"Invalid bibliographic metadata in '{material.get('id', '')}': {exc}")
                needs_context = True
                continue
            if not source.get("id") or not source.get("title"):
                issues.append(f"Approved reference material '{material.get('id', '')}' has a record without an explicit source ID and title; it is context-only.")
                needs_context = True
                continue
            full_text = next((source.get(key) for key in ("extended", "full_text", "text", "content")
                              if isinstance(source.get(key), str) and source[key].strip()), "")
            if full_text and not source.get("extended"):
                source["extended"] = full_text
            source_text = source.get("abstract") or full_text
            source["source_document_id"] = str(material.get("id") or "")
            source["citation_source_format"] = source_format
            source["citation_status"] = "citable_evidence" if source_text else "bibliography_only"
            records.append(source)
        if needs_context:
            context_only.append({**material, "classification": "context_only_incomplete_metadata"})

    counts = {}
    for source in records:
        key = source["id"].casefold()
        counts[key] = counts.get(key, 0) + 1
    duplicates = {key for key, count in counts.items() if count > 1}
    if duplicates:
        for source in records:
            if source["id"].casefold() in duplicates:
                context_only.append({"id": source["source_document_id"], "role": "reference",
                                     "content": source.get("abstract") or source.get("extended") or "",
                                     "classification": "context_only_duplicate_identity"})
        issues.extend(f"Duplicate approved source ID '{source['id']}' was excluded from the citation registry."
                      for source in records if source["id"].casefold() in duplicates)
        records = [source for source in records if source["id"].casefold() not in duplicates]
    return records, context_only, list(dict.fromkeys(issues))
