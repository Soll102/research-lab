"""Malformed coder responses must recover before an experiment is committed."""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, sandbox as SB, services, storage, workspace as WS
from core.crew import Crew, CrewError


TOOLCALL = ("<tool_call>bash<arg_key>command</arg_key>"
            "<arg_value>head -5 inputs/data/votes.csv</arg_value></tool_call>")
VALID = "import json\nprint('RESULT_JSON: ' + json.dumps({'metrics': {'agree': 1}}))\n"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "post", lambda *a, **kw: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **kw: pytest.fail("Unexpected network"))
    monkeypatch.setitem(B.ROLE_MODELS, "coder", ["malformed", "fallback"])
    for model in ("malformed", "fallback"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 40000, 16000))


def make(tmp_path, **kw):
    return Crew("Recompute archived agreement", "test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "run", **kw)


def transport(monkeypatch, responses):
    seen = []
    def reply(messages, key, model, **kw):
        seen.append((model, messages))
        kw["stats"].update(finish="stop", usage={})
        return responses[model]
    monkeypatch.setattr(services, "chat_complete", reply)
    return seen


@pytest.mark.parametrize("long_run", [False, True])
def test_toolcall_response_recovers_through_accounted_model_fallback(tmp_path, monkeypatch, long_run):
    WS.write_text("notes/protocol.md", "All eligible rows; flip winners; bootstrap whole questions.", base=tmp_path)
    WS.write_text("data/votes.csv", "id,winner\n1,tie\n", base=tmp_path)
    c = make(tmp_path, long_run=long_run, workspace_files=["notes/protocol.md", "data/votes.csv"])
    c._prepare_workspace_inputs()
    seen = transport(monkeypatch, {"malformed": TOOLCALL, "fallback": "```python\n" + VALID + "```"})
    plan = "Approved complete method " * 700 + "FINAL REQUIRED CONTROL"
    assert c.stage4_code(plan) == VALID
    assert [model for model, _ in seen] == ["malformed", "fallback"]
    assert c.calls == 2 and c.requests == 2
    assert c.code == VALID and (c.dir / "04_experiment.py").read_text() == VALID
    assert TOOLCALL not in (c.dir / "04_raw_model_output.md").read_text()
    for _, messages in seen:
        assert "no interactive tools" in messages[0]["content"]
        assert "FINAL REQUIRED CONTROL" in messages[-1]["content"]
        assert "inputs/data/votes.csv" in messages[-1]["content"]
        assert "bootstrap whole questions" in messages[-1]["content"]


def test_all_invalid_responses_fail_without_committing_experiment(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True)
    seen = transport(monkeypatch, {"malformed": TOOLCALL, "fallback": "```python\nif True:\n```"})
    with pytest.raises(CrewError):
        c.stage4_code("Complete approved plan")
    assert [model for model, _ in seen] == ["malformed", "fallback"]
    assert c.calls == 2 and c.requests == 2
    assert not c.code and not (c.dir / "04_experiment.py").exists()
    assert not (c.dir / "04_raw_model_output.md").exists()


@pytest.mark.parametrize("forbidden", ["import socket\nprint('request')\n",
    "import subprocess\nsubprocess.run(['ls'])\n", "open('../outside.txt').read()\n",
    "import torch\nprint('uninstalled')\n"])
def test_forbidden_program_is_rejected_before_fallback_commit(tmp_path, monkeypatch, forbidden):
    c = make(tmp_path)
    seen = transport(monkeypatch, {"malformed": forbidden, "fallback": VALID})
    assert c.stage4_code("Use approved snapshots") == VALID
    assert [model for model, _ in seen] == ["malformed", "fallback"]
    assert (c.dir / "04_experiment.py").read_text() == VALID


def test_valid_unfenced_program_keeps_assignment_before_import(tmp_path, monkeypatch):
    c = make(tmp_path)
    code = "count = 1\nimport json\nprint(json.dumps({'count': count}))\n"
    seen = transport(monkeypatch, {"malformed": code, "fallback": TOOLCALL})
    assert c.stage4_code("A deterministic calculation") == code
    assert [model for model, _ in seen] == ["malformed"]
    assert c.calls == 1 and (c.dir / "04_experiment.py").read_text() == code


@pytest.mark.parametrize("import_code", [
    "import reference_experiment as ref\nprint(ref.measure([]))\n",
    "import sys\nsys.path.insert(0, 'inputs/references')\n"
    "from reference_experiment import measure\nprint(measure([]))\n",
])
def test_attached_source_import_rejection_reaches_fallback_with_inline_reuse_guidance(tmp_path, monkeypatch, import_code):
    WS.write_text("references/reference_experiment.py", "def count(values):\n    return len(values)\n", base=tmp_path)
    WS.write_text("data/votes.csv", "id,winner\n1,tie\n", base=tmp_path)
    c = make(tmp_path, long_run=True, workspace_files=["references/reference_experiment.py", "data/votes.csv"])
    c._prepare_workspace_inputs()
    standalone = ("import csv, json\ndef count(values):\n    return len(values)\n"
                  "with open('inputs/data/votes.csv') as f:\n    rows = list(csv.DictReader(f))\n"
                  "print('RESULT_JSON: ' + json.dumps({'count': count(rows)}))\n")
    seen = transport(monkeypatch, {"malformed": import_code, "fallback": standalone})
    assert c.stage4_code("Reuse the attached computation with attribution") == standalone
    assert [model for model, _ in seen] == ["malformed", "fallback"]
    assert c.calls == 2 and c.requests == 2
    assert SB.CODE_SOURCE_REUSE_HINT in seen[0][1][0]["content"]
    feedback = seen[1][1][-1]["content"]
    assert "Validator diagnostic:" in feedback and "reference_experiment" in feedback
    assert "not installed in the sandbox" in feedback and SB.CODE_SOURCE_REUSE_HINT in feedback
    assert "Validator diagnostic:" not in seen[0][1][-1]["content"]
    assert not SB.scan_code(standalone)
    assert list(c.dir.glob("context/invalid-response-*.md"))[0].read_text() == import_code
    assert (c.dir / "04_experiment.py").read_text() == standalone


@pytest.mark.parametrize("empty", ["", "# implementation pending\n", "\"\"\"Plan only.\"\"\"\n", "pass\n"])
def test_nonimplementation_is_not_accepted_as_python(empty):
    with pytest.raises(RuntimeError, match="Invalid coder response"):
        Crew._validate_code_response(empty)
