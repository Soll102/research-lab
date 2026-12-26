"""Bounded public metadata lookup for Workflow step 03."""
from __future__ import annotations

import re
import time
from xml.etree.ElementTree import ParseError

from . import idea_search
from .llm_router import RouterCancelled


class LiteratureSearch:
    def __init__(self, idea, stopped, check=lambda: None):
        self._idea = idea
        self._stopped = stopped
        self._check = check
        self.planned = idea_search.suggest_queries(idea)[:2]
        self.queries = []

    def __call__(self, idea, limit):
        if idea != self._idea:
            raise ValueError("Review the updated search first.")
        self.queries.clear()
        deadline = time.monotonic() + idea_search.MAX_SECONDS
        results, titles, dois = [], set(), set()

        def check():
            self._check()
            if self._stopped():
                raise RouterCancelled("Literature search stopped.")
            if time.monotonic() >= deadline:
                raise TimeoutError("Literature search timed out.")

        for query in self.planned:
            self.queries.append(query)
            for provider in (*idea_search.PROVIDERS, "arXiv"):
                if provider == "arXiv" and results:
                    break
                check()
                try:
                    rows = idea_search.fetch_index(query, provider, self._stopped, deadline, check)
                    ranked = idea_search._rank(self.planned, [], rows, allow_arxiv=True)
                except (ValueError, KeyError, TypeError, AttributeError, IndexError, ParseError):
                    continue
                for paper in ranked:
                    title = " ".join(re.findall(r"\w+", paper["title"].casefold()))
                    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "",
                                 (paper.get("doi") or "").strip().casefold())
                    duplicate = title in titles or (doi and doi in dois)
                    titles.add(title)
                    if doi:
                        dois.add(doi)
                    if not duplicate:
                        results.append(paper)
            check()
            if len(results) >= limit:
                break
        return results[:limit]
