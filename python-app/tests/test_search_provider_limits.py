"""Offline regressions for bounded provider retrieval found in live tool smoke."""
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_autonomous as A, crew_web as W, services as S


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, 'connect',
                        lambda *a, **k: pytest.fail('Unexpected external request'))


def test_semantic_discovery_uses_limited_search_without_expanding_payload(tmp_path, monkeypatch):
    calls = []

    def request(client, url, max_bytes):
        parts, params = urlsplit(url), parse_qs(urlsplit(url).query)
        calls.append((parts.path, params, max_bytes))
        client.requests += 1
        if parts.path.endswith('/bulk'):
            # The real bulk API ignores limit and can exceed the 2 MB collector
            # bound even when the caller asks for just three papers.
            return W.Response(url, 200, {}, b'x' * max_bytes, truncated=True)
        assert parts.path.endswith('/paper/search')
        assert params['limit'] == ['3'] and 'sort' not in params
        records = [dict(paperId=str(i), title=f'Retrieval study {i}',
                        abstract='An observed abstract about retrieval. ' * 25,
                        url=f'https://www.semanticscholar.org/paper/{i}',
                        year=2025, citationCount=count)
                   for i, count in enumerate([2, 20, 7])]
        return W.Response(url, 200, {'content-type': 'application/json'},
                          json.dumps({'data': records}).encode())

    def write(relative, text):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf8')

    monkeypatch.setattr(W.WebClient, '_request', request)
    monkeypatch.setattr(S.config, 'SEMANTIC_SCHOLAR_API',
                        'https://api.semanticscholar.org/graph/v1/paper/search/bulk')
    crew = SimpleNamespace(dir=tmp_path, question='retrieval evidence',
        budget_mode='eco', _check_stop=lambda: None, _log=lambda *a, **k: None, _write=write)
    discovery = A.Discovery(crew, {}, {})
    view = discovery.call_tool({'tool': 'search_papers', 'query': 'retrieval', 'sources': ['semantic']})
    assert view['total'] == 3 and not view['errors']
    assert discovery.state['http_requests'] == 1
    assert len(calls) == 1 and calls[0][2] == W.MAX_RESPONSE_BYTES
    assert [source['citations'] for source in discovery.state['sources']] == [20, 7, 2]
    assert all((tmp_path / source['snapshot']).is_file() for source in discovery.state['sources'])


@pytest.mark.parametrize('requested,expected', [(1, 1), (200, 50), (-4, 1)])
def test_semantic_relevance_request_keeps_limit_and_year_bounds(requested, expected):
    calls = []

    def transport(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {'data': []})

    assert S.fetch_semantic_scholar_hot('retrieval', 2020, requested,
        year_to=2025, http_get=transport) == []
    endpoint, kwargs = calls[0]
    assert endpoint.endswith('/paper/search')
    assert kwargs['params']['limit'] == expected
    assert kwargs['params']['year'] == '2020-2025'
    assert 'abstract' in kwargs['params']['fields'].split(',')
    assert len(calls) == 1


def test_requests_style_public_provider_403_is_reported_as_blocked():
    result = {'sources': [], 'errors': [
        'doaj: 403 Client Error: Forbidden for url: https://doaj.org/api/search/articles/retrieval']}
    assert A._search_status(result) == 'blocked_or_challenged'
