"""Lightweight two-tier LLM router inspired by AI-Researcher (LiteLLM + Pydantic v2).

Key design patterns adopted:
- Two-tier model routing (`cheap_model` for screening/triage/analysis, `strong_model`
  for methodology, experiment design, full report writing, and revision).
- Emulated structured-output fallback: extracts JSON from fenced/raw responses, validates
  with Pydantic v2, and runs at most one bounded repair turn on schema mismatch.
- Context truncation guard and strict request/token budget enforcement.
- Pure Python (no PySide6, no benchmark imports) with injectable transport for offline tests.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .workflow_v1 import BudgetSnapshot

TModel = TypeVar("TModel", bound=BaseModel)


class ModelTier(str, Enum):
    CHEAP = "cheap"
    STRONG = "strong"


class RouterError(RuntimeError):
    """Base error for LLMRouter."""


class RouterBudgetExceeded(RouterError):
    """Raised when request or token budget is exhausted."""


class RouterCancelled(RouterError):
    """Raised when execution is cancelled before dispatch."""


class RouterStructuredOutputError(RouterError):
    """Raised when model output cannot satisfy the target Pydantic schema."""


class RouterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cheap_model: str = Field(default="openrouter/google/gemini-2.0-flash-exp:free", min_length=1)
    strong_model: str = Field(default="openrouter/deepseek/deepseek-r1:free", min_length=1)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    timeout_s: float = Field(default=120.0, gt=0.0)
    max_input_chars: int = Field(default=48_000, ge=2_000)
    max_repair_attempts: int = Field(default=1, ge=0, le=2)
    api_key: str = Field(default="", repr=False, exclude=True)
    max_requests: int = Field(default=40, ge=1)
    max_tokens: int = Field(default=500_000, ge=1_000)
    api_base: str = ""


@dataclass(frozen=True)
class LLMCallResult:
    model: str
    tier: ModelTier
    content: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    usage_complete: bool


def _extract_json_block(text: str) -> str:
    """Extract a JSON object from raw text or a fenced ```json ... ``` block."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Empty model response.")
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        return raw[start : end + 1].strip()
    return raw


def _truncate_messages(messages: list[dict[str, str]], max_chars: int) -> list[dict[str, str]]:
    """Keep system prompt intact and trim oversized user context from the middle."""
    trimmed: list[dict[str, str]] = []
    for msg in messages:
        content = str(msg.get("content", ""))
        if msg.get("role") != "system" and len(content) > max_chars:
            keep_head = max_chars // 2
            keep_tail = max_chars - keep_head - 48
            content = (
                content[:keep_head]
                + "\n\n[... truncated for context window ...]\n\n"
                + content[-max(0, keep_tail):]
            )
        trimmed.append({"role": str(msg.get("role", "user")), "content": content})
    return trimmed


def litellm_transport(
    model: str,
    messages: list[dict[str, str]],
    *,
    temperature: float,
    timeout_s: float,
    api_key: str = "",
    api_base: str = "",
    json_mode: bool = False,
) -> dict[str, Any]:
    """Default production transport backed by LiteLLM (lazy import)."""
    try:
        import litellm
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise RouterError("litellm is not installed. Run: pip install litellm") from exc

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "timeout": timeout_s,
    }
    if api_key:
        kwargs["api_key"] = api_key
    if api_base:
        kwargs["api_base"] = api_base
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    try:
        resp = litellm.completion(**kwargs)
    except Exception:
        if not json_mode:
            raise
        # Fallback for providers/free models that reject response_format=json_object
        kwargs.pop("response_format", None)
        resp = litellm.completion(**kwargs)

    choice = resp.choices[0]
    content = getattr(choice.message, "content", "") or ""
    usage = getattr(resp, "usage", None)
    prompt_tokens = getattr(usage, "prompt_tokens", None) if usage is not None else None
    completion_tokens = getattr(usage, "completion_tokens", None) if usage is not None else None
    total_tokens = getattr(usage, "total_tokens", None) if usage is not None else None
    if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
        total_tokens = prompt_tokens + completion_tokens
    return {
        "content": content,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "usage_complete": total_tokens is not None,
    }


TransportFn = Callable[..., dict[str, Any]]


class LLMRouter:
    """Routes calls to cheap/strong models while enforcing budget and schema contracts."""

    def __init__(
        self,
        config: RouterConfig | None = None,
        *,
        budget: BudgetSnapshot | None = None,
        transport: TransportFn | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        self.config = config or RouterConfig()
        self.budget = (budget or BudgetSnapshot(max_requests=self.config.max_requests,
                                                max_tokens=self.config.max_tokens)).model_copy(deep=True)
        self._transport = transport or litellm_transport
        self._should_stop = should_stop or (lambda: False)

    def model_for(self, tier: ModelTier) -> str:
        return self.config.strong_model if tier == ModelTier.STRONG else self.config.cheap_model

    def _preflight(self) -> None:
        if self._should_stop():
            raise RouterCancelled("Execution cancelled before LLM dispatch.")
        if self.budget.confirmed_http_attempts + self.budget.reserved_requests >= self.budget.max_requests:
            raise RouterBudgetExceeded(
                f"Request budget exhausted ({self.budget.confirmed_http_attempts}/{self.budget.max_requests})."
            )
        if (self.budget.actual_tokens or 0) + self.budget.reserved_tokens >= self.budget.max_tokens:
            raise RouterBudgetExceeded(
                f"Token budget exhausted ({self.budget.actual_tokens}/{self.budget.max_tokens})."
            )

    def _record_usage(self, raw: dict[str, Any]) -> tuple[int | None, int | None, int | None, bool]:
        self.budget.confirmed_http_attempts += 1
        prompt_t = raw.get("prompt_tokens")
        comp_t = raw.get("completion_tokens")
        total_t = raw.get("total_tokens")
        if total_t is None and isinstance(prompt_t, int) and isinstance(comp_t, int):
            total_t = prompt_t + comp_t
        usage_complete = bool(raw.get("usage_complete", total_t is not None)) and isinstance(total_t, int)
        if usage_complete and isinstance(total_t, int):
            self.budget.actual_tokens = (self.budget.actual_tokens or 0) + max(0, total_t)
        else:
            self.budget.usage_complete = False
        return (
            prompt_t if isinstance(prompt_t, int) else None,
            comp_t if isinstance(comp_t, int) else None,
            total_t if isinstance(total_t, int) else None,
            usage_complete,
        )

    def complete_text(
        self,
        *,
        system: str,
        user: str,
        tier: ModelTier = ModelTier.CHEAP,
        json_mode: bool = False,
    ) -> LLMCallResult:
        self._preflight()
        model = self.model_for(tier)
        messages = _truncate_messages(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            self.config.max_input_chars,
        )
        raw = self._transport(
            model,
            messages,
            temperature=self.config.temperature,
            timeout_s=self.config.timeout_s,
            api_key=self.config.api_key,
            api_base=self.config.api_base,
            json_mode=json_mode,
        )
        prompt_t, comp_t, total_t, usage_complete = self._record_usage(raw)
        return LLMCallResult(
            model=model,
            tier=tier,
            content=str(raw.get("content", "")),
            prompt_tokens=prompt_t,
            completion_tokens=comp_t,
            total_tokens=total_t,
            usage_complete=usage_complete,
        )

    def complete_structured(
        self,
        *,
        system: str,
        user: str,
        schema_cls: type[TModel],
        tier: ModelTier = ModelTier.CHEAP,
    ) -> tuple[TModel, LLMCallResult]:
        """Request JSON matching `schema_cls`, with 1 bounded repair retry on schema error."""
        schema_json = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False)
        sys_prompt = (
            f"{system.strip()}\n\n"
            "Respond ONLY with a valid JSON object strictly matching this JSON Schema:\n"
            f"{schema_json}"
        )
        last_error = ""
        last_result: LLMCallResult | None = None
        prompt = user

        for attempt in range(self.config.max_repair_attempts + 1):
            last_result = self.complete_text(
                system=sys_prompt,
                user=prompt,
                tier=tier,
                json_mode=True,
            )
            try:
                extracted = _extract_json_block(last_result.content)
                parsed = schema_cls.model_validate_json(extracted)
                return parsed, last_result
            except (ValueError, ValidationError) as exc:
                last_error = str(exc)
                if attempt >= self.config.max_repair_attempts:
                    break
                prompt = (
                    f"{user}\n\n"
                    "Your previous output failed JSON schema validation:\n"
                    f"{last_error}\n"
                    "Return ONLY a corrected JSON object matching the schema."
                )

        raise RouterStructuredOutputError(
            f"Model output failed validation for {schema_cls.__name__}."
        )
