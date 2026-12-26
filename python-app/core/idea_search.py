"""Bounded, model-free literature discovery for a saved research question."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
import time

import requests

from . import crew_metadata, crew_tools, research_project as P, run_spec, services, workspace as WS
from .content_safety import check_content, web_link

PROVIDERS = ("OpenAlex", "Crossref")
MAX_QUERIES = 3
MAX_PAPERS = 10
MAX_SECONDS = 90
_ENDPOINTS = {"OpenAlex": "https://api.openalex.org/works", "Crossref": "https://api.crossref.org/works"}
_FIELDS = ("id", "source", "title", "url", "doi", "arxiv_id", "published", "venue", "authors", "abstract")


@dataclass(frozen=True)
class Plan:
    queries: tuple[str, ...]
    providers: tuple[str, ...]

    @property
    def tasks(self):
        return [(q, provider) for q in self.queries for provider in self.providers]


def plan(lines, providers) -> Plan:
    queries = {}
    for line in lines:
        query = " ".join(line.split())
        if query:
            check_content(query)
            if len(query) > 200:
                raise ValueError("Shorten each search query to 200 characters or fewer.")
            queries.setdefault(query.casefold(), query)
    if not 1 <= len(queries) <= MAX_QUERIES:
        raise ValueError("Enter one to three distinct queries, one per line.")
    selected = set(providers)
    if not selected or not selected.issubset(PROVIDERS):
        raise ValueError("Select at least one academic index.")
    return Plan(tuple(queries.values()), tuple(p for p in PROVIDERS if p in selected))


def suggest_queries(question: str) -> tuple[str, ...]:
    """Use the project's question only. Keep keywords in every fallback search."""
    from .crew import keyword_query
    from .crew_search import SYNONYMS
    check_content(question)
    keywords = (keyword_query(question) or " ".join(question.split()))[:140].strip()
    if not keywords:
        raise ValueError("Enter a research question first.")
    terms = keywords.split()
    expanded = next((SYNONYMS[w.casefold()][0] for w in terms if w.casefold() in SYNONYMS), "")
    alternate = f"{keywords} {expanded or 'empirical evidence'}"
    return plan([keywords, f"{keywords} systematic review", alternate], PROVIDERS).queries


def _clean(row, *, allow_arxiv=False):
    if not isinstance(row, dict):
        raise ValueError("Invalid publication record.")
    paper = crew_metadata.normalize({k: row[k] for k in _FIELDS if k in row}, required=True)
    if (not web_link(paper["url"]) or not isinstance(paper.get("arxiv_id", ""), str)
            or paper.get("source") not in (PROVIDERS + ("arXiv",) if allow_arxiv else PROVIDERS)):
        raise ValueError("Invalid publication record.")
    data = {k: paper[k] for k in _FIELDS if k in paper}
    check_content(data)
    if len(P.canonical(data)) > 48_000:
        raise ValueError("Publication record too large.")
    return data


def _terms(text):
    return set(re.findall(r"[^\W_]+", text.casefold())) - {
        "a", "an", "and", "for", "from", "in", "of", "on", "the", "to", "with",
        "systematic", "review", "evidence", "empirical"}


def _rank(queries, previous, rows, *, allow_arxiv=False):
    """Prefer overlap in titles, then abstract coverage. Never merge conflicting IDs."""
    terms = _terms(" ".join(queries))
    anchors = _terms(queries[0])
    candidates = []
    for row in rows[:10]:
        try:
            candidates.append(_clean(row, allow_arxiv=allow_arxiv))
        except (TypeError, ValueError, KeyError):
            continue
    ranked = []
    for paper in crew_tools.merge_papers([previous, candidates]):
        title = terms & _terms(paper["title"])
        abstract = terms & _terms(paper.get("abstract") or "")
        if (paper.get("identity_conflict") or not (title or abstract)
                or (anchors and not anchors.intersection(title | abstract))):
            continue
        score = 3 * len(title) + len(abstract - title)
        ranked.append((score, _clean(paper, allow_arxiv=allow_arxiv)))
    ranked.sort(key=lambda pair: -pair[0])
    return [paper for _, paper in ranked[:MAX_PAPERS]]


class ProjectSearch:
    """Pin the workspace, project and latest checkpoint across a modal search session."""

    def __init__(self, base, relative, project):
        self.base = Path(base)
        self.relative = relative
        self.project_hash = P.sha(project)
        self.workspace_id = run_spec.workspace_identity(base)
        # Adding a checked reference should not hide the search it came from.
        self.key = P.sha([relative, project["project_id"], project["question"]])
        self.path = f".labs-search/{self.key}.json"
        self._check()
        self._snapshot = self._read()

    def _check(self):
        if (run_spec.workspace_identity(self.base) != self.workspace_id
                or P.sha(P.load_project(self.base, self.relative)) != self.project_hash):
            raise ValueError("Project or workspace changed. Reopen the saved project before searching.")

    def _read(self):
        path = P.unlinked(self.base, self.path)
        return P.read_bytes(path) if path.exists() else None

    def load(self):
        self._check()
        if self._snapshot is None:
            return None
        try:
            envelope = P.json_bytes(self._snapshot)
            state = envelope["state"]
            if (envelope["sha256"] != P.sha(state) or state["key"] != self.key
                    or not self.workspace_id or state["workspace_id"] != self.workspace_id
                    or state["schema"] != 1 or len(state["papers"]) > MAX_PAPERS):
                raise ValueError
            saved = plan(state["queries"], state["providers"])
            if (list(saved.queries) != state["queries"] or list(saved.providers) != state["providers"]
                    or type(state["elapsed"]) not in (float, int) or not 0 <= state["elapsed"] < 1e9
                    or state["status"] not in ("running", "stopped", "complete", "partial", "failed", "time_limit")
                    or not isinstance(state["steps"], list) or len(state["steps"]) > len(saved.tasks)):
                raise ValueError
            for step, (query, provider) in zip(state["steps"], saved.tasks):
                if (step["provider"] != provider or step["query"] != query
                        or step["status"] not in ("pending", "ok", "failed")):
                    raise ValueError
            state["papers"] = [_clean(row) for row in state["papers"]]
            return state
        except (TypeError, KeyError, ValueError, AttributeError, RecursionError) as exc:
            raise ValueError("Search history is invalid. Check the local search file before continuing.") from exc

    def _save(self, state):
        data = P.canonical({"state": state, "sha256": P.sha(state)})
        with WS.metadata_update(self.base):
            self._check()
            if self._read() != self._snapshot:
                raise ValueError("Search history changed. Reopen the search to load the latest results.")
            WS.atomic_write(P.unlinked(self.base, self.path), data, base=self.base)
            self._snapshot = data

    def run(self, approved: Plan, *, stopped=lambda: False, progress=lambda message: None, fresh=False):
        if approved != plan(approved.queries, approved.providers):
            raise ValueError("Review the exact search plan before running.")
        self._check()
        state = None if fresh else self.load()
        if state:
            if approved != plan(state["queries"], state["providers"]):
                raise ValueError("Queries or recipients changed. Approve a new search.")
            if state["status"] not in ("running", "stopped"):
                return state
        else:
            # Preview is read-only. Establish the same identity used for material
            # validation on the first approved run, before reserving any step.
            self.workspace_id = run_spec.initialize_workspace_identity(self.base)
            state = dict(schema=1, key=self.key, workspace_id=self.workspace_id,
                         queries=list(approved.queries), providers=list(approved.providers),
                         steps=[], papers=[], status="running", elapsed=0.0)
        start = time.monotonic()
        elapsed = state["elapsed"]
        tasks = approved.tasks
        steps = state["steps"]
        for query, provider in tasks[len(steps):]:
            state["elapsed"] = elapsed + time.monotonic() - start
            if stopped() or elapsed + time.monotonic() - start >= MAX_SECONDS:
                break
            # A crash after reservation leaves an unknown outcome. Resume skips it.
            step = dict(provider=provider, query=query, status="pending")
            state["status"] = "running"
            progress(f"Searching {provider} · {len(steps) + 1}/{len(tasks)} · {query}")
            if stopped():
                break
            steps.append(step)
            self._save(state)
            try:
                rows = self._fetch(query, provider, stopped, start + MAX_SECONDS - elapsed)
                state["papers"] = _rank(approved.queries, state["papers"], rows)
                step.update(status="ok", received=len(rows), at=datetime.now(timezone.utc).isoformat(),
                            ids=[row["id"] for row in rows if isinstance(row, dict)
                                 and isinstance(row.get("id"), str) and len(row["id"]) <= 512])
            except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, IndexError):
                # No raw exception text: a provider error may contain the query or proxy details.
                step["status"] = "failed"
            state["elapsed"] = elapsed + time.monotonic() - start
            self._save(state)
            if len(state["papers"]) == MAX_PAPERS and len(steps) % len(approved.providers) == 0:
                break
        if stopped():
            state["status"] = "stopped"
        elif state["elapsed"] >= MAX_SECONDS:
            state["status"] = "time_limit"
        elif any(step["status"] != "ok" for step in steps):
            state["status"] = "partial" if state["papers"] else "failed"
        else:
            state["status"] = "complete"
        self._save(state)
        return state

    def _fetch(self, query, provider, stopped, deadline):
        return fetch_index(query, provider, stopped, deadline, self._check)

    def reference_file(self, selected):
        """Export only checked bibliographic records. No project edits or grants here."""
        state = self.load()
        if not state or not selected or any(row not in state["papers"] for row in selected):
            raise ValueError("Choose papers from the current results.")
        data = P.canonical({"schema": 1, "sources": selected})
        with WS.metadata_update(self.base):
            self._check()
            if self._read() != self._snapshot:
                raise ValueError("Search history changed. Reopen the search.")
            path = P.unlinked(self.base, f"notes/imports/papers-{P.sha(data)[:20]}.json")
            if path.exists():
                if P.read_bytes(path) != data:
                    raise ValueError("The reference file already exists with different contents.")
            else:
                WS.atomic_write(path, data, base=self.base)
        return path


def fetch_index(query, provider, stopped, deadline, check):
    """One bounded metadata GET shared by saved projects and the 13-step workflow."""
    from .config import ARXIV_API
    endpoint = ARXIV_API if provider == "arXiv" else _ENDPOINTS[provider]

    def get(url, **kwargs):
        check()
        remaining = deadline - time.monotonic()
        if url != endpoint or stopped() or remaining <= 0:
            raise ValueError("Search stopped.")
        kwargs["timeout"] = (min(4, remaining), min(10, remaining))
        try:
            with requests.get(url, allow_redirects=False, stream=True, **kwargs) as reply:
                if reply.status_code != 200:
                    raise ValueError("Index unavailable.")
                data = bytearray()
                for chunk in reply.iter_content(65536):
                    if len(data) + len(chunk) > 2_000_000 or stopped() or time.monotonic() >= deadline:
                        raise ValueError("Search response limit reached.")
                    data.extend(chunk)
                result = requests.Response()
                result.status_code = 200
                result._content = bytes(data)
                return result
        except requests.RequestException as exc:
            # Disable the feed adapter's transparent retry. One reserved step = at most one GET.
            raise ValueError("Index unavailable.") from exc

    if provider == "arXiv":
        return services._arxiv_query(f"all:{query}", 10, "relevance", http_get=get)
    if provider == "OpenAlex":
        return services.fetch_openalex_hot(query, year_from=1900, per_page=10, http_get=get)
    return services.fetch_crossref(query, limit=10, http_get=get)
