"""The Runs catalog never needs event bodies, prompts or input snapshots."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import run_finalize, storage
from core.run_budget import RunBudget


@pytest.fixture
def save(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    budget = RunBudget(max_requests=4)
    budget.reserve("private-request", 200, 80)
    budget.settle("private-request", {"usage_complete": True, "prompt": 83, "total": 40, "reasoning": 5})

    def finish(folder, **overrides):
        folder.mkdir(exist_ok=True, parents=True)
        record = dict(id=folder.name, question="A study of research workflows", task_kind="survey",
                      execution_status="complete", status="needs_review", ts="20261223-123456",
                      readiness={"state": "needs_review", "reasons": ["private reason"]},
                      steps=[{"output": "x" * 1450} for _ in range(95)], has_report=False,
                      workspace_inputs=[{"path": "private/path"}], production_usage=budget.snapshot())
        record.update(overrides)
        result = run_finalize.finalize_run(folder, record)
        assert result["persistence_status"] == "committed"
        return result

    return finish


def test_compact_header_bound_to_long_run(tmp_path, save, monkeypatch):
    folder = tmp_path / "run-long"
    result = save(folder)
    marker = folder / "run.json"
    assert marker.stat().st_size > 128 * 1024
    path = folder / "run_header.json"
    assert path.is_file() and path.stat().st_size <= 16 * 1024
    raw = path.read_text(encoding="utf-8")
    assert all(key not in raw for key in ("steps", "receipts", "private", "workspace_inputs", str(tmp_path)))
    from core.run_history import read_run_header

    opened = []
    original = Path.open

    def track(path, *args, **kwargs):
        stream = original(path, *args, **kwargs)
        if path == marker:
            read = stream.read

            def bounded(n=-1):
                assert 0 < n <= 1024
                opened.append(n)
                return read(n)
            stream.read = bounded
        return stream

    monkeypatch.setattr(Path, "open", track)
    header = read_run_header(folder)
    assert sum(opened) <= 1024
    for key in ("question", "task_kind", "status", "execution_status", "run_id", "attempt_id", "commit_id"):
        assert header[key] == result[key]
    assert header["usage"]["confirmed_http_attempts"] == 1
    assert header["usage"]["actual_tokens"] == 123


@pytest.mark.parametrize("fault", ["missing", "corrupt", "oversize", "other_attempt", "other_run", "edited"])
def test_missing_or_obsolete_header_requests_bounded_fallback_without_writing(tmp_path, save, fault):
    from core.run_history import read_run_header

    folder = tmp_path / "run-a"
    save(folder, question="Previous attempt")
    path = folder / "run_header.json"
    old = path.read_bytes()
    current = save(folder)
    if fault == "missing":
        path.unlink()
    elif fault == "corrupt":
        path.write_bytes(b"{")
    elif fault == "oversize":
        path.write_bytes(b" " * 16385)
    elif fault == "other_attempt":
        path.write_bytes(old)
    elif fault == "other_run":
        save(tmp_path / "run-b")
        path.write_bytes((tmp_path / "run-b/run_header.json").read_bytes())
    else:
        path.write_bytes(path.read_bytes().replace(b"workflows", b"tampering"))
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert read_run_header(folder)["deferred"]
    header = read_run_header(folder, allow_large=True)
    assert header["question"] == current["question"]
    assert header["commit_id"] == current["commit_id"] and header["header_pending"]
    assert before == {p.name: p.read_bytes() for p in folder.iterdir()}


def test_long_label_is_marked_and_detail_preserves_full_question(tmp_path, save):
    from core.run_history import read_run_header

    question = "🧪 Dữ liệu  " * 1500
    folder = tmp_path / "run-wide"
    save(folder, question=question)
    header = read_run_header(folder)
    assert header["question_truncated"] and header["question"].endswith("…")
    assert read_run_header(folder, detail=True)["question"] == question


def test_long_search_reads_exact_question_without_steps_or_copying_text_to_header(tmp_path, save, monkeypatch):
    from core.run_history import read_run_header

    folder = tmp_path / "run-search"
    question = 'Dữ liệu "A" \\ 🧪\n' * 1200 + "tail-match"
    # Put steps before the question in the input to exercise the writer's ordering.
    record = save(folder, question=question)
    record["question"] = record.pop("question")
    run_finalize.finalize_run(folder, record)
    marker = folder / "run.json"
    data = marker.read_bytes()
    end = data.index(b'tail-match"') + len(b'tail-match"')
    assert end < data.index(b'"steps"')
    header_file = folder / "run_header.json"
    assert b"tail-match" not in header_file.read_bytes()
    assert header_file.stat().st_size <= 16384
    original = Path.open
    reads = []

    def track(path, *args, **kwargs):
        stream = original(path, *args, **kwargs)
        if path == marker:
            read = stream.read

            def bounded(n=-1):
                assert 0 < n <= end - stream.tell()
                reads.append(n)
                return read(n)

            stream.read = bounded
        return stream

    monkeypatch.setattr(Path, "open", track)
    header = read_run_header(folder)
    assert header["question_truncated"] and header["question"].endswith("…")
    assert header["search_question"] == question
    assert len(reads) == 2 and sum(reads) == end


def test_changed_question_tail_with_same_size_and_time_does_not_match_header(tmp_path, save):
    import os
    from core.run_history import read_run_header

    folder = tmp_path / "run-replaced"
    save(folder, question="prefix " * 70 + "old-tail")
    marker = folder / "run.json"
    before = marker.stat()
    marker.write_bytes(marker.read_bytes().replace(b"old-tail", b"new-tail"))
    os.utime(marker, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert read_run_header(folder) == {"deferred": True}
    assert "problem" in read_run_header(folder, allow_large=True)


def test_checkpoint_without_commit_cannot_reuse_an_old_header(tmp_path, save):
    from core.run_history import read_run_header

    folder = tmp_path / "run-retry"
    save(folder)
    (folder / "run.json").unlink()
    (folder / "context").mkdir()
    marker = {"schema": 1, "question": "Resume this study", "task_kind": "paper",
              "status": "awaiting_approval", "progress": {"pending_gates": ["quality"]}}
    (folder / "context/resume.json").write_text(json.dumps(marker))
    header = read_run_header(folder)
    assert header["question"] == marker["question"] and header["task_kind"] == "paper"
    assert header["status"] == "awaiting_approval" and not header.get("commit_id")
    marker["question"] = "Study " * 90 + "trailing term"
    (folder / "context/resume.json").write_text(json.dumps(marker))
    assert read_run_header(folder)["search_question"] == marker["question"]


def test_catalog_rejects_a_replaced_attempt_and_honors_cancellation(tmp_path, save):
    from threading import Event
    from core.run_history import complete_catalog, read_run_header

    folder = tmp_path / "run-retry"
    save(folder)
    pending = {str(folder): read_run_header(folder)}
    save(folder, question="Replacement attempt")
    cancel = Event()
    assert "changed" in complete_catalog(pending, cancel)[str(folder)]["problem"]
    cancel.set()
    assert not complete_catalog(pending, cancel)


def test_oversized_or_unknown_primary_record_explains_why_it_is_unavailable(tmp_path):
    from core.run_history import read_run_header

    marker = tmp_path / "run.json"
    marker.write_text('{"schema": 2, "question": "must not be used"}')
    assert "schema" in read_run_header(tmp_path, allow_large=True)["problem"]
    with marker.open("wb") as stream:
        stream.truncate(32 * 1024 * 1024 + 1)
    assert "32 MiB" in read_run_header(tmp_path, allow_large=True)["problem"]


@pytest.mark.parametrize("leaf", ["run.json", "run_header.json"])
def test_catalog_never_opens_a_reparse_point(tmp_path, save, monkeypatch, leaf):
    from types import SimpleNamespace
    from stat import FILE_ATTRIBUTE_REPARSE_POINT
    from core.run_history import read_run_header

    folder = tmp_path / "run-links"
    save(folder)
    original_stat, original_open = Path.lstat, Path.open

    def lstat(path):
        info = original_stat(path)
        if path == folder / leaf:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=FILE_ATTRIBUTE_REPARSE_POINT)
        return info

    def checked_open(path, *args, **kwargs):
        assert path != folder / leaf
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(Path, "open", checked_open)
    result = read_run_header(folder)
    if leaf == "run_header.json":
        assert result.get("deferred")
    else:
        assert "problem" in result


def test_catalog_rejects_a_link_in_the_parent_path(tmp_path, save):
    import sys
    from core.run_history import read_run_header

    real = tmp_path / "workspace"
    save(real / "run-a")
    alias = tmp_path / "alias"
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(real), str(alias))
    else:
        alias.symlink_to(real, target_is_directory=True)
    assert "problem" in read_run_header(alias / "run-a")
