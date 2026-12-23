"""Offline corpus retrieval and resource matching shared by research workflows."""
from __future__ import annotations

import copy
import re


def frozen_search(sources):
    """Keyword retrieval over the frozen corpus, with stable ordering and distractors."""
    def search(query, per_source=6, year_from=1900):
        words = set(re.findall(r"[a-z]{3,}", query.lower())) - {"the", "and", "for", "with", "methods", "research"}
        ranked = []
        for s in sources.values():
            tokens = set(re.findall(r"[a-z]{3,}", (s["title"] + " " + s["abstract"]).lower()))
            overlap = len(words & tokens)
            if overlap and int(s["published"][:4]) >= year_from:
                ranked.append((overlap, s))
        ranked.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
        return [copy.deepcopy(s) for _, s in ranked[:per_source]], []
    return search



def resource_match(left_usage: dict, right_usage: dict) -> dict:
    def valid(u):
        return (isinstance(u, dict) and u.get('usage_complete') is True and u.get('over_budget') is False
                and type(u.get('max_tokens')) is int and u['max_tokens'] > 0
                and type(u.get('actual_tokens')) is int and 0 <= u['actual_tokens'] <= u['max_tokens'])
    known = valid(left_usage) and valid(right_usage)
    caps = known and left_usage['max_tokens'] == right_usage['max_tokens']
    positive = known and min(left_usage['actual_tokens'], right_usage['actual_tokens']) > 0
    difference = (abs(left_usage['actual_tokens'] - right_usage['actual_tokens']) /
                  max(left_usage['actual_tokens'], right_usage['actual_tokens'])) if positive else None
    return {'equal_production_token_budget': bool(caps),
            'actual_token_matched': bool(positive and difference <= .05),
            'actual_relative_difference': difference,
            'usage_complete': bool(known), 'actual_match_tolerance': .05}
