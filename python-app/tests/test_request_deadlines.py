"""Offline regression tests for bounded complete-model HTTP requests.

Run: python -m unittest discover -s python-app/tests -p test_request_deadlines.py
All HTTP is fake or loopback; no settings, keys, or live provider calls are used.
"""
from __future__ import annotations

from contextlib import contextmanager
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import services


MESSAGES = [{"role": "user", "content": "Offline test"}]


class FreePoolRefreshTests(unittest.TestCase):
    def test_new_models_have_verified_limits_and_role_fit(self):
        from core import budget, config
        expected = {
            "inclusionai/ling-3.2-flash:free": (1048576, 262144, True),
            "liquid/lfm-3-1.7b:free": (262144, 8192, False),
        }
        for mid, limits in expected.items():
            info = budget.FREE_MODELS[mid]
            self.assertEqual((info.context, info.max_out, info.vision), limits)
            self.assertIsNone(info.intelligence_score)
            self.assertIn(mid, config.COMMON_MODELS)
        self.assertEqual(budget.ROLE_MODELS["coder"][:2], [
            "nvidia/nemotron-3.5-super-vl:free", "recursive/flint-v1.0:free"])
        self.assertEqual(budget.ROLE_MODELS["writer"][:2], [
            "nvidia/nemotron-3.5-super-vl:free", "recursive/flint-v1.0:free"])
        self.assertEqual(config.DEFAULT_MODEL, "nvidia/nemotron-3.5-super-vl:free")
        for chain in budget.ROLE_MODELS.values():
            self.assertEqual(chain[0], "nvidia/nemotron-3.5-super-vl:free")
            self.assertNotIn("particle-ai/particle-1:free", chain)
            self.assertNotIn("baidu/ernie-5.5-flash-preview:free", chain)
        self.assertNotIn("particle-ai/particle-1:free", budget.FREE_MODELS)
        self.assertNotIn("baidu/ernie-5.5-flash-preview:free", budget.FREE_MODELS)
        self.assertNotIn("baidu/ernie-5.5-flash-preview:free", config.COMMON_MODELS)
        self.assertNotIn("liquid/lfm-3-1.7b:free", budget.ROLE_MODELS["writer"])
        self.assertNotIn("thinkingmachines/inkling-2-small:free", budget.FREE_MODELS)
        for chain in budget.ROLE_MODELS.values():
            self.assertEqual(len(chain), len(set(chain)))
            self.assertTrue(all(mid in budget.FREE_MODELS for mid in chain))
        scored = [m for m in budget.intelligence_ranking() if m.intelligence_score is not None]
        self.assertEqual([m.intelligence_score for m in scored], [14, 12, 6, 3.4])
        self.assertTrue(all(m.intelligence_index_version == 5 for m in scored))

    def test_new_mandatory_models_use_supported_reasoning_effort(self):
        for requested in ("", "none", "low"):
            self.assertEqual(services._reasoning_field(
                "baidu/ernie-5.5-flash-preview:free", requested)["reasoning"]["effort"], "high")
            self.assertEqual(services._reasoning_field(
                "liquid/lfm-3-1.7b:free", requested)["reasoning"]["effort"], "low")


def completion(content="answer", reasoning="", finish="stop", tokens=20):
    return {
        "model": "actual/model",
        "choices": [{"message": {"content": content, "reasoning": reasoning},
                     "finish_reason": finish}],
        "usage": {"prompt_tokens": 10, "completion_tokens": tokens,
                  "completion_tokens_details": {"reasoning_tokens": 3}},
    }


def response(payload, status=200):
    r = services.requests.Response()
    r.status_code = status
    r.encoding = "utf-8"
    r._content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    r._content_consumed = True
    r.close = mock.Mock()
    return r


@contextmanager
def local_http(action):
    """A disposable loopback-only server; teardown stops any drip producer."""
    release = threading.Event()
    finished = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            try:
                action(self, release)
            except (OSError, ValueError):
                pass  # expected when the client cancels the socket
            finally:
                finished.set()
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/completion", release, finished
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(2)


def drip(handler, release):
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Connection", "close")
    handler.end_headers()
    # Each byte arrives much faster than the read-inactivity timeout, but the
    # complete JSON never arrives. iter_content's first 16KB read stays blocked.
    while not release.is_set():
        handler.wfile.write(b" ")
        handler.wfile.flush()
        release.wait(0.01)


class RequestDeadlineTests(unittest.TestCase):
    def setUp(self):
        from core import model_health, providers, storage

        # Keep filesystem/keyring latency out of subsecond transport deadlines.
        # Exercise the actual model admission checks against an empty profile.
        profile = providers.ProviderConfig("openrouter", "offline", "Test",
                                           services.config.OPENROUTER_ENDPOINT, "offline-dummy")
        self.enterContext(mock.patch.object(providers, "current_config", return_value=profile))
        self.enterContext(mock.patch.object(storage, "get_setting",
                                           side_effect=lambda key, default=None, **kwargs: default))
        self.enterContext(mock.patch.object(model_health, "record_runtime_failure"))
        self.real_post = services.requests.post
        patch = mock.patch.object(services.requests, "post",
                                  side_effect=AssertionError("External HTTP is disabled in these tests"))
        self.post = patch.start()
        self.addCleanup(patch.stop)
        mandatory = mock.patch.object(services, "_NO_DISABLE_REASONING",
                                      {"recursive/flint-v1.0:free"})
        mandatory.start()
        self.addCleanup(mandatory.stop)

    def call(self, **kwargs):
        return services.chat_complete(MESSAGES, "offline-dummy", "nvidia/nemotron-3.5-super-vl:free", **kwargs)

    @contextmanager
    def loopback(self, action=drip):
        with local_http(action) as (url, release, finished):
            def post(endpoint, **kwargs):
                self.assertEqual(endpoint, services.config.OPENROUTER_ENDPOINT)
                kwargs["proxies"] = {"http": "", "https": ""}
                return self.real_post(url, **kwargs)

            self.post.side_effect = post
            yield release, finished

    def test_complete_transport_buffers_but_does_not_enable_sse(self):
        r = response(completion(content=[{"text": "café"}, {"text": " answer"}],
                                reasoning="private thoughts"))
        self.post.return_value = r
        self.post.side_effect = None
        stats = {}
        out = self.call(stats=stats, exclude_reasoning=False)
        self.assertEqual(out, "café answer")
        self.assertTrue(self.post.call_args.kwargs["stream"])
        self.assertNotIn("stream", self.post.call_args.kwargs["json"])
        self.assertEqual(stats["finish"], "stop")
        self.assertEqual(stats["reasoning_text"], "private thoughts")
        self.assertEqual(stats["reasoning_len"], len("private thoughts"))
        self.assertEqual(stats["usage"], {"prompt": 10, "completion": 20,
                                          "reasoning": 3, "total": 20,
                                          "usage_complete": True,
                                          "request_id": stats["request_receipts"][0]["request_id"],
                                          "model": "actual/model"})
        self.assertEqual(stats["http_attempts"], 1)
        self.assertEqual(stats["response_bytes"], len(r.content))
        r.close.assert_called_once()

    def test_slow_drip_obeys_absolute_deadline_and_releases_worker(self):
        slots = threading.BoundedSemaphore(1)
        with mock.patch.object(services, "_COMPLETE_HTTP_SLOTS", slots), self.loopback():
            stats = {}
            start = time.monotonic()
            with self.assertRaises(services.RequestDeadlineExceeded):
                self.call(timeout=(1, 5), deadline=start + 0.18, stats=stats)
            self.assertLess(time.monotonic() - start, 0.7)
            self.assertTrue(stats["timed_out"])
            self.assertEqual(stats["http_attempts"], 1)
            # Acquiring its sole slot proves the actual urllib3 reader exited;
            # returning quickly while leaving a reader behind is insufficient.
            self.assertTrue(slots.acquire(timeout=1))
            slots.release()

    def test_timeout_pair_also_bounds_total_drip_duration(self):
        with self.loopback():
            stats = {}
            start = time.monotonic()
            with self.assertRaises(services.RequestDeadlineExceeded):
                self.call(timeout=(0.12, 0.12), stats=stats)
            self.assertLess(time.monotonic() - start, 0.75)
            self.assertTrue(stats["timed_out"])

    def test_should_stop_interrupts_blocked_body_and_closes_reader(self):
        stop = threading.Event()
        slots = threading.BoundedSemaphore(1)
        with mock.patch.object(services, "_COMPLETE_HTTP_SLOTS", slots), self.loopback():
            timer = threading.Timer(0.12, stop.set)
            timer.start()
            try:
                stats = {}
                start = time.monotonic()
                with self.assertRaises(services.RequestCancelled):
                    self.call(timeout=(1, 5), should_stop=stop.is_set, stats=stats)
                self.assertLess(time.monotonic() - start, 0.65)
                self.assertTrue(stats["stopped"])
                self.assertTrue(slots.acquire(timeout=1))
                slots.release()
            finally:
                timer.cancel()
                timer.join(1)

    def test_cancel_before_post_consumes_no_http_attempt(self):
        stats = {}
        with self.assertRaises(services.RequestCancelled):
            self.call(should_stop=lambda: True, stats=stats)
        self.post.assert_not_called()
        self.assertEqual(stats["http_attempts"], 0)
        self.assertTrue(stats["stopped"])

    def test_expired_deadline_consumes_no_http_attempt(self):
        stats = {}
        with self.assertRaises(services.RequestDeadlineExceeded):
            self.call(deadline=time.monotonic() - 1, stats=stats)
        self.post.assert_not_called()
        self.assertEqual(stats["http_attempts"], 0)

    def test_default_timeout_cannot_be_extended_by_later_deadline(self):
        with self.loopback():
            start = time.monotonic()
            with self.assertRaises(services.RequestDeadlineExceeded):
                self.call(timeout=(0.1, 0.1), deadline=start + 10)
            self.assertLess(time.monotonic() - start, 0.7)

    def test_mandatory_reasoning_reserves_each_retry_and_preserves_stats(self):
        first = response({"error": {"message": "Reasoning is mandatory and cannot be disabled"}}, 400)
        second = response(completion())
        self.post.side_effect = [first, second]
        reserve = mock.Mock()
        stats = {}
        self.assertEqual(self.call(stats=stats, before_retry=reserve), "answer")
        self.assertEqual(self.post.call_count, 2)
        reserve.assert_called_once_with()
        self.assertEqual(self.post.call_args_list[0].kwargs["json"]["reasoning"]["effort"], "none")
        self.assertEqual(self.post.call_args_list[1].kwargs["json"]["reasoning"]["effort"], "low")
        self.assertEqual(stats["http_attempts"], 2)
        self.assertTrue(stats["mandatory_reasoning_retried"])
        self.assertEqual(stats["usage"]["completion"], 20)
        self.assertEqual(len(stats["usage_attempts"]), 1)
        first.close.assert_called_once()
        second.close.assert_called_once()

    def test_failed_retry_reservation_never_posts_unaccounted_request(self):
        first = response({"error": {"message": "Reasoning is mandatory"}}, 400)
        self.post.side_effect = [first]
        reserve = mock.Mock(side_effect=RuntimeError("Request cap exhausted"))
        stats = {}
        with self.assertRaisesRegex(RuntimeError, "Request cap exhausted"):
            self.call(stats=stats, before_retry=reserve)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(stats["http_attempts"], 1)
        first.close.assert_called_once()

    def test_empty_retry_keeps_all_usage_but_refreshes_final_reasoning(self):
        first = response(completion(content=None, reasoning="old reasoning", finish="length", tokens=300))
        second = response(completion(reasoning="new", tokens=40))
        self.post.side_effect = [first, second]
        reserve = mock.Mock()
        stats = {}
        self.assertEqual(self.call(max_tokens=100, stats=stats, exclude_reasoning=False,
                                   before_retry=reserve), "answer")
        reserve.assert_called_once_with()
        self.assertEqual([c.kwargs["json"]["max_tokens"] for c in self.post.call_args_list], [100, 200])
        self.assertTrue(stats["retried"])
        self.assertEqual(stats["reasoning_text"], "new")
        self.assertEqual(stats["reasoning_len"], 3)
        self.assertEqual(stats["usage"]["completion"], 40)
        self.assertEqual([u["completion"] for u in stats["usage_attempts"]], [300, 40])

    def test_empty_200_has_bounded_shape_and_redacted_provider_error_details(self):
        api_key = "offline-secret-credential"
        payload = {
            "choices": [],
            "error": {
                "code": 502,
                "type": "upstream_failure",
                "message": (f"Provider rejected Bearer {api_key}; api_key=another-secret; "
                            "token=secret-token; sk-or-v1-privatecredential " + "x" * 4000),
                "metadata": {"raw": "must-not-retain-raw-body " + api_key + "x" * 4000},
            },
        }
        self.post.side_effect = [response(payload)]
        stats = {}
        with self.assertRaisesRegex(RuntimeError, r"provider side \(502\)"):
            services.chat_complete(MESSAGES, api_key, "nvidia/nemotron-3.5-super-vl:free", stats=stats,
                                   retry_on_empty=False)
        diag = stats["empty_response_diagnostics"][0]
        self.assertEqual(diag["http_status"], 200)
        self.assertEqual(diag["choices_type"], "list")
        self.assertEqual(diag["choices_count"], 0)
        self.assertEqual(diag["first_choice_type"], "missing")
        self.assertEqual(diag["message_type"], "NoneType")
        self.assertEqual(diag["content_type"], "NoneType")
        self.assertEqual(diag["error_code"], "502")
        self.assertEqual(diag["error_type"], "upstream_failure")
        self.assertTrue(diag["error_present"])
        self.assertLessEqual(len(diag["error_message"]), 240)
        saved = json.dumps(diag)
        self.assertLess(len(saved), 1500)
        for secret in (api_key, "another-secret", "secret-token", "sk-or-v1-privatecredential",
                       "must-not-retain-raw-body", "metadata"):
            self.assertNotIn(secret, saved)
        self.assertIn("[redacted]", saved)
        self.assertEqual(stats["provider_error"]["code"], 502)
        self.assertNotIn(api_key, json.dumps(stats["provider_error"]))

    def test_rate_limit_keeps_retry_after_header_and_one_unknown_receipt(self):
        r = response({"error": {"message": "busy"}}, status=429)
        r.headers["Retry-After"] = "45"
        self.post.side_effect = [r]
        stats = {}
        with self.assertRaises(services.ProviderRateLimitError) as raised:
            self.call(stats=stats)
        self.assertEqual(raised.exception.retry_after, 45)
        self.assertEqual(stats["http_attempts"], 1)
        self.assertFalse(stats["request_receipts"][0]["usage_complete"])

    def test_http_200_embedded_rate_limit_is_an_error_even_with_partial_content(self):
        payload = completion(content="An incomplete answer")
        payload["error"] = {"code": "429", "message": "upstream rate limit"}
        r = response(payload)
        r.headers["Retry-After"] = "35"
        self.post.side_effect = [r]
        stats = {}
        with self.assertRaises(services.ProviderRateLimitError) as raised:
            self.call(stats=stats)
        self.assertEqual(raised.exception.retry_after, 35)
        self.assertEqual(stats["provider_error"]["code"], 429)
        self.assertEqual(stats["http_attempts"], 1)

    def test_empty_diagnostics_do_not_retain_reasoning_refusal_or_tool_bodies(self):
        payload = completion(content=None, reasoning="private-reasoning " * 100, finish="tool_calls")
        payload["choices"][0]["message"].update({
            "refusal": "private-refusal", "tool_calls": [{"arguments": "private-tool-body"}],
        })
        self.post.side_effect = [response(payload)]
        stats = {}
        with self.assertRaisesRegex(RuntimeError, "only thought"):
            self.call(stats=stats, retry_on_empty=False)
        diag = stats["empty_response_diagnostics"][0]
        self.assertTrue(diag["refusal_present"])
        self.assertEqual(diag["tool_calls_count"], 1)
        self.assertEqual(diag["finish"], "tool_calls")
        self.assertEqual(diag["reasoning_tokens"], 3)
        saved = json.dumps(diag)
        for private in ("private-reasoning", "private-refusal", "private-tool-body"):
            self.assertNotIn(private, saved)
        self.assertEqual(stats["reasoning_text"], "")

    def test_malformed_empty_choice_shapes_are_diagnosed_not_crashed(self):
        for choices in (None, {}, "wrong-shape", [None], [{"message": []}]):
            with self.subTest(choices=choices):
                self.post.side_effect = [response({"choices": choices})]
                stats = {}
                with self.assertRaisesRegex(RuntimeError, "AI returned no content"):
                    self.call(stats=stats, retry_on_empty=False)
                self.assertEqual(len(stats["empty_response_diagnostics"]), 1)
                self.assertEqual(stats["empty_response_diagnostics"][0]["choices_type"],
                                 type(choices).__name__)

    def test_empty_diagnostics_survive_successful_retry_and_remain_capped(self):
        self.post.side_effect = [response(completion(content=None, finish="length")),
                                 response(completion())]
        stats = {}
        self.assertEqual(self.call(stats=stats), "answer")
        self.assertEqual(len(stats["empty_response_diagnostics"]), 1)
        self.assertEqual(stats["empty_response_diagnostics"][0]["http_attempt"], 1)
        self.assertEqual(stats["empty_response_diagnostics"][0]["finish"], "length")
        self.post.side_effect = [response(completion(content=None, finish="length")),
                                 response(completion(content=None))]
        with self.assertRaisesRegex(RuntimeError, "AI returned no content"):
            self.call(stats=stats)
        self.assertEqual(len(stats["empty_response_diagnostics"]), 2)
        self.assertEqual([d["http_attempt"] for d in stats["empty_response_diagnostics"]], [1, 2])

    def test_successful_reply_has_no_empty_diagnostic(self):
        self.post.side_effect = [response(completion())]
        stats = {}
        self.assertEqual(self.call(stats=stats), "answer")
        self.assertEqual(stats["empty_response_diagnostics"], [])

    def test_preseeded_flint_never_omits_reasoning_on_empty_retry(self):
        self.post.side_effect = [response(completion(content=None, finish="length")),
                                 response(completion())]
        reserve = mock.Mock()
        out = services.chat_complete(MESSAGES, "offline-dummy", "recursive/flint-v1.0:free",
                                     before_retry=reserve)
        self.assertEqual(out, "answer")
        self.assertEqual([c.kwargs["json"]["reasoning"]["effort"] for c in self.post.call_args_list],
                         ["low", "low"])
        reserve.assert_called_once_with()

    def test_crew_empty_retry_disabled_still_retains_usage(self):
        self.post.side_effect = [response(completion(content=None, finish="length"))]
        stats = {}
        reserve = mock.Mock()
        with self.assertRaisesRegex(RuntimeError, "AI returned no content"):
            self.call(retry_on_empty=False, stats=stats, before_retry=reserve)
        self.assertEqual(self.post.call_count, 1)
        reserve.assert_not_called()
        self.assertEqual(stats["usage"]["completion"], 20)

    def test_retry_does_not_reset_absolute_deadline(self):
        self.post.side_effect = [response({"error": {"message": "Reasoning is mandatory"}}, 400),
                                 response(completion())]
        stats = {}
        # Simulate cooperative quota waiting consuming the remaining allowance.
        def reserve():
            threading.Event().wait(0.14)

        start = time.monotonic()
        with self.assertRaises(services.RequestDeadlineExceeded):
            self.call(deadline=start + 0.1, before_retry=reserve, stats=stats)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(stats["http_attempts"], 1)
        self.assertTrue(stats["timed_out"])

    def test_stop_between_reservation_and_retry_prevents_extra_post(self):
        self.post.side_effect = [response({"error": {"message": "Reasoning is mandatory"}}, 400)]
        stop = threading.Event()
        with self.assertRaises(services.RequestCancelled):
            self.call(should_stop=stop.is_set, before_retry=stop.set)
        self.assertEqual(self.post.call_count, 1)

    def test_uninterruptible_header_transports_cannot_grow_reader_count(self):
        release = threading.Event()
        slots = threading.BoundedSemaphore(2)
        closed = [threading.Event(), threading.Event()]
        rs = [response(completion()), response(completion())]
        for r, event in zip(rs, closed):
            r.close.side_effect = event.set
        lock = threading.Lock()
        calls = []

        def stuck_post(*_args, **_kwargs):
            with lock:
                i = len(calls)
                calls.append(i)
            release.wait(3)
            return rs[i]

        self.post.side_effect = stuck_post
        with mock.patch.object(services, "_COMPLETE_HTTP_SLOTS", slots):
            try:
                for _ in range(2):
                    with self.assertRaises(services.RequestDeadlineExceeded):
                        self.call(deadline=time.monotonic() + 0.08)
                stats = {}
                with self.assertRaises(services.RequestDeadlineExceeded):
                    self.call(deadline=time.monotonic() + 0.08, stats=stats)
                self.assertEqual(len(calls), 2)
                self.assertEqual(stats["http_attempts"], 0)
                # Saturated-slot wait also remains cancellable.
                with self.assertRaises(services.RequestCancelled):
                    self.call(should_stop=lambda: True)
            finally:
                release.set()
                for event in closed:
                    self.assertTrue(event.wait(1), "late response was not closed")
                self.assertTrue(slots.acquire(timeout=1))
                self.assertTrue(slots.acquire(timeout=1))
                slots.release()
                slots.release()

    def test_caps_content_length_and_decompressed_body(self):
        with mock.patch.object(services, "MAX_MODEL_RESPONSE_BYTES", 128):
            for declared in ("129", "invalid", "0"):
                with self.subTest(content_length=declared):
                    r = response({"large": "x" * 256})
                    r.headers["Content-Length"] = declared
                    self.post.side_effect = [r]
                    with self.assertRaisesRegex(RuntimeError, "response byte limit"):
                        self.call()
                    r.close.assert_called_once()

    def test_deadline_interrupts_json_decoding_without_late_stats_mutation(self):
        started = threading.Event()
        release = threading.Event()
        closed = threading.Event()
        r = response(completion())
        r.close.side_effect = closed.set

        def blocked_json():
            started.set()
            release.wait(2)
            return completion()

        r.json = blocked_json
        self.post.side_effect = [r]
        stats = {}
        try:
            with self.assertRaises(services.RequestDeadlineExceeded):
                self.call(deadline=time.monotonic() + 0.1, stats=stats)
            self.assertTrue(started.is_set())
            self.assertNotIn("usage", stats)
        finally:
            release.set()
            self.assertTrue(closed.wait(1))
        self.assertEqual(stats["usage_attempts"], [])

    def test_cancel_during_headers_discards_and_closes_late_response(self):
        stop = threading.Event()
        release = threading.Event()
        closed = threading.Event()
        r = response(completion())
        r.close.side_effect = closed.set

        def blocked_post(*_args, **_kwargs):
            stop.set()
            release.wait(2)
            return r

        self.post.side_effect = blocked_post
        stats = {}
        try:
            with self.assertRaises(services.RequestCancelled):
                self.call(should_stop=stop.is_set, stats=stats)
            self.assertTrue(stats["stopped"])
            self.assertNotIn("usage", stats)
        finally:
            release.set()
            self.assertTrue(closed.wait(1))
        self.assertEqual(stats["usage_attempts"], [])

    def test_retry_after_empty_response_shares_remaining_deadline(self):
        self.post.side_effect = [response(completion(content=None, finish="length")),
                                 response(completion())]
        stats = {}
        def reserve():
            threading.Event().wait(0.12)

        with self.assertRaises(services.RequestDeadlineExceeded):
            self.call(deadline=time.monotonic() + 0.08, stats=stats, before_retry=reserve)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(len(stats["usage_attempts"]), 1)

    def test_real_gzip_body_is_capped_after_decompression(self):
        compressed = gzip.compress(b" " * 4096)
        self.assertLess(len(compressed), 128)

        def compressed_body(handler, _release):
            handler.send_response(200)
            handler.send_header("Content-Encoding", "gzip")
            handler.send_header("Content-Length", str(len(compressed)))
            handler.end_headers()
            handler.wfile.write(compressed)
            handler.wfile.flush()

        with self.loopback(compressed_body), mock.patch.object(services, "MAX_MODEL_RESPONSE_BYTES", 128):
            with self.assertRaisesRegex(RuntimeError, "response byte limit"):
                self.call(timeout=(1, 1))

    def test_error_body_is_capped_before_reasoning_negotiation(self):
        r = response({"error": "Reasoning is mandatory " + "x" * 500}, 400)
        self.post.side_effect = [r]
        reserve = mock.Mock()
        with mock.patch.object(services, "MAX_MODEL_RESPONSE_BYTES", 128):
            with self.assertRaisesRegex(RuntimeError, "response byte limit"):
                self.call(before_retry=reserve)
        reserve.assert_not_called()
        self.assertEqual(self.post.call_count, 1)
        r.close.assert_called_once()

    def test_malformed_json_and_http_errors_close_responses(self):
        for status, body in ((200, b"not-json"), (429, b"busy")):
            with self.subTest(status=status):
                r = response({}, status)
                r._content = body
                self.post.side_effect = [r]
                with self.assertRaises(Exception) as raised:
                    self.call()
                if status == 429:
                    self.assertIn("429", str(raised.exception))
                else:
                    self.assertIsInstance(raised.exception, services.requests.exceptions.JSONDecodeError)
                r.close.assert_called_once()

    def test_raw_chunked_failure_is_not_masked(self):
        def incomplete(handler, _release):
            handler.send_response(200)
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            handler.wfile.write(b"10\r\nshort")
            handler.wfile.flush()

        with self.loopback(incomplete):
            with self.assertRaises(services.requests.exceptions.ChunkedEncodingError):
                self.call(timeout=(1, 1))

    def test_existing_buffered_post_fake_remains_compatible(self):
        class BufferedFake:
            status_code = 200
            text = json.dumps(completion())

            def json(self):
                return completion()

        with mock.patch.object(services, "_post", return_value=BufferedFake()):
            self.assertEqual(self.call(), "answer")
        self.post.assert_not_called()

    def test_scalar_timeout_is_finite_and_remains_compatible(self):
        self.post.side_effect = [response(completion())]
        self.assertEqual(self.call(timeout=2), "answer")
        connect, read = self.post.call_args.kwargs["timeout"]
        self.assertGreater(connect, 0)
        self.assertLessEqual(connect, 2)
        self.assertGreater(read, 0)
        self.assertLessEqual(read, 2)

    def test_invalid_timeouts_fail_without_network(self):
        for timeout in (None, 0, -1, (1, None), (1, float("inf")), (1,), (1, 2, 3), (1e308, 1e308)):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.call(timeout=timeout)
        with self.assertRaises(ValueError):
            self.call(deadline=float("inf"))
        self.post.assert_not_called()

    def test_stream_utf8_finish_and_done_cleanup_are_preserved(self):
        text = "Café évidence"
        data = ("data: " + json.dumps({"choices": [{"delta": {"content": [{"text": text}]},
                                                    "finish_reason": "length"}]}, ensure_ascii=False)
                + "\n\ndata: [DONE]\n\n").encode("utf-8")
        r = response({})
        # Deliberately split every multibyte UTF-8 character across chunks.
        r.iter_content = lambda **_kwargs: (data[i:i + 1] for i in range(len(data)))
        self.post.side_effect = [r]
        stats = {}
        out = list(services.chat_stream(MESSAGES, "offline-dummy", "nvidia/nemotron-3.5-super-vl:free", stats=stats))
        self.assertEqual(out[-1], text)
        self.assertEqual(stats["finish"], "length")
        self.assertTrue(self.post.call_args.kwargs["json"]["stream"])
        r.close.assert_called_once()

    def test_stream_mandatory_reasoning_retry_closes_both_transports(self):
        first = response({"error": "Reasoning is mandatory"}, 400)
        second = response({})
        second.iter_content = lambda **_kwargs: iter([
            b'data: {"choices":[{"delta":{"content":"answer"}}]}\n\n',
            b"data: [DONE]\n\n"])
        self.post.side_effect = [first, second]
        self.assertEqual(list(services.chat_stream(MESSAGES, "offline-dummy", "nvidia/nemotron-3.5-super-vl:free"))[-1], "answer")
        self.assertEqual(self.post.call_count, 2)
        first.close.assert_called_once()
        second.close.assert_called_once()
        self.assertEqual(self.post.call_args.kwargs["json"]["reasoning"]["effort"], "low")

    def test_stream_generator_close_releases_response(self):
        r = response({})
        r.iter_content = lambda **_kwargs: iter([
            b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n', b"unused"])
        self.post.side_effect = [r]
        gen = services.chat_stream(MESSAGES, "offline-dummy", "nvidia/nemotron-3.5-super-vl:free")
        self.assertEqual(next(gen), "partial")
        gen.close()
        r.close.assert_called_once()

    def test_stream_byte_cap_also_closes_response(self):
        r = response({})
        r.iter_content = lambda **_kwargs: iter([b" " * 129])
        self.post.side_effect = [r]
        with mock.patch.object(services, "MAX_MODEL_RESPONSE_BYTES", 128):
            with self.assertRaisesRegex(RuntimeError, "response byte limit"):
                list(services.chat_stream(MESSAGES, "offline-dummy", "nvidia/nemotron-3.5-super-vl:free"))
        r.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
