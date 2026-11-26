"""Verifier retry deadlines, cache bindings and complete response contracts."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_verifier as V, budget as B, services, storage
from core.crew import Crew, CrewError


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    model = "nvidia/nemotron-3.5-super-vl:free"
    monkeypatch.setitem(B.ROLE_MODELS, "verifier", [model])
    c = Crew("A question", "test-key", workspace_base=tmp_path, out_dir=tmp_path / "run",
             long_run=True, max_requests=8, power_step_timeout=60)
    return c


def verdict(i=0):
    return {"claim_index": i, "verdict": "CONTRADICTS", "reason": "The source conflicts", "confidence": .9}


def test_timeout_retries_once_without_resetting_step_deadline(crew, monkeypatch):
    deadlines = []
    def transport(*a, **kw):
        deadlines.append(kw["deadline"])
        if len(deadlines) == 1:
            raise services.RequestDeadlineExceeded("Timeout")
        return json.dumps({"verifications": [verdict()]})
    monkeypatch.setattr(services, "chat_complete", transport)
    raw = crew.ask("verifier", "verifier", [{"role": "user", "content": "Q"}], want_tokens=2000)
    assert len(deadlines) == 2 and 0 < deadlines[1] - deadlines[0] <= 30.1
    assert crew.calls == 2 and json.loads(raw)["verifications"][0]["verdict"] == "CONTRADICTS"


def test_repeated_timeout_retains_root_cause_and_stops(crew, monkeypatch):
    calls = []
    def transport(*a, **kw):
        calls.append(kw)
        raise services.RequestDeadlineExceeded("Timeout test")
    monkeypatch.setattr(services, "chat_complete", transport)
    with pytest.raises(CrewError, match="Last failure: Model timeout"):
        crew.ask("verifier", "verifier", [{"role": "user", "content": "Q"}], want_tokens=2000)
    assert len(calls) == 2


def test_completed_batches_are_reused_and_changed_sources_are_not(crew):
    literature = "A claim [1]."
    papers = [{"title": "A", "abstract": "Original source"}]
    calls = []
    crew.ask = lambda *a, **kw: calls.append(kw) or json.dumps({"verifications": [verdict()]})
    assert V.verify_all_claims(literature, papers, crew)["contradicted"]
    assert V.verify_all_claims(literature, papers, crew)["contradicted"]
    assert len(calls) == 1
    papers[0]["abstract"] = "Changed source"
    V.verify_all_claims(literature, papers, crew)
    assert len(calls) == 2


@pytest.mark.parametrize("rows", [[verdict(), verdict()], [], [{**verdict(), "confidence": float("nan")}],
                                  [{**verdict(), "claim_index": True}], [{**verdict(), "reason": ""}]])
def test_invalid_verification_cannot_be_cached_as_complete(rows):
    with pytest.raises(ValueError):
        V.validate_batch(json.dumps({"verifications": rows}), 1)
