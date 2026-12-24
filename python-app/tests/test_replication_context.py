"""Regression checks from the archived-data pipeline failure; no live requests."""
import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_context as CC, crew_graph as G, services, storage, workspace as WS
from core.crew import Crew, CrewError


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))


def make(tmp_path, **kw):
    return Crew("Replicate the supplied archived-data protocol", "test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs" / "test", **kw)


def prepare(tmp_path, **kw):
    WS.write_text("data/votes.csv", "id,winner\n" + "1,tie\n" * 30000, base=tmp_path)
    WS.write_text("notes/protocol.md", "# Fixed protocol\n" + "definition " * 380
                  + "\nNo train/test split. Flip decisive winners. Bootstrap 5000 whole questions.", base=tmp_path)
    WS.write_text("sources/table.txt", "Table 5: 886 agreeing out of 1343; ties are included.", base=tmp_path)
    c = make(tmp_path, workspace_files=["data/votes.csv", "notes/protocol.md", "sources/table.txt"], **kw)
    c._prepare_workspace_inputs()
    return c


def test_dataset_rows_do_not_displace_complete_protocol(tmp_path):
    c = prepare(tmp_path)
    text, coverage = CC.workspace_context(c, c.question)
    assert "No train/test split. Flip decisive winners. Bootstrap 5000 whole questions." in text
    assert "886 agreeing out of 1343" in text
    assert "inputs/data/votes.csv" in text and len(text) <= 24000
    by_path = {item["path"]: item for item in coverage["files"]}
    assert not by_path["notes/protocol.md"]["bounded"]
    assert by_path["data/votes.csv"]["bounded"]
    assert c.local_context == (c.dir / "00_workspace_context.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("role", ["planner", "critic", "synthesizer", "coder", "evidence", "writer"])
@pytest.mark.parametrize("long_run", [False, True])
def test_roles_receive_full_protocol_and_snapshot_paths(tmp_path, monkeypatch, role, long_run):
    c = prepare(tmp_path, long_run=long_run, retention="full_log")
    seen = []
    monkeypatch.setattr(services, "chat_complete", lambda msgs, *a, **kw: seen.append(msgs) or "Complete response")
    c.ask(role, "test", [{"role": "user", "content": "Perform the next step."}], want_tokens=1000)
    content = seen[0][-1]["content"]
    assert "Bootstrap 5000 whole questions" in content
    assert "No train/test split" in content
    assert "inputs/data/votes.csv" in content
    if long_run:
        request = json.loads(next((c.dir / "context").glob("request-*.json")).read_text(encoding="utf-8"))
        assert request["workspace_inputs"]["files"]


@pytest.mark.parametrize("mode,stored,expected", [
    ("", "full_log", "minimal"),
    ("full_log", "full_log", "full_log"),
    ("full_log", None, "minimal"),
    ("full_log", "minimal", "minimal"),
])
def test_resume_requires_matching_opt_in_for_prompt_logs(tmp_path, monkeypatch, mode, stored, expected):
    from core import crew_state
    crew = make(tmp_path, long_run=True, retention=mode)
    crew_state.checkpoint(crew, {}, phase="layers")
    path = crew.dir / "context/checkpoint.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record.pop("retention") == (mode or "minimal")
    if stored:
        record["retention"] = stored
    path.write_text(json.dumps(record), encoding="utf-8")
    restored = crew_state.resume(crew.dir, "test-key")
    assert restored.retention == expected
    monkeypatch.setattr(services, "chat_complete", lambda *args, **kw: "Complete response")
    restored.ask("writer", "test", [{"role": "user", "content": "Write a draft."}], want_tokens=1000)
    assert any((crew.dir / "context").glob("request-*.json")) == (expected == "full_log")


def test_tampered_input_fails_before_request(tmp_path, monkeypatch):
    c = prepare(tmp_path)
    c._write("inputs/notes/protocol.md", "tampered")
    monkeypatch.setattr(services, "chat_complete", lambda *a, **k: pytest.fail("Must not call model"))
    with pytest.raises(ValueError, match="snapshot changed"):
        c.ask("coder", "code", [{"role": "user", "content": "Write code"}])
    assert c.calls == 0


def test_coder_keeps_end_of_long_approved_plan(tmp_path, monkeypatch):
    c = prepare(tmp_path, long_run=True)
    seen = []
    monkeypatch.setattr(services, "chat_complete", lambda msgs, *a, **kw:
                        seen.append(msgs) or "```python\nprint('RESULT_JSON: {}')\n```")
    c.stage4_code("approved method " * 1200 + "FINAL REQUIRED CONTROL")
    content = seen[0][-1]["content"]
    assert "FINAL REQUIRED CONTROL" in content and "inputs/data/votes.csv" in content
    assert "No train/test split" in content


def test_approved_spec_summary_keeps_complete_method():
    method = "canonical grouping " * 100 + "FINAL ORIENTATION CONTROL"
    assert method in G.spec_text({"experiment_spec": {"method": method}})


def test_method_review_can_exclude_generated_memory_and_keep_verified_inputs(tmp_path, monkeypatch):
    c = prepare(tmp_path, long_run=True)
    c.literature = "STALE CLAIM: shipped code produced measured results."
    seen = []
    monkeypatch.setattr(services, "chat_complete", lambda msgs, *a, **kw: seen.append(msgs) or "Complete response")
    c.ask("critic", "critic", [{"role": "user", "content": "Review the specified method."}],
          want_tokens=1000, include_run_memory=False)
    content = seen[0][-1]["content"]
    assert "No train/test split" in content and "Bootstrap 5000 whole questions" in content
    assert "STALE CLAIM" not in content and "SAVED RUN MEMORY" not in content


def test_truncation_falls_back_and_preserves_both_partials(tmp_path, monkeypatch):
    monkeypatch.setitem(B.ROLE_MODELS, "planner", ["short", "complete"])
    for model in ("short", "complete"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 20000, 12000))
    c = make(tmp_path, long_run=True)
    seen = []
    def reply(msgs, key, model, **kw):
        seen.append((model, kw["max_tokens"]))
        kw["stats"].update(finish="length" if model == "short" else "stop", usage={})
        return "partial JSON" if model == "short" else '{"method":"complete"}'
    monkeypatch.setattr(services, "chat_complete", reply)
    assert c.ask("planner", "design", [{"role": "user", "content": "Design"}], want_tokens=1500) == '{"method":"complete"}'
    assert [model for model, _ in seen] == ["short", "short", "complete"]
    assert seen[1][1] > seen[0][1]
    assert c.calls == 3 and len(list((c.dir / "context").glob("truncated-*.md"))) == 2


def test_exhausted_truncation_never_completes_node(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True)
    def reply(*a, **kw):
        kw["stats"].update(finish="length", usage={})
        return "partial JSON"
    monkeypatch.setattr(services, "chat_complete", reply)
    with pytest.raises(CrewError, match="truncated"):
        c.ask("planner", "design", [{"role": "user", "content": "Design"}], max_try=1)
    assert c.calls == 2
