"""Provider profiles, bounded model discovery and per-run role assignments."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from urllib.parse import urlsplit

from . import storage


@dataclass(frozen=True)
class ProviderConfig:
    kind: str
    profile_id: str
    name: str
    endpoint: str
    api_key: str = field(repr=False)
    model: str = ""
    models: dict = field(default_factory=dict)
    role_models: dict = field(default_factory=dict)
    token_parameter: str = "max_tokens"

    @property
    def recipient(self) -> str:
        if self.kind == "openrouter":
            return "openrouter"
        return "custom:" + hashlib.sha256(self.endpoint.encode()).hexdigest()[:24]

    def public(self) -> dict:
        """Checkpoint identity; credentials never leave the local profile store."""
        return {"kind": self.kind, "profile_id": self.profile_id, "name": self.name,
                "endpoint": self.endpoint, "recipient": self.recipient,
                "model": self.model, "models": self.models,
                "token_parameter": self.token_parameter}

    def require_model(self, model: str, *, vision: bool = False):
        from .model_policy import require_free_model
        if self.kind == "openrouter":
            return require_free_model(model, vision=vision)
        if not isinstance(model, str) or model not in self.models:
            raise ValueError("Select or discover this model in the custom provider profile first.")
        row = self.models[model]
        if vision and not row["vision"]:
            raise ValueError("The custom model has no declared vision capability.")
        from .budget import ModelInfo
        return ModelInfo(model, row["name"], row["context"], row["max_output"],
                         vision=row["vision"])


def _limit(value, fallback: int, minimum: int, maximum: int) -> int:
    if value is None or value == "":
        value = fallback
    if isinstance(value, bool):
        raise ValueError("Model token limits must be positive integers.")
    try:
        result = int(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("Model token limits must be positive integers.") from exc
    if not minimum <= result <= maximum:
        raise ValueError(f"Model token limit must be between {minimum} and {maximum}.")
    return result


def model_record(row, *, context=128000, max_output=8192) -> dict:
    if not isinstance(row, dict):
        raise ValueError("Invalid custom model record.")
    mid = row.get("id")
    if not isinstance(mid, str) or not mid.strip() or mid != mid.strip() or len(mid) > 256:
        raise ValueError("An exact nonempty model ID is required.")
    if any(ord(c) < 32 for c in mid):
        raise ValueError("Model ID contains control characters.")
    ctx = _limit(row.get("context"), context, 1024, 4_000_000)
    out = _limit(row.get("max_output"), max_output, 128, 1_000_000)
    return {"id": mid, "name": str(row.get("name") or mid)[:256],
            "context": ctx, "max_output": min(out, ctx),
            "vision": row.get("vision") is True,
            "metadata_source": str(row.get("metadata_source", "manual"))[:64]}


def profile_config(profile: dict) -> ProviderConfig:
    from .model_policy import custom_chat_endpoint
    endpoint = custom_chat_endpoint(profile.get("base_url", ""))
    context = _limit(profile.get("context"), 128000, 1024, 4_000_000)
    output = _limit(profile.get("max_output"), 8192, 128, 1_000_000)
    rows = profile.get("models") or []
    if not isinstance(rows, list) or len(rows) > 4096:
        raise ValueError("Custom provider models must be a bounded list.")
    models = {}
    for row in rows:
        record = model_record(row, context=context, max_output=output)
        if record["id"] in models:
            raise ValueError("Duplicate custom model ID.")
        models[record["id"]] = record
    selected = str(profile.get("model") or "").strip()
    if selected and selected not in models:
        models[selected] = model_record({"id": selected}, context=context, max_output=output)
    token_parameter = profile.get("token_parameter", "max_tokens")
    if token_parameter not in {"max_tokens", "max_completion_tokens"}:
        raise ValueError("Unsupported completion-token parameter.")
    overrides = profile.get("role_models") or {}
    if not isinstance(overrides, dict):
        raise ValueError("Role model assignments must be an object.")
    for role, pool in overrides.items():
        if (not isinstance(role, str) or not isinstance(pool, list) or not pool
                or any(mid not in models for mid in pool)):
            raise ValueError("Role assignments must refer to models in this provider profile.")
    return ProviderConfig("custom", str(profile.get("id") or "legacy"),
        str(profile.get("name") or "Custom API")[:120], endpoint,
        str(profile.get("api_key") or ""), selected, models, overrides, token_parameter)


def review_config(receipt: dict | None) -> ProviderConfig:
    """Read historical provider metadata without loading credentials or discovering models."""
    from . import config
    saved = receipt or {}
    return ProviderConfig(
        kind=saved.get("kind", "openrouter"), profile_id=saved.get("profile_id", "openrouter"),
        name=saved.get("name", "OpenRouter"), endpoint=saved.get("endpoint", config.OPENROUTER_ENDPOINT),
        api_key="", model=saved.get("model", ""), models=saved.get("models", {}),
        token_parameter=saved.get("token_parameter", "max_tokens"),
    )


def current_config() -> ProviderConfig:
    if storage.get_api_provider() == "custom":
        return profile_config(storage.get_custom_api_profile())
    from . import config
    from .model_policy import require_endpoint
    require_endpoint(config.OPENROUTER_ENDPOINT)
    return ProviderConfig("openrouter", "openrouter", "OpenRouter", config.OPENROUTER_ENDPOINT,
                          storage.get_openrouter_api_key(), storage.get_model())


def check_ready(config: ProviderConfig) -> None:
    if not config.api_key and not (config.kind == "custom" and
            urlsplit(config.endpoint).hostname in {"localhost", "127.0.0.1", "::1"}):
        raise ValueError("The selected provider needs an API key in Settings.")
    if not config.model:
        raise ValueError("Select a model in Settings first.")
    config.require_model(config.model)


def role_plan(config: ProviderConfig) -> dict[str, list[str]]:
    """Heuristic scheduling, not a claim about measured model quality."""
    from .budget import ROLE_MODELS
    if config.kind == "openrouter":
        return {role: list(pool) for role, pool in ROLE_MODELS.items()}
    if not config.models:
        raise ValueError("Discover models or enter a custom model ID first.")
    writing = {"writer", "reporter", "synthesize", "synthesizer", "deep_reader", "polish"}
    reasoning = {"manager", "planner", "critic", "analyst", "analyzer", "idea",
                 "reviewer", "verifier", "evidence", "judge", "reflection", "polish_reviewer"}
    fast = {"search", "extract", "data", "taxonomy"}

    def score(mid, role):
        row = config.models[mid]
        name = (mid + " " + row["name"]).lower()
        code = any(s in name for s in ("coder", "code", "codestral", "devstral"))
        think = any(s in name for s in ("reason", "thinking", "deepseek-r", "qwq", "o3", "o4"))
        quick = any(s in name for s in ("mini", "flash", "small", "lite", "fast", "haiku"))
        specialist = (4 * code if role in {"coder", "runner"} else
                      4 * think if role in reasoning else 4 * quick if role in fast else 0)
        capacity = ((row["max_output"], row["context"]) if role in writing else
                    (row["context"], row["max_output"]) if role in reasoning else (0, 0))
        return (specialist, *capacity, mid == config.model)

    plan = {}
    for role in ROLE_MODELS:
        ranked = sorted(config.models, key=lambda mid: score(mid, role), reverse=True)
        explicit = config.role_models.get(role, [])
        plan[role] = list(dict.fromkeys(explicit + ranked))[:max(3, len(explicit))]
    # Prefer a second reader when similarly capable models exist; one model can
    # still execute every role with independent task prompts and state.
    writer = plan.get("writer", [None])[0]
    if "reviewer" not in config.role_models and len(plan.get("reviewer", [])) > 1:
        pool = plan["reviewer"]
        if pool[0] == writer and score(pool[1], "reviewer")[:1] == score(pool[0], "reviewer")[:1]:
            pool[0], pool[1] = pool[1], pool[0]
    return plan


def discover_models(config: ProviderConfig, *, get=None) -> list[dict]:
    """Read /models only. Never probe models or follow redirects with a key."""
    if config.kind != "custom":
        raise ValueError("Use the validated free-catalog scanner for OpenRouter.")
    import requests
    url = config.endpoint.removesuffix("/chat/completions") + "/models"
    headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
    response = (get or requests.get)(url, headers=headers, timeout=(10, 30),
                                    allow_redirects=False, stream=True)
    try:
        if response.status_code != 200:
            raise ValueError(f"Model discovery returned HTTP {response.status_code}. Enter model IDs manually if /models is unavailable.")
        raw = bytearray()
        for chunk in response.iter_content(65536):
            raw.extend(chunk)
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError("Model catalog exceeds the response size limit.")
        body = json.loads(raw)
    finally:
        response.close()
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list) or len(rows) > 4096:
        raise ValueError("Expected an OpenAI-compatible /models response with a data list.")
    result = {}
    default = config.models.get(config.model) or {"context": 128000, "max_output": 8192}
    for item in rows:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        mid = item["id"]
        modality = item.get("type", "")
        if (modality in {"embedding", "rerank", "audio", "image"}
                or any(s in mid.lower() for s in ("embedding", "embed-", "rerank", "whisper", "tts-", "dall-e"))):
            continue
        top = item.get("top_provider") or {}
        architecture = item.get("architecture") or {}
        modalities = architecture.get("input_modalities") or []
        record = {"id": mid, "name": item.get("name", mid),
                  "context": item.get("context_length") or item.get("context_window") or item.get("max_model_len"),
                  "max_output": item.get("max_output_tokens") or item.get("max_completion_tokens") or top.get("max_completion_tokens"),
                  "vision": item.get("vision") is True or "image" in modalities,
                  "metadata_source": "provider" if item.get("context_length") or item.get("context_window") else "profile defaults"}
        try:
            record = model_record(record, context=default["context"], max_output=default["max_output"])
        except ValueError:
            continue
        result[mid] = record
    if not result:
        raise ValueError("No chat models found. Enter the provider's model IDs manually.")
    return list(result.values())
