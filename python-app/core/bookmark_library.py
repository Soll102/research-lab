"""Small, safe local bookmark snapshots and presentation identity."""
from __future__ import annotations

from .content_safety import web_link

KINDS = {"news": "Story", "paper": "Paper", "repo": "Repository"}
CACHE_PREFIXES = (
    ("news_", "news"), ("papers_", "paper"),
    ("trend_", "repo"), ("reposearch_", "repo"),
)


def bookmark_id(value) -> str:
    if isinstance(value, str) and value.strip() and len(value) <= 1024 and not any(ord(c) < 32 for c in value):
        return value
    return ""


def saved_ids(values) -> list[str]:
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(item for item in values if bookmark_id(item)))


def _text(value, limit) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def snapshot(kind, item) -> dict | None:
    """Keep only identity and the display metadata needed to reopen the item."""
    if not isinstance(item, dict) or kind not in KINDS:
        return None
    bid = bookmark_id(item.get("id"))
    if not bid:
        return None
    title = _text(item.get("title") or item.get("full_name"), 360)
    raw_url = item.get("url")
    url = web_link(raw_url) if isinstance(raw_url, str) and len(raw_url) <= 4096 else ""
    if not title and not url:
        return None
    return {
        "id": bid, "kind": kind, "title": title,
        "source": _text(item.get("source"), 95),
        "url": url, "published": _text(item.get("published"), 40),
    }


def library_key(kind, item) -> tuple:
    link = web_link(item.get("url"))
    # Keep source types separate. Never merge URL paths, query strings or fragments
    # that may identify different versions; only exact matching links are grouped.
    return ("url", kind, link) if link else ("id", item.get("id"))


def library_rows(ids, entries) -> list[dict]:
    rows = {}
    for bid in reversed(ids):
        entry = entries.get(bid)
        if entry:
            key = library_key(entry["kind"], entry)
        else:
            key = ("id", bid)
            entry = {"id": bid, "kind": "past", "title": "Past saved item", "source": "", "url": "", "published": ""}
        if key in rows:
            rows[key]["ids"].append(bid)
        else:
            rows[key] = {**entry, "ids": [bid]}
    return list(rows.values())


def cached_rows(cache, missing):
    """Recover only the requested IDs, ignoring freshness for saved-item metadata."""
    if not isinstance(cache, dict):
        return
    records = []
    for key, entry in cache.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("data"), list):
            continue
        for prefix, kind in CACHE_PREFIXES:
            if key.startswith(prefix):
                timestamp = entry.get("ts")
                records.append((timestamp if type(timestamp) in (int, float) else 0, kind, entry["data"]))
                break
    for _, kind, items in sorted(records, key=lambda value: value[0], reverse=True):
        for item in items:
            if not missing:
                return
            if isinstance(item, dict) and bookmark_id(item.get("id")) in missing:
                yield kind, item
