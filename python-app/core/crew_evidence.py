"""Source-addressed evidence for article planning and review.

Exact quote matching proves provenance, not that an interpretation is correct.
Model judgments and mechanical checks remain separate. All inputs are data;
no source file is imported or executed by this module.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import crew_context as CC, crew_state as CS, workspace as WS
from .crew_entailment import support_assessment

SCHEMA = 1
MAX_CHECKS = 24
MAX_QUOTES_PER_CHECK = 24  # Compound eight-cell claims may also need method and paper anchors.


def _text_spans(text: str, cap: int = 700, min_words: int = 4) -> list[tuple[int, int]]:
    """Stable exact character spans; do not ask a model to retype claim/quote text."""
    spans, start, pos, fence = [], None, 0, ""
    paragraphs = []
    for line in text.splitlines(keepends=True) + [""]:
        fm = re.match(r"^\s*(`{3,}|~{3,})", line)
        boundary = not line.strip() or fm or re.match(r"^\s*#{1,6}\s", line)
        if boundary and start is not None:
            paragraphs.append((start, pos))
            start = None
        if fm:
            token = fm.group(1)
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = ""
        elif not boundary and not fence and start is None:
            start = pos
        pos += len(line)
    for a, b in paragraphs:
        paragraph = text[a:b]
        cuts = [0] + [m.end() for m in re.finditer(
            r"(?<=[.!?])(?:[ \t]*\[(?:\d|observation:|trial:)[^\[\]\r\n]{0,499}\])*\s+(?=[A-Z(\"'])", paragraph)] + [len(paragraph)]
        for left, right in zip(cuts, cuts[1:]):
            while left < right:
                end = min(left + cap, right)
                if end < right:
                    space = paragraph.rfind(" ", left + cap // 2, end)
                    if space > left:
                        end = space
                raw = paragraph[left:end]
                s = a + left + len(raw) - len(raw.lstrip())
                e = a + end - len(raw) + len(raw.rstrip())
                if e > s and len(re.findall(r"\w+", text[s:e])) >= min_words:
                    spans.append((s, e))
                left = end
    return spans


def document_candidates(document: str, kind: str = "research", limit: int = 36) -> list[dict]:
    from .crew_revision import split_sections
    _, sections = split_sections(document, kind)
    # These operator/process notices are inserted by harden_report, not claims
    # about a published source. Keep their offsets intact, but do not demand a
    # paper quotation for them (revisions cannot change code-owned notices).
    notice_prefixes = (
        "> ⚠ **REPORT HAS NO EXPERIMENTAL METRICS.",
        "> ⚠ **THIN EVIDENCE BASE.",
        "> No experiment has run yet:",
        "**No experiment metrics yet**",
        "**No metrics yet, so findings cannot be discussed.**",
        "**No metrics yet, so no conclusion can be drawn.**",
    )
    notices, position = [], 0
    for line in document.splitlines(keepends=True):
        if line.lstrip().startswith(notice_prefixes):
            notices.append((position, position + len(line)))
        position += len(line)
    candidates = []
    for start, end in _text_spans(document, 900, min_words=1):
        if any(a <= start < b for a, b in notices):
            continue
        section = next((s for s in sections if s["start"] <= start < s["end"]), None)
        if section and section["title"].casefold() in {"references", "sources"}:
            continue
        text = document[start:end]
        candidates.append({"claim_ref": f"D{start}:{end}", "claim": text,
                           "section": section["id"] if section else "",
                           "start": start, "end": end,
                           "priority": int(bool(re.search(r"\[\d+\]|\d+%", text)))})
    # Distribute the review sample across sections before filling by priority.
    ordered = sorted(candidates, key=lambda c: (-c["priority"], c["start"]))
    selected, used = [], set()
    for section in dict.fromkeys(c["section"] for c in candidates):
        best = next((c for c in ordered if c["section"] == section), None)
        if best and len(selected) < limit:
            selected.append(best)
            used.add(best["claim_ref"])
    for candidate in ordered:
        if candidate["claim_ref"] not in used and len(selected) < limit:
            selected.append(candidate)
            used.add(candidate["claim_ref"])
    return selected


def candidate_prompt(document: str, kind: str = "research", limit: int = 36) -> str:
    return json.dumps([{k: c[k] for k in ("claim_ref", "claim", "section")}
                       for c in document_candidates(document, kind, limit)], ensure_ascii=False)


def _quote_terms(text):
    terms = set(re.findall(r"\w{3,}|\bs[12]\b|\b\d+(?:\.\d+)?\b", text.casefold()))
    # A prose rate rounded to two decimals must still retrieve its original
    # full-precision source value. Short setup/turn/count tokens matter too.
    for value in re.findall(r"\b\d+\.\d+\b", text):
        try:
            terms.add(f"{float(value):.2f}")
        except (ValueError, OverflowError):
            pass
    return terms


def quote_prompt(sources: list[dict], query: str, cap: int = 30000) -> str:
    terms = _quote_terms(query)
    rows = []
    for source in sources:
        ref = source.get("source_ref", source["id"])
        for start, end in _text_spans(source["text"], 700):
            quote = source["text"][start:end]
            score = len(terms & _quote_terms(quote))
            rows.append((score, {"quote_ref": f"{ref}:{start}:{end}", "source_ref": ref,
                                 "paper_idx": source["paper_idx"], "quote": quote,
                                 **({"text_scope": source["text_scope"]} if source.get("text_scope") else {})}))
    rows.sort(key=lambda item: (-item[0], item[1]["quote_ref"]))
    output, size = [], 0
    # Include a small relevant sample from every source, then fill by relevance.
    first = [next((row for _, row in rows if row["source_ref"] == s.get("source_ref", s["id"])), None)
             for s in sources]
    seen = set()
    for row in first + [row for _, row in rows]:
        if not row or row["quote_ref"] in seen:
            continue
        item = json.dumps(row, ensure_ascii=False)
        if size + len(item) + 2 > cap:
            continue
        output.append(row)
        seen.add(row["quote_ref"])
        size += len(item) + 2
    return json.dumps(output, ensure_ascii=False)


def claim_quote_bank(sources, claims, document, cap=18000, per_claim_limit=12):
    """Retrieve a bounded quote pool for each claim and cited reference.

    The returned quote table is shared to keep the prompt compact, but the
    third return value records which exact anchors were retrieved for each
    claim.  This prevents a model from borrowing a same-source quote retrieved
    for another claim in the batch.
    """
    if not 1 <= per_claim_limit <= MAX_QUOTES_PER_CHECK:
        raise ValueError("per-claim quote limit must fit one audit check")
    registered = [s for s in sources if s["paper_idx"] is not None]
    requirements = {}
    ranked = []
    for claim in claims:
        cited, local_refs, invalid, _ = _claim_reference_scope(document, claim["claim"], claim["start"])
        ref = claim["claim_ref"]
        requirements[ref] = sorted(cited)
        if invalid:
            selected = []
        elif cited or local_refs:
            selected = [s for s in sources if s["paper_idx"] in cited or _local_quote_matches(s, local_refs)]
        else:
            selected = [s for s in (registered or sources) if not _local_only_source(s)]
        # One audit check cannot consume more than this many anchors, so
        # exposing a larger per-claim pool only dilutes relevance and lets
        # unrelated same-source passages leak between claims.
        rows = json.loads(quote_prompt(selected, claim["claim"], cap))[:per_claim_limit]
        ranked.append((ref, rows))
    output, seen, used = [], set(), 0
    allowed = {claim["claim_ref"]: set() for claim in claims}
    for rank in range(max((len(rows) for _, rows in ranked), default=0)):
        for ref, rows in ranked:
            if rank >= len(rows):
                continue
            row = rows[rank]
            if row["quote_ref"] in seen:
                allowed[ref].add(row["quote_ref"])
                continue
            size = len(json.dumps(row, ensure_ascii=False)) + 2
            if used + size > cap:
                continue
            output.append(row)
            seen.add(row["quote_ref"])
            allowed[ref].add(row["quote_ref"])
            used += size
    return requirements, output, {ref: sorted(values) for ref, values in allowed.items()}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_sources(crew) -> list[dict]:
    sources = []

    def add(kind, text, *, paper_idx=None, path="", label="", provenance="", source_ref="",
            citation_metadata=None, text_scope=""):
        if not isinstance(text, str) or (not text.strip() and citation_metadata is None):
            return
        digest = _hash(text)
        sid = "src-" + _hash(f"{kind}|{paper_idx}|{path}|{digest}")[:16]
        if not source_ref:
            source_ref = f"P{paper_idx}{'A' if kind == 'paper_abstract' else 'F'}" if paper_idx else "RUN"
        item = {"id": sid, "source_ref": source_ref, "kind": kind, "paper_idx": paper_idx,
                "path": path, "label": label, "sha256": digest,
                "text": text, "provenance": provenance}
        if text_scope:
            item["text_scope"] = text_scope
        if citation_metadata is not None:
            item["citation_metadata"] = citation_metadata
            item["citation_metadata_sha256"] = _hash(json.dumps(
                citation_metadata, sort_keys=True, ensure_ascii=False))
        sources.append(item)

    def text_metadata(paper, field, text, fallback):
        info = paper.get(field + "_provenance")
        if not isinstance(info, dict):
            return fallback, {}
        verified_bytes = info.get("text_sha256") == _hash(text)
        # A receipt for a different text cannot attribute this excerpt. Scope
        # and digests are recorded provenance, not attestation or completeness.
        if info.get("text_sha256") is not None and not verified_bytes:
            return fallback, {}
        known = {"abstract_only", "retrieved_excerpt", "retrieved_page_text",
                 "provided_excerpt", "provided_fulltext"}
        scope = info.get("text_scope")
        if not isinstance(scope, str) or scope not in known:
            return fallback, {}
        if scope.startswith("retrieved_") and not verified_bytes:
            return fallback, {}
        # Reloading a legacy supplied excerpt can attach a derived receipt
        # without changing its bytes or scope. Keep the same ledger identity.
        if scope == fallback and info.get("binding") == "provided_record" and not info.get("retrieved_at"):
            return fallback, {}
        return scope, {k: info[k] for k in
                       ("text_scope", "retrieved_at", "source_url", "provider", "requested_version",
                        "resolved_version", "response_sha256", "text_sha256", "binding")
                       if isinstance(info.get(k), str) and len(info[k]) <= 1400}

    for i, paper in enumerate(getattr(crew, "papers", []) or [], 1):
        provenance = ("retrieved_public_web_unvalidated" if paper.get("source") == "Web" else "published_source")
        metadata = {key: paper[key] for key in (
            "id", "title", "authors", "published", "year", "venue", "url", "doi",
            "arxiv_id", "source_document_id", "citation_status", "citation_source_format")
                    if paper.get(key) is not None}
        if paper.get("citation_source_format"):
            provenance = "approved_imported_reference"
        abstract = paper.get("abstract") if isinstance(paper.get("abstract"), str) else ""
        extended = paper.get("extended") if isinstance(paper.get("extended"), str) else ""
        abstract_scope, abstract_origin = text_metadata(paper, "abstract", abstract, "abstract_only")
        extended_fallback = ("verified_paraphrase" if paper.get("snapshot_scope") == "verified_paraphrase"
                             else "provided_excerpt")
        extended_scope, extended_origin = (("verified_paraphrase", {}) if extended_fallback == "verified_paraphrase"
                                           else text_metadata(paper, "extended", extended, extended_fallback))
        add("paper_abstract", abstract, paper_idx=i,
            label=paper.get("title", ""), path=f"01_papers.json#/{i - 1}/abstract",
            provenance=provenance, text_scope=abstract_scope,
            citation_metadata=({**metadata, "text_scope": abstract_scope, "text_provenance": abstract_origin}
                               if abstract.strip() else None))
        # Keep the stored paper_fulltext kind for old consumers, but do not
        # imply all supplied extended text is a complete paper.
        add("paper_fulltext", extended, paper_idx=i,
            label=paper.get("title", ""), path=f"01_papers.json#/{i - 1}/extended",
            provenance=provenance, text_scope=extended_scope,
            citation_metadata=({**metadata, "text_scope": extended_scope, "text_provenance": extended_origin}
                               if extended.strip() else None))
        if not (abstract.strip() or extended.strip()):
            add("bibliographic_record", "", paper_idx=i,
                path=f"01_imported_references.json#/{i - 1}", label=paper.get("title", ""),
                provenance=provenance, source_ref=f"P{i}M", citation_metadata=metadata)
    from . import crew_report_contract as CONTRACT
    contract = CONTRACT.load(crew)
    for source in contract["sources"]:
        add(source.get("kind") or "supplementary_source", source["text"], paper_idx=source["citation"],
            source_ref=f"REF{source['citation']}", path=source["path"], label=source["title"],
            provenance=source.get("provenance") or "registered_artifact")
    base = getattr(crew, "dir", None)
    if base is not None:
        for index, item in enumerate(getattr(crew, "local_inputs", []) or [], 1):
            add("workspace", WS.read_text(item["snapshot"], base=base), source_ref=f"W{index}",
                path=item["snapshot"], label=item["path"], provenance="user_supplied")
    results = getattr(crew, "results", {}) or {}
    if results.get("ran") and results.get("metrics") and not (
            len(results["metrics"]) == 1 and "ERROR" in results["metrics"]):
        # Successful execution is not the same as real-world data. A simulation
        # remains explicitly simulated even when the code ran successfully.
        provenance = "simulated" if results.get("data_kind") == "synthetic" else "executed_unverified_origin"
        run_citation = next((s["citation"] for s in contract["sources"]
                             if s.get("kind") == "run_record"), None)
        if run_citation is not None and base is not None and contract.get("bindings"):
            code = WS._jail("04_experiment.py", base=base)
            # load() has checked the code/result/input identities. This is code
            # bound to that registered run, not a paper or a peer-review claim.
            add("run_code", code.read_bytes().decode("utf8"), paper_idx=run_citation,
                source_ref="RUNCODE", path="04_experiment.py", label="Code bound to the registered local run",
                provenance="bound_to_registered_run")
        add("experiment", json.dumps(results, ensure_ascii=False, sort_keys=True),
            paper_idx=run_citation, path="05_results.json", label="Recorded experiment results", provenance=provenance)
        from . import crew_results as RESULTS
        for table_index, (_, rows) in enumerate(RESULTS.tables(results["metrics"]), 1):
            for row_index, row in enumerate(rows, 1):
                add("measured_cell", json.dumps(row, ensure_ascii=False),
                    paper_idx=run_citation, source_ref=f"CELL{table_index}_{row_index}", path="05_results.json",
                    label="Measured cell from this run", provenance=provenance)
        add("run_verification", json.dumps(RESULTS.verification(crew), ensure_ascii=False),
            paper_idx=run_citation, source_ref="RUNVERIFY", path="context/writing_evidence.json",
            label="Recorded verification status", provenance="process_record")
    if getattr(crew,'project_file',None):
        from . import crew_research
        view=crew_research.refresh(crew)
        for row in view['observations']:
            add('imported_observation',json.dumps(row,ensure_ascii=False),source_ref='M:'+row['id'],
                label=row['id'],provenance='user_reported')
        for i,context in enumerate(view['trial_context']):
            add('imported_trial_context',json.dumps(context,ensure_ascii=False),source_ref=f'TRIAL:{i}',
                label='Supplied adverse trial scope',provenance='user_reported')
    for material in getattr(crew, "approved_context_materials", []) or []:
        text = material.get("content") or ""
        add("approved_context_only", text, source_ref=f"CTX:{material.get('id', '')}",
            path=f"research/materials/{material.get('id', '')}",
            label=str(material.get("id") or "Approved context material"),
            provenance=material.get("classification", "approved_context_only"))
    return sources


def source_digest(sources: list[dict]) -> str:
    return _hash(json.dumps([(s["id"], s["sha256"], s.get("citation_metadata_sha256"))
                             for s in sources], sort_keys=True))


def passages(sources: list[dict], query: str, cap: int = 40000,
             paper_indices: list[int] | None = None) -> str:
    selected = [s for s in sources if paper_indices is None or
                s["paper_idx"] in paper_indices or s["paper_idx"] is None
                or s["kind"] not in {"paper_abstract", "paper_fulltext"}]
    record = {f"{s.get('source_ref', s['id'])} | {s['id']} | {s.get('text_scope') or s['kind']} "
              f"| paper [{s['paper_idx']}] | {s['path']}": s["text"] for s in selected}
    text, _ = CC.select_context(record, query, cap)
    return text or "(no source passages available)"


_LOCAL_MARKER = re.compile(r"\[(observation|trial):([^\[\]\r\n]{0,499})\](?P<md_link>[ \t]*\()?", re.I)
_TRAILING_MARKERS = re.compile(r"(?:[ \t]*\[(?:\d|observation:|trial:)[^\[\]\r\n]{0,499}\](?![ \t]*\())+")
_LOCAL_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_LOCAL_KINDS = {"M": "imported_observation", "TRIAL": "imported_trial_context"}


def _claim_reference_scope(document, claim, start):
    from . import crew_claims as CLAIMS

    text = claim
    if start >= 0:
        trailing = _TRAILING_MARKERS.match(document[start + len(claim):])
        if trailing:
            text += trailing[0]
    records = list(CLAIMS.citation_records(text))
    clean = CLAIMS._INLINE_CODE.sub(lambda m: " " * len(m[0]), text)
    refs = set()
    invalid = any(r["invalid"] for r in records)
    locators = {}
    for record in records:
        for idx, labels in record["locators"].items():
            locators.setdefault(str(idx), []).extend(labels)
    for match in _LOCAL_MARKER.finditer(clean):
        label, key = match[1].casefold(), match[2]
        if match["md_link"] is not None:
            invalid = True
        elif label == "observation" and len(key) <= 64 and _LOCAL_ID.fullmatch(key):
            refs.add("M:" + key)
        elif label == "trial" and re.fullmatch(r"(?:0|[1-9][0-9]{0,3})", key):
            refs.add("TRIAL:" + key)
        else:
            invalid = True
    return {i for r in records for i in r["indices"]}, refs, invalid, locators


def claim_local_refs(document, claim, start):
    """Explicit local evidence addresses (not a source or execution grant)."""
    return _claim_reference_scope(document, claim, start)[1]


def _claim_citations(document: str, claim: str, start: int) -> set[int]:
    return _claim_reference_scope(document, claim, start)[0]


def _local_quote_matches(source, refs):
    ref = source.get("source_ref") or ""
    return ref in refs and source.get("kind") == _LOCAL_KINDS.get(ref.split(":", 1)[0])


def _evidence_matches_scope(document, claim, start, quotes):
    cited, local_refs, invalid, locators = _claim_reference_scope(document, claim, start)
    present_papers = {q["paper_idx"] for q in quotes if q["quote_found"] and q["paper_idx"] is not None}
    present_local = {q["source_ref"] for q in quotes if q["quote_found"] and _local_quote_matches(q, local_refs)}
    wrong_local = any(q["quote_found"] and _local_only_source(q) and not _local_quote_matches(q, local_refs)
                      for q in quotes)
    return not invalid and not wrong_local and cited <= present_papers and local_refs <= present_local, locators


def _local_only_source(source):
    return source.get("kind") in _LOCAL_KINDS.values()


def normalize_checks(checks, sources: list[dict], document: str, *, strict=True, kind="research", max_checks=MAX_CHECKS) -> list[dict]:
    """Bind quotes to the named source/cited paper, never the entire paper pool."""
    by_id = {s["id"]: s for s in sources}
    by_ref = {s.get("source_ref", s["id"]): s for s in sources}
    doc_refs = {c["claim_ref"]: c for c in document_candidates(document, kind, limit=100000)}
    out = []
    for raw in checks if isinstance(checks, list) else []:
        if len(out) >= max_checks:
            break
        if not isinstance(raw, dict):
            continue
        if "quote_refs" in raw:
            refs = raw["quote_refs"]
            valid_refs = (isinstance(refs, list) and 1 <= len(refs) <= MAX_QUOTES_PER_CHECK
                          and all(isinstance(r, str) and r for r in refs) and len(set(refs)) == len(refs))
            children = []
            if valid_refs:
                for ref in refs:
                    # Aggregate rows project the first quote's source fields
                    # for display only. Rebuild each identity from its own ID.
                    one = {k: v for k, v in raw.items() if k not in
                           {"quote_refs", "quote_ref", "paper_idx", "source_id", "source_ref", "quote"}}
                    one["quote_ref"] = ref
                    children.extend(normalize_checks([one], sources, document, strict=strict,
                                                     kind=kind, max_checks=1))
            if children:
                claim = dict(children[0])
            else:
                one = {k: v for k, v in raw.items() if k not in {"quote_refs", "quote_ref"}}
                one["quote_ref"] = None
                fallback = normalize_checks([one], sources, document, strict=strict, kind=kind, max_checks=1)
                if not fallback:
                    continue
                claim = fallback[0]
            evidence = [{k: c.get(k) for k in ("quote_ref", "source_ref", "source_id", "source_sha256",
                                               "source_path", "paper_idx", "quote", "quote_span", "quote_found", "kind")}
                        for c in children]
            match, locators = _evidence_matches_scope(
                document, claim["claim"], (claim.get("claim_span") or {}).get("start", -1), evidence)
            claim["quote_refs"], claim["evidence"] = refs if valid_refs else [], evidence
            claim["quote_found"] = bool(valid_refs and len(children) == len(refs)
                                         and all(c["quote_found"] for c in children))
            claim["citation_matches"] = match
            claim["citation_locators"] = locators
            claim["grounded"] = claim["quote_found"] and claim["claim_found"] and claim["citation_matches"]
            claim["verdict"] = claim["model_verdict"] if claim["grounded"] else "uncertain"
            claim["id"] = "claim-" + _hash(claim["claim_ref"] + "|" + json.dumps(refs, sort_keys=True))[:16]
            out.append(claim)
            continue
        claim_ref = str(raw.get("claim_ref") or "")
        candidate = doc_refs.get(claim_ref) if claim_ref else None
        claim = candidate["claim"] if candidate else str(raw.get("claim") or "").strip()[:1200]
        quote = str(raw.get("quote") or "").strip()[:1200]
        quote_ref = str(raw.get("quote_ref") or "")
        quote_source = None
        addressed_span = None
        if quote_ref:
            qm = re.fullmatch(r"([^\r\n]{1,160}):(\d{1,9}):(\d{1,9})", quote_ref)
            if qm and qm[1] in by_ref:
                chosen = by_ref[qm[1]]
                span = (int(qm[2]), int(qm[3]))
                if span in _text_spans(chosen["text"], 700):
                    quote_source = chosen
                    addressed_span = span
                    quote = chosen["text"][span[0]:span[1]]
        if not claim:
            continue
        supplied_idx = raw.get("paper_idx")
        idx = int(supplied_idx) if not isinstance(supplied_idx, bool) and str(supplied_idx).isdigit() else None
        invalid_idx = supplied_idx is not None and (idx is None or idx < 1)
        sid = str(raw.get("source_id") or "")
        source_ref = str(raw.get("source_ref") or "")
        if quote_ref:
            candidates = [quote_source] if quote_source else []
            candidates = [s for s in candidates if (not sid or s["id"] == sid)
                          and (not source_ref or s.get("source_ref") == source_ref)]
        elif sid:
            candidates = [by_id[sid]] if sid in by_id else []
        elif source_ref:
            candidates = [by_ref[source_ref]] if source_ref in by_ref else []
        else:
            candidates = [s for s in sources if idx is not None and s["paper_idx"] == idx]
        # A supplied source ID and citation index must agree. Invalid IDs never
        # fall back to a different paper that happens to contain the same words.
        candidates = [s for s in candidates if not invalid_idx and (idx is None or s["paper_idx"] == idx)]
        source = next((s for s in candidates if quote and quote in s["text"]), None)
        claim_start = candidate["start"] if candidate else -1
        if not candidate and not claim_ref:
            # Legacy literal claims have no D address. An explicit section
            # must resolve uniquely, and duplicate text cannot guess an offset.
            from .crew_revision import split_sections
            supplied_section = str(raw.get("section") or "").strip().casefold()
            left, right = 0, len(document)
            if supplied_section:
                _, sections = split_sections(document, kind)
                scoped = [s for s in sections if supplied_section in (s["id"].casefold(), s["title"].casefold())]
                left, right = (scoped[0]["start"], scoped[0]["end"]) if len(scoped) == 1 else (0, 0)
            point = document.find(claim, left, right)
            if point >= 0 and document.find(claim, point + len(claim), right) < 0:
                claim_start = point
        quote_start = (addressed_span[0] if addressed_span else source["text"].find(quote)) if source else -1
        reported = raw.get("model_verdict", raw.get("verdict"))
        verdict = reported if reported in ("supported", "contradicted", "uncertain") else "uncertain"
        # The anchored quotation must belong to a paper the sentence actually
        # cites. The current claim_ref/quote_ref schema does not supply paper_idx,
        # so validating only that optional field lets a P1 quote justify [2].
        citation_matches, locators = _evidence_matches_scope(
            document, claim, claim_start,
            [dict(source, quote_found=True)] if source is not None else [])
        if source is not None and _local_only_source(source):
            local_refs = _claim_reference_scope(document, claim, claim_start)[1]
            citation_matches = citation_matches and _local_quote_matches(source, local_refs)
        grounded = source is not None and citation_matches and (claim_start >= 0 or not strict)
        status = verdict if grounded else "uncertain"
        chosen_id = source["id"] if source else sid
        cid = "claim-" + _hash(f"{claim_start}|{claim}|{chosen_id}|{quote}")[:16]
        if any(c["id"] == cid for c in out):
            continue
        out.append({"id": cid, "claim": claim, "paper_idx": source["paper_idx"] if source else idx,
                    "claim_ref": claim_ref, "quote_ref": quote_ref,
                    "source_ref": source.get("source_ref", "") if source else source_ref,
                    "source_id": chosen_id, "quote": quote, "verdict": status,
                    "model_verdict": verdict, "quote_found": source is not None,
                    "reported_model_verdict":raw.get("reported_model_verdict",verdict),
                    "evidence_binding_issue":raw.get("evidence_binding_issue",""),
                    "claim_found": claim_start >= 0, "citation_matches": citation_matches,
                    "citation_locators": locators, "kind": source.get("kind") if source else None,
                    "grounded": grounded,
                    "source_sha256": source["sha256"] if source else None,
                    "source_path": source["path"] if source else None,
                    "quote_span": {"start": quote_start, "end": quote_start + len(quote)} if source else None,
                    "claim_span": {"start": claim_start, "end": claim_start + len(claim)} if claim_start >= 0 else None,
                    "provenance": source["provenance"] if source else "unresolved",
                    "section": candidate["section"] if candidate else str(raw.get("section") or "")[:200]})
    # Validate support on the *combined* evidence, not the first record
    # copied from a child. A verified address is not a semantic judgment.
    paper_ids = {s["paper_idx"] for s in sources
                 if s.get("kind") in {"paper_abstract", "paper_fulltext", "bibliographic_record"}}
    for row in out:
        row.pop("entailment_issue", None)
        row.pop("quantity_grounding", None)
        if row["grounded"]:
            evidence_rows = row.get("evidence", [row])
            cited, local_refs, _, _ = _claim_reference_scope(
                document, row["claim"], (row.get("claim_span") or {}).get("start", -1))
            # An unrelated paper or observation may not donate a value.
            evidence_rows = [q for q in evidence_rows
                             if ((not cited and not local_refs and not _local_only_source(q))
                                 or q["paper_idx"] in cited or _local_quote_matches(q, local_refs))]
            evidence = [(q["paper_idx"], q["quote"]) for q in evidence_rows]
            # Use the bound source, never model-supplied metadata. Partial
            # JSON excerpts cannot donate a quantity from a note or condition.
            observation_refs = {}
            for i, item in enumerate(evidence_rows):
                origin = by_id.get(item.get("source_id"), {})
                if (origin.get("kind") == "imported_observation"
                        and origin.get("provenance") == "user_reported"
                        and origin["text"].startswith("{")):
                    observation_refs[i] = origin["source_ref"] if item["quote"] == origin["text"] else None
            assessment = support_assessment(row["claim"], evidence, paper_ids,
                                            observation_refs=observation_refs)
            row["quantity_grounding"] = assessment["quantity_grounding"]
            for quantity in row["quantity_grounding"]["quantities"]:
                for candidate in quantity["evidence"]:
                    addressed = evidence_rows[candidate["evidence_index"]]
                    candidate.update(quote_ref=addressed.get("quote_ref", ""),
                                     source_id=addressed.get("source_id", ""),
                                     source_sha256=addressed.get("source_sha256"),
                                     quote_span=addressed.get("quote_span"))
            issue = assessment["issue"]
            if issue and row["verdict"] == "supported":
                row.update(verdict="uncertain", entailment_issue=issue)
    return out


def build_ledger(sources: list[dict], checks, document: str, *, strict=True) -> dict:
    claims = normalize_checks(checks, sources, document, strict=strict)
    return {"schema": SCHEMA, "source_digest": source_digest(sources), "sources": sources,
            "claims": claims, "document_sha256": _hash(document),
            "scope": "selected claims only; quote matching is not semantic proof",
            "supported": sum(c["verdict"] == "supported" and c["grounded"] for c in claims),
            "uncertain": sum(c["verdict"] == "uncertain" for c in claims),
            "contradicted": sum(c["verdict"] == "contradicted" for c in claims)}


def save(crew, ledger: dict) -> None:
    crew.evidence_ledger = ledger
    crew._write("evidence_ledger.json", json.dumps(ledger, ensure_ascii=False, indent=2))
    lines = ["# Evidence ledger", "", ledger["scope"], ""]
    for c in ledger["claims"]:
        lines += [f"## {c['id']} — {c['verdict']}", c["claim"],
                  f"Source: {c['source_id'] or '(unresolved)'} · {c['source_path'] or 'unknown'}",
                  f"Provenance: {c['provenance']} · exact quote found: {c['quote_found']}",
                  f"> {c['quote']}", ""]
    if not ledger["claims"]:
        lines.append("No claims have been assessed. This is not evidence of correctness.")
    crew._write("evidence_ledger.md", "\n\n".join(lines))


def ensure(crew) -> dict:
    sources = build_sources(crew)
    ledger = getattr(crew, "evidence_ledger", None)
    base = getattr(crew, "dir", None)
    if not ledger and base is not None and WS._jail("evidence_ledger.json", base=base).is_file():
        ledger = CS.read_json(base, "evidence_ledger.json")
    if not isinstance(ledger, dict) or ledger.get("schema") != SCHEMA or \
            ledger.get("source_digest") != source_digest(sources):
        checks = ledger.get("claims", []) if isinstance(ledger, dict) else []
        ledger = build_ledger(sources, checks, getattr(crew, "literature", ""))
        save(crew, ledger)
    else:
        # Persisted booleans/verdicts are not authority. Recompute quote and claim
        # anchors against the current immutable inputs before using a saved ledger.
        validated = build_ledger(sources, ledger.get("claims", []), getattr(crew, "literature", ""))
        if validated != ledger:
            save(crew, validated)
        ledger = validated
    crew.evidence_ledger = ledger
    return ledger


def prompt(ledger: dict, cap: int = 14000) -> str:
    rows = [{k: c[k] for k in ("id", "claim", "paper_idx", "source_id", "quote",
                              "verdict", "grounded", "provenance")}
            for c in ledger.get("claims", [])]
    text = json.dumps(rows, ensure_ascii=False, indent=2)
    if len(text) > cap:
        # Whole records only; an arbitrary JSON slice would obscure verdicts.
        while rows and len(text) > cap:
            rows.pop()
            text = json.dumps(rows, ensure_ascii=False, indent=2)
        text += "\n[Some claim records omitted; full ledger is evidence_ledger.json.]"
    return text + "\nQuote provenance is checked mechanically; model support judgments remain fallible."


def invalidate_stale_audit(crew, report: str) -> None:
    """Never attach old claim offsets to a revised paper."""
    audit = getattr(crew, "article_audit", None)
    path = WS._jail("08d_article_audit.json", base=crew.dir)
    if audit is None and path.is_file():
        audit = CS.read_json(crew.dir, "08d_article_audit.json")
    current = _hash(report)
    review_path = WS._jail("peer_review.json", base=crew.dir)
    if review_path.is_file():
        review = CS.read_json(crew.dir, "peer_review.json")
        review_sha = str(review.get("report_sha256") or (audit or {}).get("report_sha256") or "")
        if review_sha != current and review.get("status") != "not_assessed":
            if not re.fullmatch(r"[0-9a-f]{64}", review_sha):
                review_sha = _hash(json.dumps(review, ensure_ascii=False, sort_keys=True))
            prior_review = f"context/review_history/{review_sha}.json"
            if not WS._jail(prior_review, base=crew.dir).exists():
                WS.atomic_write(WS._jail(prior_review, base=crew.dir), review_path.read_bytes())
            crew._write("peer_review.json", json.dumps({
                "report_sha256": current, "status": "not_assessed", "scored": False,
                "verdict": "Unreviewed", "prior_review": prior_review,
                "scope": "Paper changed; archived findings do not review this version.",
            }, ensure_ascii=False, indent=2))
    if not audit or audit.get("report_sha256") == current:
        return
    old = str(audit.get("report_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", old):
        old = _hash(json.dumps(audit, ensure_ascii=False, sort_keys=True))
    archive = f"context/audit_history/{old}.json"
    if not WS._jail(archive, base=crew.dir).exists():
        crew._write(archive, json.dumps(audit, ensure_ascii=False, indent=2))
    stale = {"schema": SCHEMA, "report_sha256": current, "previous_report_sha256": old,
             "claims": [], "assessed": 0, "issues": 0, "status": "not_assessed",
             "scope": "Paper changed; previous audit archived. Fresh source review is required."}
    crew.article_audit = stale
    crew._write("08d_article_audit.json", json.dumps(stale, ensure_ascii=False, indent=2))


def audit(crew, checks, report: str, *, assigned=None, persist=True) -> dict:
    """Assess an assignment; a batch must not replace the whole-document audit."""
    ledger = ensure(crew)
    assignment_errors = []
    if assigned is not None:
        expected = {c["claim_ref"]: c for c in assigned}
        by_ref = {}
        invalid = set()
        for row in checks if isinstance(checks, list) else []:
            ref = row.get("claim_ref") if isinstance(row, dict) else None
            if not isinstance(ref, str) or ref not in expected:
                assignment_errors.append("Unknown or missing claim_ref")
                continue
            if ref in by_ref:
                invalid.add(ref)
                assignment_errors.append(f"Duplicate claim_ref: {ref}")
            by_ref[ref] = row
        checks = []
        for ref in expected:
            row = by_ref.get(ref)
            if ref in invalid or not row or row.get("verdict") not in ("supported", "contradicted", "uncertain"):
                row = {"claim_ref": ref, "quote_ref": None, "verdict": "uncertain"}
                invalid.add(ref)
            checks.append(row)
        unresolved = [ref for ref in expected if ref not in by_ref or ref in invalid]
    else:
        unresolved = []
    claims = normalize_checks(checks, ledger["sources"], report, kind=crew.task_kind,
                              max_checks=max(MAX_CHECKS, len(assigned or [])))
    # normalize_checks already bound exact D/Q offsets and section. Searching
    # again by substring would relocate repeated claims or their citations.
    issues = [c for c in claims if not c["grounded"] or c["verdict"] != "supported"]
    assigned_count = len(assigned) if assigned is not None else len(claims)
    completed = max(0, len(claims) - len(unresolved))
    coverage_complete = bool(assigned_count) and not unresolved and not assignment_errors and len(claims) == assigned_count
    result = {"schema": SCHEMA, "report_sha256": _hash(report), "claims": claims,
              "assigned": assigned_count, "assessed": completed,
              "unresolved": unresolved, "assignment_errors": assignment_errors,
              "coverage_complete": coverage_complete,
              "issues": len(issues) + bool(assignment_errors),
              "scope": "All assigned selected claims; selection is not exhaustive whole-article verification",
              "status": "incomplete" if not coverage_complete else "needs_attention" if issues else "assessed"}
    if persist:
        crew.article_audit = result
        crew._write("08d_article_audit.json", json.dumps(result, ensure_ascii=False, indent=2))
    return result


def trim_references(crew, report: str) -> str:
    """Keep stable citation numbers, but do not force uncited sources into the article."""
    from .crew import coverage_gaps, replace_section, _sec
    from . import crew_report_contract as CONTRACT
    registry = CONTRACT.registry(crew)
    used = set(coverage_gaps(report, registry)["cited"])
    lines, excluded = [], []
    for i, paper in enumerate(registry, 1):
        if i not in used:
            excluded.append({"paper_idx": i, "title": paper.get("title", ""),
                             "reason": "not cited in this draft; retained in the research corpus"})
            continue
        from . import crew_metadata as META
        lines.append(META.reference(paper, i))
    crew._write("source_use.json", json.dumps({"cited": sorted(used), "excluded": excluded},
                                             ensure_ascii=False, indent=2))
    body = "\n".join(lines) or "_No retrieved papers are cited in this draft._"
    report, _ = replace_section(report, _sec("tham_khao", crew.task_kind)["match"], body)
    return report
