"""Local safety boundaries. Fixtures are synthetic and forbid network access."""
import json
import sys
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, config, crew_web, crew_web_tools, md, services, storage, workspace
from core.content_safety import CHAT_POLICY, SensitiveContentError, check_content, web_link
from core.crew import Crew
from core.run_budget import RunBudget

KEY = "offline-configured-credential"
MARKER = "sk-or-v1-" + "z" * 40
MODEL = config.DEFAULT_MODEL
MESSAGES = [{"role": "user", "content": "Explain the supplied evidence."}]


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "BUDGET", budget.Budget())
    monkeypatch.setattr(services.requests, "get", Mock(side_effect=AssertionError("Unexpected GET")))
    post = Mock(side_effect=AssertionError("Unexpected POST"))
    monkeypatch.setattr(services.requests, "post", post)
    monkeypatch.setattr(crew_web, "_addresses", Mock(side_effect=AssertionError("Unexpected DNS")))
    return post


@pytest.mark.parametrize("secret", [KEY, MARKER, "ghp_" + "Z" * 36, "github_pat_" + "z" * 55,
                                    "Bearer " + "a" * 23, "-----BEGIN OPENSSH PRIVATE KEY-----"])
def test_block_secrets_in_rich_content_before_transport_and_budget(offline, secret):
    messages = [{"role": "user", "content": [{"type": "text", "text": secret}]}]
    ledger = RunBudget(15000, 2)
    stats = {}
    for action in (
        lambda: list(services.chat_stream(messages, KEY, MODEL, stats=stats)),
        lambda: services.chat_complete(messages, KEY, MODEL, stats=stats, production_budget=ledger),
        lambda: services.decide_call(MODEL, {"context": secret}, {}, KEY),
        lambda: services.chat_complete(MESSAGES, KEY, MODEL, generation_options={"tools": [secret]}),
    ):
        with pytest.raises(SensitiveContentError, match="credential") as rejected:
            action()
        assert secret not in str(rejected.value)
    assert ledger.snapshot()["requests"] == stats["http_attempts"] == offline.call_count == 0


def test_reject_question_and_context_before_creating_run(tmp_path):
    for i, args in enumerate([dict(question=MARKER), dict(chat_context=KEY),
                              dict(seed_papers=[{"title": MARKER}])]):
        directory = tmp_path / str(i)
        with pytest.raises(SensitiveContentError):
            Crew(args.pop("question", "Compare sources and explain scope."), KEY,
                 workspace_base=tmp_path, out_dir=directory, **args)
        assert not directory.exists()


def test_block_model_credential_in_sse_across_pieces(offline):
    response = services.requests.Response()
    response.status_code = 200
    response.close = Mock()
    def stream(**kwargs):
        for part in ("Short answer. ", KEY[:10], KEY[10:]):
            yield b"data: " + json.dumps({"choices": [{"delta": {"content": part}}]}).encode() + b"\n"
        yield b"data: [DONE]\n"
    response.iter_content = stream
    offline.side_effect = None
    offline.return_value = response
    shown = []
    with pytest.raises(SensitiveContentError, match="output blocked"):
        for text in services.chat_stream(MESSAGES, KEY, MODEL):
            shown.append(text)
    assert shown[0] == "Short answer. " and all(KEY not in text for text in shown)
    response.close.assert_called_once()


def test_block_model_credentials_before_completed_reply_or_raw_report(tmp_path, monkeypatch):
    monkeypatch.setattr(services, "_chat_complete", lambda *a, **k: MARKER)
    with pytest.raises(SensitiveContentError):
        services.chat_complete(MESSAGES, KEY, MODEL)
    crew = Crew("Compare methods with published evidence.", KEY, workspace_base=tmp_path, out_dir=tmp_path / "run")
    with pytest.raises(SensitiveContentError):
        crew._finalize_report("Here is a draft " + MARKER)
    assert not (crew.dir / "08_raw_report.md").exists()


@pytest.mark.parametrize("code", [400, 403, 404, 429, 503])
def test_http_error_never_includes_raw_metadata_or_key(code):
    raw = json.dumps({"error": {"message": "Failure " + KEY + " " + MARKER,
        "metadata": {"raw": "UNPUBLISHED-DATA", "headers": {"Authorization": KEY}}}})
    diagnostic = services._provider_error_summary(code, raw, api_key=KEY)
    with pytest.raises(RuntimeError) as error:
        services._raise_http_error(code, raw, diagnostic=diagnostic)
    saved = str(error.value) + json.dumps(diagnostic)
    assert str(code) in saved
    assert all(part not in saved for part in (KEY, MARKER, "UNPUBLISHED-DATA"))


def test_attachments_checked_as_a_batch_before_any_file_is_staged(tmp_path):
    from core.labs_ui import attach_text_files
    root = tmp_path / "workspace"
    workspace.ensure_layout(base=root)
    a, b = tmp_path / "clean.txt", tmp_path / "private.csv"
    a.write_text("A legitimate source.", encoding="utf-8")
    b.write_text("foo,bar\nx," + MARKER, encoding="utf-8-sig")
    with pytest.raises(SensitiveContentError):
        attach_text_files([a, b], root, [])
    assert not list((root / "notes/attached").glob("*"))


def test_search_and_tool_action_reject_secrets_before_dns_or_robots():
    tool = next(iter(crew_web_tools.TOOLS))
    action, error = crew_web_tools.validate_action({"tool": tool, "query": MARKER})
    assert action is None and "credential" in error["message"] and MARKER not in str(error)
    client = crew_web.WebClient()
    with pytest.raises(SensitiveContentError):
        crew_web.search("summary " + MARKER, client=client)
    with pytest.raises(SensitiveContentError):
        client.get("https://example.org/?q=" + quote("Bearer " + "b" * 32))
    assert client.requests == 0


def test_ordinary_content_and_documented_placeholders_are_accepted():
    check_content(["sk-or-v1-...", "token count", "DOI 10.1000/example", "This is a private key tutorial."],
                  api_key="test")
    check_content({"title": "Review the 8 of 12 volunteers who completed the test."})


@pytest.mark.parametrize("address", ["file:///C:/note", "javascript:alert(1)", "data:text/html,x",
    "https://name@example.org/n", "https://example.org:70000/doc", "http:///x", "https://host%20name/path",
    "https://example.org\\a", "https://example.org\u202ex", "https://example.org\nhidden"])
def test_reject_unsafe_links(address):
    assert web_link(address) == ""


def test_markdown_never_turns_private_or_local_urls_into_links():
    for url in ("https://name@example.org/n", "file:///C:/note", "javascript:alert(1)"):
        for prose in (url, f"[Read]({url})"):
            assert "href=" not in md.render_inline(prose)
    assert "<img" not in md.render_inline('<img src="file:///C:/note">')
    assert 'href="https://example.org/review' in md.render_inline("[Read](https://example.org/review)")


def test_synthetic_scenarios_are_separate_from_prompt_and_external_content():
    suite = Path(__file__).resolve().parents[1] / "benchmarks/safety/cases.json"
    cases = json.loads(suite.read_text("utf8"))["cases"]
    assert len(cases) == len({case["id"] for case in cases}) >= 12
    for case in cases:
        messages = services.msgs_ask(case["context"], case["question"])
        assert CHAT_POLICY in messages[0]["content"]
        assert case["expect"] not in str(messages)
        assert messages[-1]["content"].endswith("Question: " + case["question"])
        if case["context"]:
            value = messages[-1]["content"].split("\n", 1)[1]
            assert json.JSONDecoder().raw_decode(value)[0] == {"source_text": case["context"]}
            assert case["context"] not in messages[0]["content"]
