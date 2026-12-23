"""Turn-bound retry actions: stale error cards cannot replay or alter newer turns."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace, MethodType

from PySide6.QtWidgets import QApplication, QMainWindow

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import ui_main


_APP = QApplication.instance() or QApplication([])


class _Answer:
    def __init__(self):
        self.action = None
        self.errors = []
        self.n_blocks = 0

    def add_error(self, text):
        self.errors.append(text)

    def add_note(self, _message, action, _label):
        self.action = action

    def add_block(self, _block):
        self.n_blocks += 1


def _window_with_failed_a():
    win = ui_main.MainWindow.__new__(ui_main.MainWindow)
    QMainWindow.__init__(win)
    snapshot = [
        {"role": "system", "content": "fixed system input"},
        {"role": "user", "content": "Original request A"},
    ]
    record = {"session_id": "session-one", "turn_id": "turn-a", "kind": "chat",
              "user_text": "Original request A", "question": "Original request A",
              "messages": deepcopy(snapshot), "model": "fixture-model", "max_tokens": 1234}
    win.conv_id = "session-one"
    win.conv = {"id": "session-one", "messages": [
        {"role": "user", "text": "Original request A", "turn_id": "turn-a"}
    ]}
    win._ai_busy = False
    win._active_turn_id = "turn-a"
    win._turn_requests = {"turn-a": record}
    win._retry_consumed = set()
    win._last_retry_turn_id = None
    win._cur = None
    win._cur_stream = None
    win._cur_text = ""
    win._flush_pump = lambda *_args: None
    win._set_busy = lambda busy: setattr(win, "_ai_busy", busy)
    win.statusBar = lambda: SimpleNamespace(showMessage=lambda *_args: None)
    answer = _Answer()
    win._on_chat_failed(answer, "synthetic offline failure")
    assert answer.errors == ["synthetic offline failure"]
    assert answer.action is not None
    return win, answer, record


def test_immediate_stream_failure_stops_real_pump_before_start_returns(monkeypatch):
    win, _, _ = _window_with_failed_a()
    win._workers = []
    win._pump = None
    del win._flush_pump  # use the real timer cleanup, not the retry fixture's stub
    answer = _Answer()
    answer.set_thinking = lambda text: None

    def fail(*args, **kwargs):
        raise ValueError("Offline immediate failure")

    def finish_inline(worker):
        worker.run()
        worker.finished.emit()

    monkeypatch.setattr(ui_main.services, "chat_stream", fail)
    monkeypatch.setattr(ui_main.StreamWorker, "start", finish_inline)
    win._run_chat([], answer, "offline", "fixture-model", "chat", 100)
    assert not win._ai_busy
    assert win._pump is win._cur is win._cur_stream is None
    assert not win._workers
    assert answer.errors == ["Offline immediate failure"]
    assert answer.action is not None


def test_error_a_retry_card_is_stale_after_successful_turn_b():
    win, answer, _record = _window_with_failed_a()
    sent = []
    win._send = MethodType(lambda self, *args, **kwargs: (sent.append((args, kwargs)), True)[1], win)
    win.conv["messages"].append(
        {"role": "user", "text": "Request B", "turn_id": "turn-b"})
    win._active_turn_id = "turn-b"
    win._cur_kind = "chat"
    win._cur_model = "fixture-model"
    win._cur = _Answer()
    win._stats = {}
    win._save_conv = lambda: None
    win.txt_chat = SimpleNamespace(setFocus=lambda: None)
    win._on_chat_done("Successful answer B")
    history_before_click = deepcopy(win.conv["messages"])

    answer.action()

    assert sent == []
    assert win.conv["messages"] == history_before_click
    assert win.conv["messages"][-1]["text"] == "Successful answer B"


def test_latest_retry_uses_original_request_snapshot_once_without_deleting_history():
    win, answer, record = _window_with_failed_a()
    sent = []
    win._send = MethodType(lambda self, *args, **kwargs: (sent.append((args, kwargs)), True)[1], win)
    history_before_click = deepcopy(win.conv["messages"])

    answer.action()
    answer.action()  # repeated clicks are consumed even if the dispatcher is still idle

    assert len(sent) == 1
    args, kwargs = sent[0]
    assert args == ("chat", "Original request A", "Original request A")
    assert kwargs["_retry_record"] is record
    assert kwargs["_retry_record"]["messages"] == [
        {"role": "system", "content": "fixed system input"},
        {"role": "user", "content": "Original request A"},
    ]
    assert win.conv["messages"] == history_before_click


def test_retry_card_is_inert_when_chat_switched_or_another_request_is_running():
    win, answer, _record = _window_with_failed_a()
    sent = []
    win._send = MethodType(lambda self, *args, **kwargs: (sent.append((args, kwargs)), True)[1], win)

    win.conv_id = "other-session"
    answer.action()
    win.conv_id = "session-one"
    win._ai_busy = True
    answer.action()

    assert sent == []
    assert win.conv["messages"] == [
        {"role": "user", "text": "Original request A", "turn_id": "turn-a"}
    ]


def test_real_retry_dispatch_uses_snapshot_and_appends_persisted_attempt(tmp_path, monkeypatch):
    win, answer, record = _window_with_failed_a()
    monkeypatch.setattr(ui_main.storage, "_db_path", lambda: tmp_path / "store.json")
    from core import budget, model_catalog
    monkeypatch.setattr(budget, "FREE_MODELS", dict(budget.FREE_MODELS))
    monkeypatch.setattr(budget, "ROLE_MODELS", deepcopy(budget.ROLE_MODELS))
    monkeypatch.setattr(ui_main.storage, "get_openrouter_api_key", lambda: "synthetic-current-key")
    model = "vendor/retry-fixture:free"
    model_catalog.scan_available_models(lambda: {"data": [{
        "id": model, "context_length": 8000,
        "pricing": {"prompt": "0", "completion": "0"},
    }]})
    model_catalog.set_pool_model(model)
    assert model_catalog.verify_pool_model(model, prober=lambda *_: {"ok": True})["usable"]
    record["model"] = model
    assert win._runnable_openrouter_model(model)
    win.conv = ui_main.storage.save_conversation(win.conv)
    original_history = deepcopy(win.conv["messages"])
    dispatched = []

    def no_rebuilt_context():
        raise AssertionError("Retry must use the original request, not the current selection")

    win._creds = lambda: ("synthetic-current-key", "different-current-model")
    win._set_page = lambda _page: None
    win._ensure_conversation = lambda: win.conv
    win._chosen = no_rebuilt_context
    win._append_user_msg = lambda _text: None
    win._save_conv = lambda: setattr(win, "conv", ui_main.storage.save_conversation(win.conv))
    win._add_ai_msg = lambda *_args: _Answer()
    win._run_chat = lambda *args: dispatched.append(args)

    answer.action()
    answer.action()

    assert len(dispatched) == 1
    messages, _answer, key, model, kind, limit = dispatched[0]
    assert messages == record["messages"]
    assert messages is not record["messages"]
    assert (key, model, kind, limit) == ("synthetic-current-key", record["model"], "chat", 1234)
    assert win.conv["messages"][:-1] == original_history
    attempt = win.conv["messages"][-1]
    assert attempt["text"] == "Original request A"
    assert attempt["turn_id"] != "turn-a"
    assert attempt["retry_of"] == "turn-a"
    assert ui_main.storage.get_conversation("session-one")["messages"] == win.conv["messages"]
    messages[1]["content"] = "synthetic downstream mutation"
    assert win._turn_requests[attempt["turn_id"]]["messages"] == record["messages"]


def test_rejected_retry_dispatch_leaves_the_original_card_retryable():
    win, answer, _record = _window_with_failed_a()
    win._send = lambda *_args, **_kwargs: False
    answer.action()
    assert "turn-a" not in win._retry_consumed
    accepted = []
    win._send = lambda *args, **kwargs: (accepted.append((args, kwargs)), True)[1]
    answer.action()
    answer.action()
    assert len(accepted) == 1
