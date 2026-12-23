"""Small, extractive tool views for agents; complete sources stay in run storage.

No model is called to compress results. Character offsets address the exact
stored text, including passages in the middle of a source. These helpers have
no network or filesystem side effects; the discovery controller owns those.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from .content_safety import SensitiveContentError, check_content

from .crew_tools import PAPER_PROVIDERS

TOOLS = {"search_web", "search_papers", "search_sources", "read_url", "find_in_page", "follow_links", "collect_data"}
READ_CHARS = 1200
MAX_READ_CHARS = 3000
MAX_RESULT_BYTES = 6000
MAX_OBSERVATION_BYTES = 18000
GUIDE = """Tools (read-only research; retrieval saves local snapshots):
search_web(query REQUIRED, offset=0, limit=8): links/snippets/refs, NOT evidence.
  Use precise keywords, quoted titles, site:domain or filetype:pdf in query.
search_papers(query REQUIRED, sources, year_from, year_to, offset=0, limit=8):
  academic source cards with titles, refs, dates and exact abstract excerpts.
  sources optionally selects arxiv, semantic, openalex, hf, crossref, pubmed,
  europepmc, doaj; default all. Year bounds are inclusive; unknown dates are
  excluded only when a year filter is requested. Metadata-only cards are not evidence.
search_sources(query="", offset=0, limit=8): LOCAL lexical search across ALL saved
  sources, including older sources omitted from context. Empty query lists them.
  Returns refs, titles, text scope and relevant excerpts; uses no HTTP/query quota.
read_url(ref OR url, focus, offset, max_chars): fetch once, then read cached text.
  focus selects relevant passages; offset reads sequentially; max_chars defaults
  to 1200, capped at 3000. Follow next_offset to continue. Offsets address stored
  extracted text, not the original HTML or PDF. Prefer short observed refs to URLs.
find_in_page(ref OR url, query, offset, limit): literal case-insensitive search in
  an already retrieved source, with exact offsets and short matching passages.
follow_links(ref OR url, query, offset, limit): filter/page an already-read page's
  links, without fetching targets. query filters by words in the label or URL.
collect_data(ref OR url): freeze a complete bounded CSV/JSON/TSV/TXT file; return
  collected=true and data_snapshot only on success. HTML/PDF is not a dataset.
Search and link results have total/next_offset. Repeat the SAME query/filters with
offset=next_offset to page cached results without another network search.
Examples: {"tool":"search_papers","query":"retrieval evaluation","sources":["arxiv","openalex"],"year_from":2023}
{"tool":"search_sources","query":"counterevidence limitations"}
{"tool":"find_in_page","ref":"u1","query":"95% confidence"}
Use 1-3 actions per turn. Reuse refs, focus and local find before another search.
Cache hits spend no HTTP requests. Failed fetches are cached for this run too.
Only retrieved source excerpts support claims; snippets are navigation hints.
Context is bounded; omitted sources and links remain available through tools.
"""


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _size(value) -> int:
    return len(dumps(value).encode("utf8"))


def _integer(value, default, low, high):
    return max(low, min(value, high)) if type(value) is int else default


def tool_catalog() -> list[dict]:
    """JSON function schemas for adapters; the prompt guide uses the same tools."""
    string = {"type": "string", "maxLength": 500}
    page = {"offset": {"type": "integer", "minimum": 0, "maximum": 2_000_000, "default": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 8, "default": 8}}
    target = {"ref": {"type": "string", "pattern": r"^[\w.-]{1,100}$"},
              "url": {"type": "string", "description": "Absolute public HTTP(S) URL; prefer an observed ref."}}
    definitions = [
        ("search_web", "Find public links and snippets; navigation only. Page the same query from cache.",
         {"query": {**string, "minLength": 1}, **page}, ["query"]),
        ("search_papers", "Search academic providers. Returns source cards, refs and abstract scope; filters apply to every provider.",
         {"query": {**string, "minLength": 1}, "sources": {"type": "array", "minItems": 1,
             "maxItems": len(PAPER_PROVIDERS), "uniqueItems": True,
             "items": {"type": "string", "enum": list(PAPER_PROVIDERS)}},
          "year_from": {"type": "integer", "minimum": 1000, "maximum": 2100},
          "year_to": {"type": "integer", "minimum": 1000, "maximum": 2100}, **page}, ["query"]),
        ("search_sources", "Search all stored sources locally by words in metadata/text; empty query lists sources. No HTTP.",
         {"query": string, **page}, []),
        ("read_url", "Retrieve a URL once, then read exact cached text passages with character offsets.",
         {**target, "focus": {"type": "string", "maxLength": 240}, "offset": page["offset"],
          "max_chars": {"type": "integer", "minimum": 200, "maximum": MAX_READ_CHARS, "default": READ_CHARS}}, []),
        ("find_in_page", "Find a literal phrase in an already stored source; case insensitive, whitespace preserved. No HTTP.",
         {**target, "query": {**string, "minLength": 1}, **page, "limit": {**page["limit"], "default": 5}}, ["query"]),
        ("follow_links", "Filter/page links of a previously retrieved page without fetching targets.",
         {**target, "query": string, **page}, []),
        ("collect_data", "Retrieve a complete bounded data file; collected=true requires a frozen data_snapshot.", target, []),
    ]
    output = []
    for name, description, properties, required in definitions:
        parameters = {"type": "object", "properties": {**properties, "reason": {"type": "string", "maxLength": 240}},
                      "required": required, "additionalProperties": False}
        if "ref" in properties:
            parameters["anyOf"] = [{"required": ["ref"]}, {"required": ["url"]}]
        output.append({"type": "function", "function": {"name": name, "description": description,
                                                          "parameters": parameters}})
    return output


def validate_action(item, *, strict=True) -> tuple[dict | None, dict | None]:
    """Return actionable validation feedback without network or budget consumption."""
    def error(message, **details):
        return None, {"error": "invalid_tool_arguments", "message": message, **details}

    if not isinstance(item, dict) or not isinstance(item.get("tool"), str) or item["tool"] not in TOOLS:
        return error("Choose a tool from the catalog.", available_tools=sorted(TOOLS))
    try:
        check_content(item)
    except SensitiveContentError as exc:
        return error(str(exc))
    tool = item["tool"]
    spec = next(row["function"]["parameters"] for row in tool_catalog() if row["function"]["name"] == tool)
    unknown = set(item) - set(spec["properties"]) - {"tool"}
    if unknown and strict:
        return error("Unsupported arguments; use the listed names.", tool=tool,
                     unsupported_arguments=sorted(map(str, unknown)), allowed_arguments=sorted(spec["properties"]))
    action = {"tool": tool, "reason": str(item.get("reason") or "")[:240]}
    query = item.get("query")
    if tool in {"search_web", "search_papers", "find_in_page"} and (not isinstance(query, str) or not query.strip()):
        return error("A nonempty query string is required.", tool=tool, required=["query"])
    if query is not None and not isinstance(query, str):
        return error("query must be a string.", tool=tool)
    if isinstance(query, str):
        # Literal page search must preserve repeated spaces and line breaks.
        action["query"] = (query if tool == "find_in_page" else " ".join(query.split()))[:500]
    if tool == "search_papers":
        if "sources" in item:
            sources = item["sources"]
            if (not isinstance(sources, list) or not sources or len(sources) > len(PAPER_PROVIDERS)
                    or any(not isinstance(s, str) or s not in PAPER_PROVIDERS for s in sources)):
                return error("sources must be a nonempty list of supported providers.", tool=tool,
                             allowed_sources=list(PAPER_PROVIDERS))
            action["sources"] = sorted(set(sources))
        for key in ("year_from", "year_to"):
            if key in item:
                if type(item[key]) is not int or not 1000 <= item[key] <= 2100:
                    return error(key + " must be an integer between 1000 and 2100.", tool=tool)
                action[key] = item[key]
        if action.get("year_from", 1000) > action.get("year_to", 2100):
            return error("year_from cannot be later than year_to.", tool=tool)
    if not tool.startswith("search_"):
        from .crew_web import _canonical_url
        ref, url = item.get("ref"), _canonical_url(item.get("url", ""))
        if isinstance(ref, str) and re.fullmatch(r"[\w.-]{1,100}", ref):
            action["ref"] = ref
        elif url:
            action["url"] = url
        else:
            return error("Provide an observed ref or an absolute HTTP(S) url.", tool=tool,
                         hint="Use search_sources to recover refs for saved sources.")
    for key in ("offset", "limit", "max_chars"):
        if key in spec["properties"]:
            constraint = spec["properties"][key]
            if key in item and type(item[key]) is not int:
                return error(key + " must be an integer.", tool=tool)
            action[key] = _integer(item.get(key), constraint["default"], constraint["minimum"], constraint["maximum"])
    if tool == "read_url" and item.get("focus") is not None:
        if not isinstance(item["focus"], str):
            return error("focus must be a string.", tool=tool)
        action["focus"] = item["focus"].strip()[:240]
    return action, None


def actions(raw) -> list[dict]:
    """Bound planner actions; legacy surplus fields never expand tool permissions."""
    items = raw.get("actions") if isinstance(raw, dict) else None
    return [action for item in items[:3] for action, _ in [validate_action(item, strict=False)] if action] if isinstance(items, list) else []


def action_key(action) -> str:
    """Selectors belong to a read action, while its underlying fetch is cached."""
    tool = action["tool"]
    if tool.startswith("search_"):
        return dumps([search_key(action), action.get("offset", 0), action.get("limit", 8)])
    return dumps([tool, action.get("url") or action.get("ref"),
                  action.get("query", ""), action.get("focus", ""),
                  action.get("offset", 0), action.get("max_chars", READ_CHARS), action.get("limit", 8)])


def search_key(action) -> str:
    """A search inventory is shared across pages, but never across filters."""
    return dumps([action["tool"], " ".join(action.get("query", "").casefold().split()),
                  sorted(action.get("sources", PAPER_PROVIDERS)), action.get("year_from"), action.get("year_to")])


def _text(record):
    return record.get("extended") or record.get("abstract") or ""


def _terms(query):
    return set(re.findall(r"\w{2,}", query.casefold()))


def _rank(text, terms):
    return sum(term in text.casefold() for term in terms)


def passages(text, *, focus="", offset=0, max_chars=READ_CHARS) -> list[dict]:
    offset = _integer(offset, 0, 0, len(text))
    cap = _integer(max_chars, READ_CHARS, 1, MAX_READ_CHARS)
    terms = _terms(focus)
    starts = [offset]
    width = cap
    if terms:
        # Center candidates on actual matches. Ranking fixed chunks and then
        # clipping their heads can accidentally omit the very matching phrase.
        width = min(600, cap)
        pattern = re.compile("|".join(re.escape(t) for t in sorted(terms, key=lambda t: (-len(t), t))[:64]), re.I)
        candidates = {max(offset, m.start() - min(120, width // 4)) for m in pattern.finditer(text, offset)}
        ranked = sorted(candidates, key=lambda i: (-_rank(text[i:i + width], terms), i))
        selected = []
        for start in ranked:
            if all(start + width <= previous or start >= previous + width for previous in selected):
                selected.append(start)
                if len(selected) >= max(1, min(3, cap // width)):
                    break
        starts = sorted(selected) or [offset]
    output, room = [], cap
    for start in starts:
        end = min(len(text), start + min(width, room))
        if end > start:
            output.append({"start": start, "end": end, "text": text[start:end]})
            room -= end - start
    return output


def source_card(record, *, excerpt_chars=0, focus="") -> dict:
    provenance = (record.get("extended_provenance") if record.get("extended")
                  else record.get("abstract_provenance")) or {}
    scope = (provenance.get("text_scope") or record.get("text_scope")
             or ("provided_excerpt" if record.get("extended")
                 else "abstract_only" if _text(record) else "metadata_only"))
    card = {"ref": record.get("ref") or record.get("id"), "id": record.get("id"),
            "title": str(record.get("title") or "")[:140], "source": record.get("source"),
            "published": str(record.get("published") or "")[:10], "chars": len(_text(record)),
            "text_scope": scope}
    card["evidence_scope"] = "retrieved_text_not_verified_claim" if _text(record) else "metadata_only_not_evidence"
    # Never synthesize a retrieval time from publication dates or local load time.
    for key in ("retrieved_at", "retrieval_scope", "text_retrieved_at", "text_source"):
        if record.get(key):
            card[key] = record[key]
    if provenance:
        card["text_provenance"] = {key: provenance[key] for key in
            ("text_scope", "retrieved_at", "source_url", "requested_version", "resolved_version",
             "response_sha256", "text_sha256", "binding") if provenance.get(key)}
    if excerpt_chars:
        excerpt = passages(_text(record), focus=focus, max_chars=excerpt_chars)
        if excerpt:
            card.update(excerpt=excerpt[0]["text"], excerpt_start=excerpt[0]["start"], excerpt_end=excerpt[0]["end"])
    return card


def source_page(sources, *, query="", offset=0, limit=8) -> dict:
    """Lexical retrieval over the complete stored inventory, with exact excerpts."""
    terms = _terms(query)
    ranked = []
    for record in sources:
        metadata = " ".join(str(record.get(key) or "") for key in ("title", "authors", "source", "published", "id", "url"))
        score = 3 * _rank(metadata, terms) + _rank(_text(record), terms)
        if not terms or score:
            ranked.append((score, record))
    ranked.sort(key=lambda row: -row[0])
    offset, limit = _integer(offset, 0, 0, len(ranked)), _integer(limit, 8, 1, 8)
    end = min(len(ranked), offset + limit)
    return {"sources": [source_card(record, excerpt_chars=240, focus=query) for _, record in ranked[offset:end]],
            "total": len(ranked), "next_offset": end if end < len(ranked) else None,
            "scope": "Local lexical search of stored metadata and extracted text; no HTTP."}


def search_page(result, *, offset=0, limit=8) -> dict:
    key = "sources" if "sources" in result else "results"
    rows = result.get(key) or []
    offset, limit = _integer(offset, 0, 0, len(rows)), _integer(limit, 8, 1, 8)
    end = min(len(rows), offset + limit)
    view = dict(result, **{key: rows[offset:end]}, total=len(rows),
                next_offset=end if end < len(rows) else None)
    if key == "sources":
        view["source_ids"] = [row["id"] for row in view[key] if row.get("chars")]
    return view


def read_source(record, *, focus="", offset=0, max_chars=READ_CHARS) -> dict:
    text = _text(record)
    excerpts = passages(text, focus=focus, offset=offset, max_chars=max_chars)
    end = excerpts[-1]["end"] if excerpts else len(text)
    output = {"source_id": record["id"], "source": source_card(record), "excerpts": excerpts,
              "bounded": sum(p["end"] - p["start"] for p in excerpts) < len(text),
              "next_offset": end if end < len(text) else None}
    if focus:
        output["focus_matched"] = any(_rank(p["text"], _terms(focus)) for p in excerpts)
    if record.get("data_profile"):
        output["data_profile"] = record["data_profile"]
    if record.get("data_snapshot"):
        output["data_snapshot"] = record["data_snapshot"]
    return output


def find_in_page(record, query, *, offset=0, limit=5) -> dict:
    """Literal regex escaping preserves Unicode indices and excludes regex work."""
    if not isinstance(query, str) or not query.strip():
        return {"error": "empty_query"}
    text = _text(record)
    offset = _integer(offset, 0, 0, len(text))
    limit = _integer(limit, 5, 1, 8)
    hits = list(re.finditer(re.escape(query[:500]), text[offset:], re.IGNORECASE))
    matches = []
    for hit in hits[:limit]:
        left, right = offset + hit.start(), offset + hit.end()
        start, end = max(0, left - 120), min(len(text), right + 120)
        matches.append({"start": start, "end": end, "text": text[start:end],
                        "match_start": left, "match_end": right})
    return {"source_id": record["id"], "ref": record.get("ref") or record["id"],
            "text_scope": record.get("text_scope", "abstract_only"), "matches": matches,
            "remaining_matches": len(hits),
            "next_offset": matches[-1]["match_end"] if len(hits) > limit else None,
            "scope": "Search covers stored extracted text only."}


def link_page(rows, *, query="", offset=0, limit=8) -> dict:
    terms = _terms(query)
    rows = [r for r in rows if not terms or _rank(str(r.get("title", "")) + " " + r["url"], terms)]
    if terms:
        rows = sorted(rows, key=lambda r: -_rank(str(r.get("title", "")) + " " + r["url"], terms))
    offset, limit = _integer(offset, 0, 0, len(rows)), _integer(limit, 8, 1, 8)
    end = min(len(rows), offset + limit)
    return {"links": rows[offset:end], "total": len(rows), "next_offset": end if end < len(rows) else None}


def _navigation(row):
    """Long URLs stay in the checkpoint; refs resolve them without token cost."""
    url = str(row.get("url") or "")
    view = {"ref": row.get("ref"), "title": str(row.get("title") or "")[:140],
            "domain": urlsplit(url).hostname or "", "snippet": str(row.get("snippet") or "")[:180]}
    if not view["ref"]:
        view["url"] = url
    return view


def result_view(result) -> dict:
    """Fit a valid structured receipt, dropping whole excerpts to keep offsets exact."""
    view = {key: value for key, value in result.items() if key in {
        "source_id", "source", "ref", "error", "errors", "cache_hit", "evidence", "duplicate",
        "bounded", "next_offset", "focus_matched", "data_profile", "data_snapshot", "scope",
        "remaining_matches", "total", "source_ids", "excerpts", "matches", "sources",
        "collected", "hint", "excluded_by_year", "unknown_year", "excluded_by_identity", "retrieval_status"}}
    for key in ("results", "links"):
        if key in result:
            view[key] = [_navigation(r) for r in result[key][:8]]
    view = json.loads(dumps(view))
    # Oversized metadata is possible even with a small byte-bounded dataset.
    # Optional profiles are removed before retrieved passages.
    while _size(view) > MAX_RESULT_BYTES:
        array = next((key for key in ("links", "results", "sources", "source_ids", "errors", "excerpts", "matches")
                      if len(view.get(key, [])) > 1), None)
        if array:
            view[array].pop()
            if array == "sources" and "source_ids" in view:
                view["source_ids"] = [row["id"] for row in view["sources"] if row.get("chars")]
        elif "data_profile" in view:
            del view["data_profile"]
        elif view.get("excerpts") and len(view["excerpts"][0]["text"]) > 100:
            passage = view["excerpts"][0]
            passage["text"] = passage["text"][:len(passage["text"]) // 2]
            passage["end"] = passage["start"] + len(passage["text"])
            view["bounded"], view["next_offset"] = True, passage["end"]
        elif view.get("excerpts") or view.get("matches"):
            view["excerpts" if view.get("excerpts") else "matches"] = []
        else:
            # Error text / metadata are display data, never executable arguments.
            view = {"source_id": str(result.get("source_id") or "")[:160],
                    "error": str(result.get("error") or "")[:300]}
        view["result_bounded"] = True
    if len(view.get("excerpts", [])) < len(result.get("excerpts", [])):
        view["bounded"] = True
        view["next_offset"] = view["excerpts"][-1]["end"] if view.get("excerpts") else 0
    if len(view.get("matches", [])) < len(result.get("matches", [])):
        view["next_offset"] = view["matches"][-1]["match_end"] if view.get("matches") else 0
    for key in ("links", "results", "sources"):
        if "total" in result and len(view.get(key, [])) < len(result.get(key, [])):
            original_end = result["next_offset"] if result.get("next_offset") is not None else result["total"]
            view["next_offset"] = original_end - len(result[key]) + len(view.get(key, []))
            view["result_bounded"] = True
    return view


def observation(state, question, roadmap, plan) -> dict:
    """Budget the entire next model observation, not just individual page excerpts."""
    focus = question + " " + " ".join(state["gaps"])
    read_urls = {s.get("url") for s in state["sources"]}
    frontier = [r for r in state["frontier"] if r["url"] not in read_urls]
    frontier.sort(key=lambda r: -_rank(str(r.get("title", "")) + " " + str(r.get("snippet", "")), _terms(focus)))
    steps = state["steps"]
    recent = []
    for step in steps[-12:]:
        action = {key: value for key, value in step["action"].items() if key != "reason"}
        recent.append({"action": action, "new_sources": step["new_sources"],
                       "error": str(step["result"].get("error") or "")[:160]})
    view = {"question": question[:2400], "roadmap": {
                "subquestions": [str(s)[:200] for s in roadmap.get("subquestions", [])[:4]],
                "literature_focus": str(roadmap.get("literature_focus") or "")[:240]},
            "search_plan": {"queries": [str(q)[:200] for q in plan.get("queries", [])[:8]]},
            "sources": [source_card(s, excerpt_chars=180, focus=focus) for s in state["sources"][-16:]],
            "frontier": [_navigation(r) for r in frontier[:12]],
            "gaps": [str(g)[:200] for g in state["gaps"][:6]], "recent_actions": recent,
             "tool_results": [result_view(step["result"]) for step in steps[-2:]],
             "tool_feedback": [str(message)[:400] for message in state.get("tool_feedback", [])[:3]],
             "limits": state["limits"],
             "used": {**{key: state[key] for key in ("query_count", "page_count", "http_requests")},
                      "actions": len(steps)}}
    bounded = question != view["question"]
    while _size(view) > MAX_OBSERVATION_BYTES - 300:
        bounded = True
        if len(view["frontier"]) > 3:
            view["frontier"].pop()
        elif len(view["sources"]) > 2:
            view["sources"].pop(0)
        elif len(view["recent_actions"]) > 3:
            view["recent_actions"].pop(0)
        elif len(view["tool_results"]) > 1:
            view["tool_results"].pop(0)
        elif view["roadmap"]:
            view["roadmap"] = {}
        elif len(view["search_plan"]["queries"]) > 2:
            view["search_plan"]["queries"].pop()
        elif len(view["gaps"]) > 2:
            view["gaps"].pop()
        elif len(view["question"]) > 600:
            view["question"] = view["question"][:len(view["question"]) // 2]
        elif view["recent_actions"]:
            view["recent_actions"].pop(0)
        elif view["frontier"]:
            view["frontier"].pop()
        else:
            view["sources"] = []
            view["tool_results"] = []
    view["available"] = {"sources": len(state["sources"]), "unread_links": len(frontier), "actions": len(steps)}
    view["context_bounded"] = bounded or len(view["sources"]) < len(state["sources"]) or len(view["frontier"]) < len(frontier)
    return view
