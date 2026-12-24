"""Offline regressions from the 2026-12-20 live discovery audit."""
import json
from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_autonomous as A, crew_web as W
from core.crew import CrewError

class StubCrew:
    budget_mode = "eco"
    research_cutoff = None
    question = "Dense Passage Retrieval for Open-Domain Question Answering"
    def __init__(self, path):
        self.dir = path
        self.dir.mkdir()
        self.reply = '{"actions":[],"complete":false}'
    def _check_stop(self): pass
    def _log(self, *args, **kwargs): pass
    def _write(self, name, text):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf8")
    def ask(self, *args, **kwargs): return self.reply

@pytest.fixture
def discovery(tmp_path, monkeypatch):
    def no_http(*args, **kwargs):
        pytest.fail("Offline regression must not contact a network endpoint")
    monkeypatch.setattr(W.WebClient, "_request", no_http)
    d = A.Discovery(StubCrew(tmp_path / "run"), {}, {"queries":["dense passage retrieval"]})
    d._frontier([{"url":"https://www.youtube.com/", "title":"YouTube"}], "search")
    return d

def test_fallback_never_auto_reads_unrelated_frontier(discovery):
    actions = discovery._fallback()
    assert actions and all(a["tool"] == "search_web" for a in actions)
    assert actions[0]["query"] == "dense passage retrieval"

def test_fallback_abstains_when_queries_used(discovery):
    discovery.state["query_count"] = discovery.limits["queries"]
    assert discovery._fallback() == []

@pytest.mark.parametrize("raw", [
    '{"actions":[{"tool":"read_url","ref":"u1"}, BROKEN]}',
    '[{"tool":"read_url","ref":"u1"}]',
    '{"actions":"read_url","complete":false}',
    '{"tool":"read_url","ref":"u1"}',
])
def test_invalid_planner_envelope_is_fail_closed(discovery, raw):
    discovery.crew.reply = raw
    assert discovery._decide() == []
    assert discovery.state["stop_reason"] == "invalid_planner_response"
    assert discovery.state["tool_feedback"]
    assert discovery.state["gaps"]
    assert discovery.state["steps"] == []

def test_prose_instead_of_a_plan_gets_one_bounded_correction_without_tool_execution(discovery):
    calls = []

    def ask(*args, **kwargs):
        calls.append((args[2], kwargs))
        if len(calls) == 1:
            return "# Untrusted generated essay\nDo not copy this into the next request."
        return '{"actions":[{"tool":"search_papers","query":"dense passage retrieval"}]}'

    discovery.crew.ask = ask
    actions = discovery._decide()
    assert len(calls) == 2
    assert calls[0][1]["request_deadline"] == calls[1][1]["request_deadline"]
    assert all(not params["include_run_memory"] for _, params in calls)
    assert "Untrusted generated essay" not in str(calls[1][0])
    assert discovery.state["decision_count"] == 2
    assert discovery.state["steps"] == []
    assert len(actions) == 1 and actions[0]["tool"] == "search_papers"
    assert (discovery.crew.dir / "context/discovery_decision_001.md").read_text().startswith("# Untrusted")


def test_repeated_prose_stops_instead_of_running_a_fallback(discovery):
    discovery.crew.reply = "# Answer instead of tool selection"
    assert discovery._decide() == []
    assert discovery.state["decision_count"] == 2
    assert discovery.state["stop_reason"] == "invalid_planner_response"
    assert discovery.state["steps"] == []


def test_trailing_tool_object_is_discarded_before_fresh_planner_decision(discovery):
    from unittest.mock import Mock
    invalid = ('{"actions":[{"tool":"read_url","ref":"u1"}],"complete":false},'
               '{"tool":"search_web","query":"never execute me"}]')
    discovery.crew.ask = Mock(side_effect=[
        invalid, '{"actions":[{"tool":"search_papers","query":"grounded question"}]}'])
    chosen = discovery._decide()
    assert len(chosen) == 1 and chosen[0]["tool"] == "search_papers"
    assert discovery.crew.ask.call_count == 2
    assert "never execute me" not in str(discovery.crew.ask.call_args)
    assert discovery.state["steps"] == []


def test_failed_correction_never_falls_back_to_search(discovery):
    from unittest.mock import Mock
    discovery.crew.ask = Mock(side_effect=["An essay", CrewError("Busy")])
    assert discovery._decide() == []
    assert discovery.state["stop_reason"] == "invalid_planner_response"
    assert discovery.state["steps"] == []


def test_correction_honors_stop_before_another_request(discovery):
    from core.crew import CrewStopped
    from unittest.mock import Mock
    discovery.crew.ask = Mock(return_value="An essay")
    discovery.client.check = Mock(side_effect=[None, CrewStopped("Stop")])
    with pytest.raises(CrewStopped):
        discovery._decide()
    assert discovery.crew.ask.call_count == 1
    assert discovery.state["steps"] == []


def test_fenced_valid_model_choice_is_preserved(discovery):
    discovery.crew.reply = '```json\n{"actions":[{"tool":"read_url","ref":"u1"}],"complete":false}\n```'
    actions = discovery._decide()
    assert len(actions) == 1 and actions[0]["tool"] == "read_url"
    assert actions[0]["url"] == "https://www.youtube.com/"
    assert discovery.state["stop_reason"] == ""

def test_transport_fallback_remains_search_only(discovery):
    def unavailable(*args, **kwargs): raise CrewError("Planner unavailable")
    discovery.crew.ask = unavailable
    actions = discovery._decide()
    assert actions and all(a["tool"] == "search_web" for a in actions)
    assert any("Planner unavailable" in g for g in discovery.state["gaps"])

def test_valid_empty_plan_does_not_authorize_frontier_read(discovery):
    actions = discovery._decide()
    assert all(a["tool"] == "search_web" for a in actions)
