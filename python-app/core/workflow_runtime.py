"""Bind the two workflow roles to the desktop's verified OpenRouter Free pool."""
from __future__ import annotations

import time

from . import budget, model_catalog, model_policy, providers, services, storage
from .content_safety import SOURCE_POLICY, check_content, check_output
from .llm_router import RouterBudgetExceeded, RouterCancelled, RouterConfig, RouterError
from .run_budget import prompt_upper_bound


def limits():
    def read(key, default, minimum, maximum):
        value = storage.get_setting(key, default)
        return value if type(value) is int and minimum <= value <= maximum else default

    return (read("workflow_requests", 40, 1, 500), read("workflow_tokens", 500_000, 1000, 5_000_000))


def settings_config():
    assignments = model_catalog.assignments()
    default = storage.get_model()
    requests, tokens = limits()
    if storage.get_api_provider() != "openrouter":
        raise ValueError("Select OpenRouter in Settings.")
    key = storage.get_openrouter_api_key()
    if not key:
        raise ValueError("Save an OpenRouter API key in Settings before starting.")
    cheap = assignments.get("reviewer", default)
    strong = assignments.get("writer", default)
    for mid in (cheap, strong):
        model_policy.require_free_model(mid)
    return RouterConfig(cheap_model=cheap, strong_model=strong, api_key=key,
                        max_requests=requests, max_tokens=tokens)


class DesktopTransport:
    """Use the existing metered HTTP path. Never retry a dispatch behind the router."""

    def __init__(self, config, stopped, check):
        self.config = config
        self.stopped = stopped
        self.check = check
        self.scope = storage.openrouter_quota_scope()

    def verify(self):
        if self.stopped():
            raise RouterCancelled("Stopped before sending.")
        self.check()
        if storage.openrouter_quota_scope() != self.scope or settings_config() != self.config:
            raise RouterError("Settings changed. Review the request again.")

    def __call__(self, model, messages, *, temperature, timeout_s, api_key, **kwargs):
        self.verify()
        provider = providers.current_config()
        if provider.kind != "openrouter" or provider.api_key != api_key:
            raise RouterError("The connection changed. Review the request again.")
        info = model_policy.require_free_model(model)
        messages = [dict(msg) for msg in messages]
        messages[0]["content"] = SOURCE_POLICY + "\n" + messages[0]["content"]
        check_content(messages, api_key)
        usage = self.engine.router.budget
        prompt = prompt_upper_bound(messages)
        remaining = usage.max_tokens - (usage.actual_tokens or 0) - usage.reserved_tokens
        output = min(4096, info.max_out, remaining - prompt, info.context - prompt)
        if output < 128:
            raise RouterBudgetExceeded("Not enough context or tokens for the next request.")
        deadline = time.monotonic() + timeout_s
        stats = {}
        reserved = False

        def before_post(_):
            nonlocal reserved
            self.verify()
            budget.BUDGET.wait_slot("crew", model, "workflow", should_stop=lambda:
                                    self.stopped() or time.monotonic() >= deadline, scope=self.scope)
            self.verify()
            usage.reserved_requests += 1
            usage.reserved_tokens += prompt + output
            reserved = True
            state = self.engine.active_state
            state.budget = usage.model_copy(deep=True)
            self.engine.store.save_state(state, event_kind="request_reserved")

        def no_retry():
            raise RouterError("The model requested another attempt. Review the model in Settings.")

        success = False
        try:
            content = services.chat_complete(
                messages, api_key, model, max_tokens=output, provider_config=provider, stats=stats,
                should_stop=self.stopped, retry_on_empty=False, deadline=deadline, timeout=(10, timeout_s),
                before_post=before_post, before_retry=no_retry, generation_options={"temperature": temperature},
            )
            check_output(content, api_key)
            if not content.strip() or stats.get("finish") == "length":
                raise RouterError("The model returned an incomplete answer.")
            success = True
        except Exception as exc:
            if self.stopped():
                raise RouterCancelled("Stopped.") from None
            if isinstance(exc, RouterError):
                raise
            raise RouterError("Request failed. Check the connection, model and quota in Settings.") from None
        finally:
            sent = stats.get("http_attempts", 0)
            receipt = stats.get("usage") or {}
            if reserved:
                usage.reserved_requests -= 1
                if not sent or receipt.get("usage_complete"):
                    usage.reserved_tokens -= prompt + output
            if sent:
                if not success:
                    usage.confirmed_http_attempts += sent
                    if receipt.get("usage_complete"):
                        usage.actual_tokens = (usage.actual_tokens or 0) + receipt["prompt"] + receipt["total"]
                    else:
                        usage.usage_complete = False
                budget.BUDGET.record(model, success, receipt.get("prompt", 0), receipt.get("total", 0),
                                     "workflow", scope=self.scope)
        return {"content": content, "prompt_tokens": receipt.get("prompt"),
                "completion_tokens": receipt.get("total"), "usage_complete": receipt.get("usage_complete", False)}
