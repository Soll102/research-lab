"""Normalize bibliographic data at ingestion and rendering boundaries."""
from __future__ import annotations

from datetime import date, datetime
from urllib.parse import urlsplit
import re


def normalize(paper: dict, *, required: bool = False) -> dict:
    if not isinstance(paper, dict):
        raise ValueError("Paper metadata must be an object")
    out = dict(paper)
    for key in ("id", "title", "url", "pdf_url", "doi", "venue", "source", "abstract", "extended", "full_text"):
        value = out.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"Paper {key} must be a string")
        if isinstance(value, str) and key not in {"abstract", "extended", "full_text"}:
            out[key] = value.strip()
    authors = out.get("authors")
    if isinstance(authors, str):
        authors = [authors] if authors.strip() else []
    elif authors is None:
        authors = []
    elif not isinstance(authors, (list, tuple)):
        raise ValueError("Paper authors must be a string or a list of names")
    if any(not isinstance(name, str) or not name.strip() for name in authors):
        raise ValueError("Each paper author must be a nonempty name")
    out["authors"] = list(dict.fromkeys(name.strip() for name in authors))
    year = out.get("year")
    if year is not None:
        if isinstance(year, bool) or not re.fullmatch(r"[12]\d{3}", str(year)):
            raise ValueError("Paper year must be a four-digit year")
        out["year"] = int(year)
    for key in ("published", "updated"):
        value = out.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"Paper {key} must be a date string")
        if isinstance(value, str) and "T" in value:
            out[key + "_original"] = value
            value = datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
            out[key] = value
        if value:
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}(?:-\d{2}-\d{2})?", value):
                raise ValueError(f"Paper {key} must be YYYY or YYYY-MM-DD")
            if len(value) == 10:
                date.fromisoformat(value)
    if not out.get("published") and year is not None:
        out["published"] = str(out["year"])
    if required:
        for key in ("id", "title", "url"):
            if not out.get(key):
                raise ValueError(f"Paper {key} is required")
        parsed = urlsplit(out["url"])
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Paper URL must be an absolute HTTP(S) URL")
    return out


def reference(paper: dict, index: int) -> str:
    paper = normalize(paper)
    authors = ", ".join(paper["authors"][:3])
    if len(paper["authors"]) > 3:
        authors += ", et al."
    venue = paper.get("venue") or paper.get("source") or ""
    year = str(paper.get("published") or paper.get("year") or "")[:4]
    return (f"[{index}] {paper.get('title', '').strip().rstrip('.')}."
            + (f" {authors.rstrip('.')}." if authors else "")
            + (f" {', '.join(value for value in (venue, year) if value)}." if venue or year else "")
            + (f" {paper['url']}" if paper.get("url") else "")
            + (f" [Frozen artifact]({paper['path']})" if paper.get("kind") and paper.get("path") else ""))
