"""Offline long-run regression tests: no paid requests, no generated code execution."""
import json
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_context as CC, crew_deep as D
from core import atomic_io as AIO, crew_graph as G, crew_state as CS, services, storage, workspace as WS
from core.crew import Crew, CrewError, CrewStopped


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services, "_NO_DISABLE_REASONING", set(services._NO_DISABLE_REASONING))
    monkeypatch.setattr(Crew, "_nap", lambda *a: None)
    # Fail closed if a test accidentally reaches a real transport.
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))


def make(tmp_path, **kw):
    return Crew("Long research question", "test-key-not-saved", workspace_base=tmp_path,
                out_dir=tmp_path / "runs" / "run-test", **kw)


def test_workspace_jail_and_atomic_write(tmp_path):
    for name in ("../escape.md", "/escape.md", "C:/escape.md", "C:escape.md", "x.txt:stream"):
        with pytest.raises(PermissionError):
            WS.write_text(name, "x", base=tmp_path)
    p = WS.write_text("notes/test.md", "first", base=tmp_path)
    with pytest.raises(FileExistsError):
        WS.write_text("notes/test.md", "second", base=tmp_path, overwrite=False)
    assert p.read_text() == "first"
    WS.write_text("notes/test.md", "second", base=tmp_path)
    assert p.read_text() == "second"
    assert not list(p.parent.glob(".ws-*"))
    with pytest.raises(ValueError):
        WS.write_text("notes/x.md", "x" * (WS.MAX_WRITE_BYTES + 1), base=tmp_path)


def test_failed_replace_preserves_previous_checkpoint(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True)
    c._write("context/checkpoint.json", "previous")
    monkeypatch.setattr(AIO.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk error")))
    with pytest.raises(OSError):
        c._write("context/checkpoint.json", "new")
    assert (c.dir / "context/checkpoint.json").read_text() == "previous"
    assert not list((c.dir / "context").glob(".ws-*"))


def test_missing_configured_workspace_does_not_redirect(tmp_path):
    storage.set_setting("workspace_root", str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError):
        WS.active_base()


def test_fit_context_pins_system_and_both_ends(monkeypatch):
    monkeypatch.setitem(B.FREE_MODELS, "tiny", B.ModelInfo("tiny", "tiny", 4096, 2048))
    system = {"role": "system", "content": "DO NOT INVENT EVIDENCE"}
    msgs = [system, {"role": "user", "content": "HEAD " + "x" * 20000 + " TAIL"}]
    fitted = B.fit_context(msgs, "tiny", reserve=1000)
    assert fitted[0] == system
    assert "HEAD" in fitted[1]["content"] and "TAIL" in fitted[1]["content"]
    assert B.estimate_prompt_tokens(fitted) + 1000 <= 4096
    assert len(msgs[1]["content"]) > 20000
    with pytest.raises(ValueError):
        B.fit_context([system], "tiny", reserve=4096)


def test_retrieval_finds_middle_and_reports_coverage():
    record = {"literature": "background " * 1500 + "UNIQUE middle catalyst mechanism " * 20 + "ending " * 2000,
              "constraints": "Never claim measured results without running the experiment."}
    text, coverage = CC.select_context(record, "unique catalyst mechanism", 4000)
    assert "UNIQUE middle catalyst" in text
    assert "Never claim measured results" in text
    assert len(text) <= 4000
    assert coverage["bounded"] and coverage["source_count"] == 2
    assert any(x["start"] > 0 for x in coverage["excerpts"])


def test_continuity_keeps_every_section():
    parts = [f"## Section{i}\n" + f"concept{i} " * 1500 + f" [1] end{i}" for i in range(9)]
    text = CC.continuity(parts)
    for i in range(9):
        assert f"Section{i}" in text and f"end{i}" in text


def test_every_http_retry_is_charged(tmp_path, monkeypatch):
    c = make(tmp_path, max_requests=2)
    hits = []
    def busy(*a, **kw):
        hits.append(True)
        raise RuntimeError("429 overloaded")
    monkeypatch.setattr(services, "chat_complete", busy)
    with pytest.raises(B.BudgetExhausted):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "hi"}])
    assert len(hits) == c.calls == c.requests == B.BUDGET.day_used == 2


def test_mandatory_reasoning_retry_obeys_cap(tmp_path, monkeypatch):
    c = make(tmp_path, max_requests=1)
    hits = []
    class Response:
        status_code = 400
        text = "mandatory reasoning"
    monkeypatch.setattr(services, "_post", lambda *a, **k: hits.append(1) or Response())
    monkeypatch.setattr(services, "_mandatory_reasoning", lambda *a: True)
    with pytest.raises(B.BudgetExhausted):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "hi"}])
    assert len(hits) == c.calls == 1


def test_quota_wait_is_cancellable():
    b = B.Budget(clock=lambda: 0, sleep=lambda _: pytest.fail("Should stop before sleep"))
    b._recent.extend([0] * 18)
    with pytest.raises(CrewStopped):
        b.wait_slot("crew", "m", "s", should_stop=lambda: True)
    assert b.day_used == 0


def test_utc_rollover_discards_stale_server_count(monkeypatch):
    b = B.Budget()
    b._server_used = 1000
    monkeypatch.setattr(B, "utc_date", lambda: "2099-01-02")
    assert b.remaining("crew") == b.crew_cap


def test_long_run_skips_small_model_without_truncating(tmp_path, monkeypatch):
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["small", "big"])
    monkeypatch.setitem(B.FREE_MODELS, "small", B.ModelInfo("small", "small", 1000, 800))
    monkeypatch.setitem(B.FREE_MODELS, "big", B.ModelInfo("big", "big", 20000, 8000))
    c = make(tmp_path, long_run=True)
    seen = []
    def reply(msgs, key, model, **kw):
        seen.append((model, msgs, kw["max_tokens"]))
        return "complete"
    monkeypatch.setattr(services, "chat_complete", reply)
    msgs = [{"role": "system", "content": "rules"}, {"role": "user", "content": "x" * 20000}]
    assert c.ask("writer", "bao-cao", msgs, want_tokens=2000) == "complete"
    assert seen[0][0] == "big" and seen[0][1][-1] == msgs[-1]
    assert seen[0][1][0]["content"].startswith("rules")
    assert "LABS LANGUAGE POLICY" in seen[0][1][0]["content"]
    assert seen[0][2] + B.estimate_prompt_tokens(msgs) < 20000
    assert c.calls == 1


def test_unfittable_long_prompt_does_not_spend_quota(tmp_path, monkeypatch):
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["small"])
    monkeypatch.setitem(B.FREE_MODELS, "small", B.ModelInfo("small", "small", 1000, 800))
    c = make(tmp_path, long_run=True)
    with pytest.raises(CrewError, match="No remaining model"):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "hello"}])
    assert c.calls == B.BUDGET.day_used == 0


def test_truncated_long_reply_not_accepted(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True)
    def cut(*a, **kw):
        kw["stats"].update(finish="length", usage={})
        return "partial paragraph"
    monkeypatch.setattr(services, "chat_complete", cut)
    with pytest.raises(CrewError, match="truncated"):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "hi"}], max_try=1)
    assert c.calls == 2
    assert list((c.dir / "context").glob("truncated-*.md"))


def test_snapshot_resume_keeps_data_and_not_permission(tmp_path):
    WS.write_text("data/input.csv", "x,y\n1,2", base=tmp_path)
    c = make(tmp_path, long_run=True, allow_run=True, workspace_files=["data/input.csv"])
    c._prepare_workspace_inputs()
    c.proposal = "must keep this"
    CS.checkpoint(c, {"roadmap": {"constraints": ["CPU only"]}}, completed_layer=2, phase="layers")
    c.calls = 7
    CS.save_usage(c)
    restored = CS.resume(c.dir, "new-key", max_requests=9)
    assert not restored.allow_run
    assert restored.proposal == c.proposal and restored.local_inputs == c.local_inputs
    assert restored.calls == 7 and restored.requests == 0 and restored.max_requests == 9
    assert restored._resume_checkpoint["progress"]["completed_layer"] == 2
    assert "test-key-not-saved" not in (c.dir / "context/checkpoint.json").read_text()
    WS.write_text("data/input.csv", "changed original", base=tmp_path)
    CS.resume(c.dir, "new-key")  # original changing does not change the frozen snapshot
    c._write(c.local_inputs[0]["snapshot"], "tampered snapshot")
    with pytest.raises(ValueError, match="snapshot changed"):
        CS.resume(c.dir, "new-key")


def test_old_or_completed_checkpoints_refused(tmp_path):
    c = make(tmp_path, long_run=True)
    c._write("context/checkpoint.json", '{"completed_layer":1}')
    with pytest.raises(ValueError, match="older research workflow"):
        CS.resume(c.dir, "key")
    CS.checkpoint(c, {}, phase="complete")
    with pytest.raises(ValueError, match="no resumable"):
        CS.resume(c.dir, "key")


def test_graph_resume_skips_completed_layer(tmp_path, monkeypatch):
    calls = []
    fail = [True]
    def first(c, ctx):
        calls.append("first")
        c.proposal = "preserved plan"
        return {"first": True}
    def second(c, ctx):
        calls.append("second")
        assert c.proposal == "preserved plan" and ctx["first"]
        if fail[0]:
            raise CrewStopped("test interruption")
        return {"verdict": "Accept"}
    nodes = [G.Node("one", "one", "one", [], first), G.Node("two", "two", "two", ["one"], second)]
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: nodes)
    c = make(tmp_path, long_run=True)
    assert c.run()["status"] == "stopped"
    fail[0] = False
    restored = CS.resume(c.dir, "key")
    assert restored.run()["status"] == "needs_review"
    assert calls == ["first", "second", "second"]
    assert CS.read_json(c.dir, "context/checkpoint.json")["status"] == "needs_review"


def test_pending_gate_is_reasked_without_repeating_layer(tmp_path, monkeypatch):
    hits = []
    node = G.Node("literature", "lit", "lit", [], lambda c, ctx: hits.append(1) or {})
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [node])
    c = make(tmp_path, long_run=True, gate=lambda *a: False)
    assert c.run()["status"] == "rejected"
    gate_hits = []
    r = CS.resume(c.dir, "key", gate=lambda *a: gate_hits.append(a[0]) or True)
    assert r.run()["status"] == "needs_review"
    assert hits == [1] and "literature" in gate_hits


def fake_writer(c, fail_at=None):
    seen = []
    def reply(role, stage, msgs, want_tokens=0, **kw):
        seen.append(msgs)
        if fail_at and len(seen) == fail_at:
            raise CrewStopped("test writing interruption")
        if "Return JSON only" in msgs[0]["content"]:
            return json.dumps({"title": "Research", "thesis": "Use retrieved evidence"})
        title = re.search(r"Start with '## ([^']+)'", msgs[0]["content"]).group(1)
        words = int(re.search(r"Target (\d+) words", msgs[0]["content"]).group(1))
        goal = re.search(r"\[SECTION GOAL\]\n([^\n]+)", msgs[1]["content"]).group(1)
        return "## " + title + "\n\n" + title + ": " + goal + ". " + "evidence " * words + "[1]"
    c.ask = reply
    return seen


def test_partial_article_resumes_without_repeating_requests(tmp_path):
    c = make(tmp_path, long_run=True, article_words=3000, section_words=400)
    c.papers = [{"title": "Real source", "abstract": "evidence", "url": "https://example.test/p"}]
    fake_writer(c, fail_at=4)
    with pytest.raises(CrewStopped):
        D.write(c)
    state = CS.read_json(c.dir, "context/writing_checkpoint.json")
    assert len(state["parts"]) == 2
    assert (c.dir / "08_draft.md").is_file()
    before = {p.name: p.read_text() for p in c.dir.glob("08b_*_part_*.md")}
    seen = fake_writer(c)
    text = D.write(c)
    after = CS.read_json(c.dir, "context/writing_checkpoint.json")
    assert len(seen) == len(after["parts"]) - 2  # no outline or finished part calls
    assert after["status"] == "complete"
    for name, original in before.items():
        assert (c.dir / name).read_text() == original
    assert text.count("## Abstract") == 1 and "[1] Real source." in text
    assert len(re.findall(r"\w+", text)) >= 2700
    # Identical complete draft costs zero new requests.
    seen.clear()
    assert D.write(c) == text and not seen


def test_revision_does_not_reuse_previous_version(tmp_path):
    c = make(tmp_path, long_run=True, article_words=3000)
    fake_writer(c)
    D.write(c)
    first = CS.read_json(c.dir, "context/writing_checkpoint.json")["fingerprint"]
    c.reviewer_feedback = "Add limitations of the local dataset."
    seen = fake_writer(c)
    D.write(c)
    second = CS.read_json(c.dir, "context/writing_checkpoint.json")["fingerprint"]
    assert first != second and seen
    assert (c.dir / f"context/drafts/{first}/checkpoint.json").exists()


def test_changed_part_not_silently_overwritten(tmp_path):
    c = make(tmp_path, long_run=True, article_words=3000)
    fake_writer(c)
    D.write(c)
    manifest = CS.read_json(c.dir, "context/writing_checkpoint.json")
    name = next(iter(manifest["parts"]))
    c._write(f"context/drafts/{manifest['fingerprint']}/{name}", "user edits")
    with pytest.raises(CrewError, match="part changed"):
        D.write(c)


def test_gate_wait_can_be_stopped():
    from core.workers import CrewWorker
    flag = {"stop": False}
    worker = CrewWorker("question", "key", flag, gates_enabled=True)
    worker.gate.connect(lambda _: flag.update(stop=True))
    with pytest.raises(CrewStopped, match="approval gate"):
        worker._gate_cb("literature", {})


def test_triage_shares_the_run_cap(tmp_path, monkeypatch):
    from core.crew import mercury_triage, TRIAGE_MODEL
    c = make(tmp_path, max_requests=1)
    seen = []
    monkeypatch.setattr(services, "decide_call", lambda *a, **k: seen.append(1) or {"answers": {}})
    papers = [{"title": f"p{i}", "id": str(i)} for i in range(3)]
    with pytest.raises(B.BudgetExhausted):
        mercury_triage(papers, c.question, c.api_key, batch=1,
                       before_request=lambda: c._reserve_request(TRIAGE_MODEL, "tim-paper", "triage"))
    assert seen == [1] and c.calls == c.requests == 1


def test_graph_resume_inside_writer_reuses_partial_article(tmp_path, monkeypatch):
    def prepare(c, ctx):
        c.literature = "Stable retrieved evidence"
        c.papers = [{"title": "Real source", "abstract": "evidence"}]
        return {"prepared": True}
    def writer(c, ctx):
        c.report = D.write(c)
        c._write("08_report.md", c.report)
        return {"verdict": "Accept"}
    nodes = [G.Node("prepare", "prep", "prep", [], prepare),
             G.Node("writer", "write", "write", ["prepare"], writer)]
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: nodes)
    c = make(tmp_path, long_run=True, article_words=3000, section_words=400)
    fake_writer(c, fail_at=4)
    assert c.run()["status"] == "stopped"
    partial = CS.read_json(c.dir, "context/writing_checkpoint.json")
    assert len(partial["parts"]) == 2
    restored = CS.resume(c.dir, "key")
    seen = fake_writer(restored)
    assert restored.run()["status"] == "needs_review"
    complete = CS.read_json(c.dir, "context/writing_checkpoint.json")
    assert complete["fingerprint"] == partial["fingerprint"]
    assert len(seen) == len(complete["parts"]) - 2
    assert (c.dir / "08_report.md").read_text(encoding="utf-8") == restored.report


def test_long_reviewer_sees_entire_draft_and_failure_is_not_accept(tmp_path):
    c = make(tmp_path, long_run=True)
    c.report = "HEAD " + "prose " * 25000 + " REVIEW_TAIL"
    seen = []
    def review(role, stage, msgs, **kw):
        seen.append(msgs)
        return '{"total":80,"verdict":"Accept","must_fix":[]}'
    c.ask = review
    assert G.node_reviewer(c, {})["verdict"] == "Accept"
    assert "REVIEW_TAIL" in seen[0][-1]["content"]
    c.ask = lambda *a, **k: "invalid JSON"
    with pytest.raises(CrewError, match="review incomplete"):
        G.node_reviewer(c, {})


@pytest.mark.parametrize("model,expected", [("nvidia/nemotron-3.5-super-vl:free", 2000),
    ("recursive/flint-v1.0:free", 10192)])
def test_long_output_budget_is_not_input_sized(tmp_path, monkeypatch, model, expected):
    c = make(tmp_path, long_run=True, role_models={"writer": [model]})
    seen = []
    def reply(*a, **kw):
        seen.append(kw["max_tokens"])
        return "complete"
    monkeypatch.setattr(services, "chat_complete", reply)
    c.ask("writer", "bao-cao", [{"role": "user", "content": "x" * 90000}], want_tokens=2000)
    assert seen == [expected]


@pytest.mark.parametrize("failure", ["400 invalid request", "403 forbidden", "404 not found",
                                      services.RequestDeadlineExceeded("attempt expired")])
def test_failure_handlers_lock_circuit_breaker_mutations(tmp_path, monkeypatch, failure):
    c = make(tmp_path)
    class LockedSet(set):
        def add(self, value):
            assert c._lock._is_owned(), "Selection and failure handlers must use the same lock"
            super().add(value)
    c._blocked_roles = LockedSet()
    c._blocked_models = LockedSet()
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["bad", "good"])
    for model in ("bad", "good"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 100000, 10000))
    attempted = []
    def reply(messages, key, model, **kwargs):
        attempted.append(model)
        if model == "bad":
            raise failure if isinstance(failure, Exception) else RuntimeError(failure)
        return "Completed answer"
    monkeypatch.setattr(services, "chat_complete", reply)
    assert c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], want_tokens=1000)
    assert attempted == ["bad", "good"]
    assert "bad" in c._blocked_models or ("bad", "writer") in c._blocked_roles


def test_outline_propagates_budget_and_stop(tmp_path):
    c = make(tmp_path, long_run=True)
    for error in (CrewStopped("stop"), B.BudgetExhausted("quota")):
        def fail(*a, **k):
            raise error
        c.ask = fail
        with pytest.raises(type(error)):
            D._outline(c)
