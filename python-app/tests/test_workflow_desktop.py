"""Offline regression coverage for the Workflow page and its two approval gates."""
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from core.workflow_v1 import STEP_ORDER, StepStatus, can_enter_step, new_workflow
from core.workflow_store import WorkflowStore
from core.workflow_engine import ResearchFlowEngine
from core.llm_router import LLMRouter
from test_workflow_engine import _make_full_mock_transport

IDEA, NOVELTY, LITERATURE, GAP, METHOD, DESIGN, PLAN, RESULTS, STATS, DRAFT, REVIEW, SIGN, EXPORT = STEP_ORDER


def papers(*args):
    return [{"id": "one", "title": "Sparse Attention Benchmark 2025"}]


@pytest.fixture
def plan(tmp_path):
    transport, _ = _make_full_mock_transport()
    engine = ResearchFlowEngine(router=LLMRouter(transport=transport), search_fn=papers,
                                store=WorkflowStore(tmp_path / "db"))
    state = new_workflow(run_id="test", workspace_id="default", title="One")
    return engine, engine.run_until_pause(engine.submit_idea(state, idea_text="Sparse attention"))


def test_reject_reopens_method_and_keeps_discovery(plan):
    engine, state = plan
    rejected = engine.approve_gate(state, PLAN, approved=False, note="Add control")
    assert rejected.current_step == METHOD
    assert all(rejected.steps[k] == state.steps[k] for k in STEP_ORDER[:4])
    assert not can_enter_step(rejected, RESULTS)[0]
    assert rejected.steps[DESIGN].status == StepStatus.STALE


def test_gate_checks_contents_and_not_just_cached_digest(plan):
    engine, state = plan
    state = engine.approve_gate(state, PLAN, approved=True)
    state.steps[GAP].payload["primary_gap"] = "Changed"
    assert not can_enter_step(state, RESULTS)[0]


def test_screening_numbers_come_from_candidates(plan):
    _, state = plan
    data = state.steps[LITERATURE].payload
    assert data["total_found"] == len(data["papers"]) == 1
    assert data["excluded_reasons"] == {}


def test_search_deduplicates_with_real_metadata_adapters(monkeypatch):
    from core.workflow_search import LiteratureSearch
    from test_idea_search import response
    from unittest.mock import Mock
    import requests

    send = Mock(side_effect=response)
    monkeypatch.setattr(requests, "get", send)
    search = LiteratureSearch("urban tree canopy", lambda: False)
    result = search("urban tree canopy", 10)
    assert len(result) == len({row["title"] for row in result}) == 2
    assert send.call_count == 4


def test_arxiv_fallback_bounded_and_cancellable(monkeypatch):
    from core.workflow_search import LiteratureSearch
    from core.llm_router import RouterCancelled
    import requests

    calls = []
    def response(url, **kwargs):
        calls.append(url)
        r = requests.Response()
        r.status_code = 200
        r._content_consumed = True
        r._content = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                      b'<id>https://arxiv.org/abs/2301.12345</id><title>Tree canopy</title>'
                      b'</entry></feed>') if 'arxiv' in url else b'{}'
        return r

    monkeypatch.setattr(requests, "get", response)
    monkeypatch.setattr("core.services._polite_arxiv", lambda: None)
    search = LiteratureSearch("tree canopy", lambda: False)
    assert search("tree canopy", 10)[0]["source"] == "arXiv"
    assert 3 <= len(calls) <= 6
    calls.clear()
    with pytest.raises(RouterCancelled):
        LiteratureSearch("tree canopy", lambda: bool(calls))("tree canopy", 10)
    assert len(calls) == 1
