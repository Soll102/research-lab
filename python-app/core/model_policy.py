"""Exact free-catalog authorization at the provider transport boundary."""
from __future__ import annotations

from . import budget
import copy
import json
import math
from urllib.parse import urlsplit

CHAT_ENDPOINT = 'https://openrouter.ai/api/v1/chat/completions'
DECISIONS_ENDPOINT = 'https://openrouter.ai/api/alpha/decisions'
FREE_MODEL_PROBE_PROMPT = "Reply with one word: OK"


def require_free_model(model: str, *, vision: bool = False, candidate=None) -> budget.ModelInfo:
    # A scan probes one validated candidate without publishing it to the pool.
    if candidate is not None and (not isinstance(candidate, budget.ModelInfo) or candidate.id != model):
        raise ValueError('Invalid free-catalog probe candidate.')
    catalog = {model: candidate} if candidate is not None else budget.FREE_MODELS
    if (not isinstance(model, str) or model != model.strip() or not model.endswith(':free')
            or model not in catalog
            or budget.model_is_blocked(model)):
        raise ValueError('Model must be an exact permitted OpenRouter free-catalog ID.')
    info = catalog[model]
    from . import model_catalog
    if not model_catalog.pool_authorizes(info, for_verification=candidate is not None):
        raise ValueError('Model is not enabled and verified in Settings > Model pool.')
    if info.id != model or not info.chat_eligible or (vision and not info.vision):
        raise ValueError('Model lacks the required catalog identity, text output or vision capability.')
    return info


def require_endpoint(endpoint: str, *, decisions: bool = False) -> None:
    if endpoint != (DECISIONS_ENDPOINT if decisions else CHAT_ENDPOINT):
        raise ValueError('Model endpoint must be the fixed HTTPS OpenRouter endpoint.')


def custom_chat_endpoint(base_url: str) -> str:
    """Validate a user-configured OpenAI-compatible base URL before sending a key."""
    value = (base_url or '').strip().rstrip('/')
    parts = urlsplit(value)
    local = parts.hostname in {'localhost', '127.0.0.1', '::1'}
    if (parts.scheme != 'https' and not (parts.scheme == 'http' and local)):
        raise ValueError('Custom API URL must use HTTPS (HTTP is allowed only for localhost).')
    if (not parts.hostname or parts.username or parts.password or parts.query or parts.fragment):
        raise ValueError('Custom API URL must be a base URL without credentials, query, or fragment.')
    if parts.port is not None and not 1 <= parts.port <= 65535:
        raise ValueError('Custom API URL has an invalid port.')
    path = parts.path.rstrip('/')
    if path.endswith('/chat/completions'):
        return value
    if path.endswith('/v1') or path.endswith('/api/v1'):
        return value + '/chat/completions'
    return value + '/v1/chat/completions'


def authorize_chat_request(model: str, messages: list[dict], provider_config=None, *, candidate=None) -> dict:
    """Return the active backend transport without weakening OpenRouter's free policy."""
    from . import config, providers
    selected = provider_config or providers.current_config()
    if selected.kind == 'custom':
        if candidate is not None:
            raise ValueError('Catalog probes require OpenRouter.')
        endpoint = custom_chat_endpoint(selected.endpoint)
        selected.require_model(model, vision=has_images(messages))
        return {'provider': 'custom', 'endpoint': endpoint,
                'token_parameter': selected.token_parameter}
    if candidate is not None and messages != [{"role": "user", "content": FREE_MODEL_PROBE_PROMPT}]:
        raise ValueError("The unverified route is reserved for the fixed compatibility probe.")
    require_free_model(model, vision=has_images(messages), candidate=candidate)
    require_endpoint(config.OPENROUTER_ENDPOINT)
    return {'provider': 'openrouter', 'endpoint': config.OPENROUTER_ENDPOINT}


def zero_price_provider() -> dict:
    return {'max_price': {'prompt': 0, 'completion': 0, 'request': 0, 'image': 0}}


def generation_options(value=None) -> dict:
    """Only declared sampling/response-shape options may cross the broker.

    Endpoints, providers, models and output budgets remain separately authorized.
    Reject unsupported settings rather than silently claiming equivalence.
    """
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value)-{'temperature', 'response_format'}:
        raise ValueError('Unsupported generation options')
    if 'temperature' in value:
        t = value['temperature']
        if type(t) not in (int, float) or not math.isfinite(t) or not 0 <= t <= 2:
            raise ValueError('Temperature must be finite and within 0..2')
    if 'response_format' in value:
        f = value['response_format']
        if not isinstance(f, dict) or f.get('type') not in ('json_object', 'json_schema'):
            raise ValueError('Unsupported response format')
        if f['type']=='json_object' and set(f)!={'type'}:
            raise ValueError('Invalid JSON object response format')
        if f['type']=='json_schema':
            s=f.get('json_schema')
            if (set(f)!={'type','json_schema'} or not isinstance(s,dict)
                    or set(s)-{'name','strict','schema'} or not isinstance(s.get('name'),str)
                    or not s['name'] or len(s['name'])>64 or not isinstance(s.get('schema'),dict)
                    or ('strict' in s and type(s['strict']) is not bool)):
                raise ValueError('Invalid JSON schema response format')
    if len(json.dumps(value, allow_nan=False).encode('utf8')) > 65536:
        raise ValueError('Generation options exceed size limit')
    return copy.deepcopy(value)


def has_images(messages: list[dict]) -> bool:
    return any(isinstance(part, dict) and part.get('type') in {'image_url', 'input_image', 'image'}
               for message in messages for part in (message.get('content') or [])
               if isinstance(message.get('content'), list))
