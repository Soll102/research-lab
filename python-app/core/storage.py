"""Local JSON storage for application data and non-secret settings.

Provider credentials are kept in the operating-system credential manager. Environment
variables remain an optional fallback, and legacy JSON secrets migrate on first use.
"""
from __future__ import annotations
import json
import os
import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from . import config as _config  # noqa: F401 — import to make sure .env has been loaded
from .config import data_dir
from .atomic_io import atomic_write
from . import credentials as _credentials
from . import local_cache as _local_cache

import threading as _th

# Every read/write of store.json goes through this lock + atomic write (temp file then rename).
# Mandatory reason: the app writes from both the main thread (chat, crew, settings) and
# worker threads (set_cache on each news fetch). Without a lock, two read-modify-write
# cycles overlap: JSON corrupted halfway → _load_all returns {} → all counted
# settings/quota lost (seen for real: sandbox backend settings "vanished" mid-test,
# the quota counter "failed to save" even though the code wrote correctly).
_LOCK = _th.RLock()
_READ_CACHE_PATH = None
_READ_CACHE_SIGNATURE = None
_READ_CACHE_DATA = {}
_CREDENTIAL_BACKEND = None  # injectable only for offline tests; production uses the OS store
_OPENROUTER_QUOTA_REVISION = "openrouter_quota_revision"

_SECRET_FIELDS = {
    "openrouter_key": ("openrouter_credential_ref", "openrouter", "OPENROUTER_API_KEY"),
    "custom_api_key": ("custom_api_credential_ref", "custom:legacy", "AI_LABS_API_KEY"),
    "github_token": ("github_credential_ref", "github", "GITHUB_TOKEN"),
    "aa_key": ("aa_credential_ref", "artificial-analysis", "AA_API_KEY"),
}

MAX_CHATS = 60          # keep at most 60 conversations, newest first
MAX_CHAT_MSGS = 80      # each conversation keeps at most 80 turns
MAX_MSG_CHARS = 120_000 # truncate very long answers when saving (avoid bloating store.json)

def _db_path() -> Path:
    return data_dir() / "store.json"

def _cache_path() -> Path:
    # Keep the bounded discovery cache beside store.json (and follow test _db_path overrides).
    return _local_cache.cache_path_for(_db_path().parent)

def _ensure_cache_migrated(*, before_eviction: bool = False) -> bool:
    """Persist recoverable bookmarks before pruning. Drop originals only after success."""
    with _LOCK:
        legacy = _cached_all().get("cache")
        if not legacy and not before_eviction:
            return True
        try:
            data = _cached_all(strict=True)
            if data.get("bookmarks"):
                if not isinstance(data["bookmarks"], list) or not isinstance(data.get("bookmark_entries", {}), dict):
                    return False
                _bookmark_library(require_save=True)
            if not legacy:
                return True
            if not isinstance(legacy, dict):
                return False
            _local_cache.migrate(_cache_path(), legacy)
            updated = dict(_cached_all(strict=True))
            updated.pop("cache", None)
            _save_all(updated)
            return True
        except (OSError, OverflowError, ValueError):
            return False

def _cached_all(*, strict: bool = False) -> dict:
    """Private snapshot, only read while holding _LOCK; detect external writes."""
    global _READ_CACHE_PATH, _READ_CACHE_SIGNATURE, _READ_CACHE_DATA
    path = _db_path().resolve()
    try:
        st = path.stat()
        signature = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        signature = None
    except OSError:
        if strict:
            raise
        return {}
    if path == _READ_CACHE_PATH and signature == _READ_CACHE_SIGNATURE:
        return _READ_CACHE_DATA
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if signature is not None else {}
        if not isinstance(data, dict):
            raise ValueError("Local storage must contain a JSON object")
    except (OSError, ValueError) as exc:
        if strict:
            raise OSError("Cannot update unreadable local storage; the existing file was preserved.") from exc
        return {}
    _READ_CACHE_PATH, _READ_CACHE_SIGNATURE, _READ_CACHE_DATA = path, signature, data
    return data


def _selected(key: str, default=None):
    with _LOCK:
        return deepcopy(_cached_all().get(key, default))


def _load_all() -> dict:
    with _LOCK:
        # Mutating callers receive their own full snapshot. Small getters below
        # copy only the selected value instead of parsing/copying the full store.
        return deepcopy(_cached_all(strict=True))

def _save_all(d: dict) -> None:
    global _READ_CACHE_PATH, _READ_CACHE_SIGNATURE, _READ_CACHE_DATA
    with _LOCK:
        p = _db_path()
        atomic_write(p, json.dumps(d, ensure_ascii=False, indent=2).encode("utf-8"))
        st = p.stat()
        _READ_CACHE_PATH = p.resolve()
        _READ_CACHE_SIGNATURE = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
        _READ_CACHE_DATA = deepcopy(d)

# ---- settings ----
def get_setting(key: str, default: Any = "", *, strict: bool = False) -> Any:
    # Secret values must never be surfaced through the generic settings API.
    if key in _SECRET_FIELDS:
        return deepcopy(default)
    with _LOCK:
        settings = _cached_all(strict=strict).get("settings", {})
        if not isinstance(settings, dict):
            if strict:
                raise ValueError("Local settings must contain a JSON object")
            return deepcopy(default)
        return deepcopy(settings.get(key, default))

def set_setting(key: str, value: Any) -> None:
    set_settings({key: value})


def set_settings(values: dict) -> None:
    with _LOCK:
        _ensure_cache_migrated()
        clean = deepcopy(values)
        secret_fields = set(clean).intersection(_SECRET_FIELDS)
        updates: dict[str, str | None] = {}
        refs_to_save: dict[str, str] = {}
        for field, (ref_field, ref_name, _env_name) in _SECRET_FIELDS.items():
            if field in clean:
                value = str(clean.pop(field) or "").strip()
                updates[ref_name] = value or None
                if value:
                    refs_to_save[ref_field] = ref_name
                else:
                    refs_to_save[ref_field] = ""

        if "custom_api_profiles" in clean:
            profiles = clean.get("custom_api_profiles")
            if not isinstance(profiles, list):
                raise ValueError("Custom API profiles must be a list.")
            else:
                old_profiles = _cached_all().get("settings", {}).get("custom_api_profiles", [])
                old_refs = {str(p.get("credential_ref")) for p in old_profiles
                            if isinstance(p, dict) and p.get("credential_ref")}
                new_refs: set[str] = set()
                sanitized = []
                for original in profiles:
                    if not isinstance(original, dict):
                        continue
                    profile = deepcopy(original)
                    profile_id = str(profile.get("id") or "legacy")
                    ref_name = str(profile.get("credential_ref") or f"custom:{profile_id}")
                    if "api_key" in profile:
                        value = str(profile.pop("api_key") or "").strip()
                        updates[ref_name] = value or None
                        profile.pop("credential_ref", None)
                        if value:
                            profile["credential_ref"] = ref_name
                    if profile.get("credential_ref"):
                        new_refs.add(str(profile["credential_ref"]))
                    sanitized.append(profile)
                for old_ref in old_refs - new_refs:
                    updates.setdefault(old_ref, None)
                clean["custom_api_profiles"] = sanitized

        settings = _cached_all().get("settings", {})
        known_refs = {str(settings.get(ref_field)) for ref_field, _name, _env in _SECRET_FIELDS.values()
                      if settings.get(ref_field)}
        known_refs.update(str(profile.get("credential_ref"))
                          for profile in settings.get("custom_api_profiles", [])
                          if isinstance(profile, dict) and profile.get("credential_ref"))
        for field, (_ref_field, name, _env) in _SECRET_FIELDS.items():
            if settings.get(field):
                known_refs.add(name)
        # Avoid requiring an OS store merely to save ordinary settings when no
        # credential is configured; deletions still require it when a ref exists.
        updates = {name: value for name, value in updates.items()
                   if value is not None or name in known_refs}
        if not updates and all(key in settings and settings[key] == value
                               for key, value in clean.items()):
            return

        backend = _credential_backend() if updates else None
        previous: dict[str, str] = {}
        applied: list[str] = []
        if backend is not None:
            # Read all prior values before the first write so a locked store cannot
            # leave a partially updated set of credentials.
            previous = {name: backend.get(name) for name in updates}
        if "openrouter_key" in secret_fields:
            env_fallback = os.environ.get("OPENROUTER_API_KEY", "")
            before = previous.get("openrouter") or settings.get("openrouter_key") or env_fallback
            after = updates.get("openrouter") or env_fallback
            if before != after:
                # This is a credential revision, NOT an upstream account identifier
                # or a digest derived from a secret. Preserve the revision on no-op saves.
                clean[_OPENROUTER_QUOTA_REVISION] = uuid.uuid4().hex
        try:
            for name, value in updates.items():
                if value:
                    backend.set(name, value)
                else:
                    backend.delete(name)
                applied.append(name)

            d = _load_all()
            target = d.setdefault("settings", {})
            target.update(clean)
            # An explicit update/delete supersedes its legacy plaintext value.
            # Do this only after every required OS-store operation succeeded;
            # otherwise the old value must remain recoverable and unchanged.
            for field in secret_fields:
                target.pop(field, None)
            for ref_field, ref_value in refs_to_save.items():
                if ref_value:
                    target[ref_field] = ref_value
                else:
                    target.pop(ref_field, None)
            _save_all(d)
        except Exception:
            if backend is not None:
                for name in reversed(applied):
                    try:
                        if previous.get(name):
                            backend.set(name, previous[name])
                        else:
                            backend.delete(name)
                    except Exception:
                        pass
            raise


def _credential_backend():
    return _CREDENTIAL_BACKEND if _CREDENTIAL_BACKEND is not None else _credentials.system_store()


def _read_credential_ref(ref: str) -> str:
    backend = _credential_backend()
    value = backend.get(ref)
    if not value:
        raise _credentials.CredentialStoreError(
            "A saved credential is missing from the operating-system store; re-enter it in Settings."
        )
    return str(value)


def _migrate_legacy_secret(field: str, ref_field: str, ref_name: str) -> str:
    """Move one old JSON secret to the OS store, then remove its legacy field."""
    with _LOCK:
        data = _cached_all(strict=True)
        settings = data.get("settings", {})
        legacy = settings.get(field)
        if legacy:
            secret = str(legacy)
            backend = _credential_backend()
            backend.set(ref_name, secret)
            updated = _load_all()
            target = updated.setdefault("settings", {})
            # Do not remove recoverable data until the OS store accepted it.
            target.pop(field, None)
            target[ref_field] = ref_name
            _save_all(updated)
            return secret
        ref = settings.get(ref_field)
        if ref:
            return _read_credential_ref(str(ref))
    return ""


def _credential(field: str) -> str:
    ref_field, ref_name, env_name = _SECRET_FIELDS[field]
    value = _migrate_legacy_secret(field, ref_field, ref_name)
    return value or os.environ.get(env_name, "")

def get_api_provider() -> str:
    """Active text-generation backend. OpenRouter remains the default."""
    if _config.DISTRIBUTION == "openrouter-free":
        return "openrouter"
    value = (get_setting("api_provider", "")
             or os.environ.get("AI_LABS_API_PROVIDER", "")
             or "openrouter")
    return "custom" if str(value).strip().lower() in {"custom", "openai-compatible"} else "openrouter"


def get_openrouter_api_key() -> str:
    return _credential("openrouter_key")


@dataclass(frozen=True)
class OpenRouterQuotaCredential:
    scope: str
    key: str = field(repr=False)


def openrouter_quota_scope() -> str | None:
    """Opaque local credential revision, without reading the credential store."""
    with _LOCK:
        if get_api_provider() != "openrouter":
            return None
        value = get_setting(_OPENROUTER_QUOTA_REVISION, "legacy")
        return value if isinstance(value, str) and value else "legacy"


def openrouter_quota_credential() -> OpenRouterQuotaCredential:
    """Atomically capture only the OpenRouter route's key for quota refresh."""
    with _LOCK:
        scope = openrouter_quota_scope()
        if scope is None:
            raise ValueError("Quota synchronization is available for OpenRouter only.")
        key = get_openrouter_api_key()
        if not key:
            raise ValueError("Save an OpenRouter API key in Settings to synchronize quota.")
        return OpenRouterQuotaCredential(scope, key)


def get_custom_api_key() -> str:
    return str(get_custom_api_profile().get("api_key") or "")


def _migrate_profile_secrets() -> None:
    """Migrate legacy per-profile plaintext keys before returning profile data."""
    with _LOCK:
        data = _cached_all(strict=True)
        profiles = data.get("settings", {}).get("custom_api_profiles", [])
        legacy = [(p, str(p.get("api_key") or "")) for p in profiles
                  if isinstance(p, dict) and "api_key" in p]
        if not legacy:
            return
        updates = {str(p.get("credential_ref") or f"custom:{p.get('id') or 'legacy'}"):
                   secret or None for p, secret in legacy}
        backend = _credential_backend()
        previous = {name: backend.get(name) for name in updates}
        applied: list[str] = []
        try:
            for name, secret in updates.items():
                if secret:
                    backend.set(name, secret)
                else:
                    backend.delete(name)
                applied.append(name)
            updated = _load_all()
            saved_profiles = updated.get("settings", {}).get("custom_api_profiles", [])
            for profile in saved_profiles:
                if not isinstance(profile, dict) or "api_key" not in profile:
                    continue
                secret = str(profile.pop("api_key") or "")
                if secret:
                    profile["credential_ref"] = str(
                        profile.get("credential_ref") or f"custom:{profile.get('id') or 'legacy'}"
                    )
                else:
                    profile.pop("credential_ref", None)
            _save_all(updated)
        except Exception:
            for name in reversed(applied):
                try:
                    if previous.get(name):
                        backend.set(name, previous[name])
                    else:
                        backend.delete(name)
                except Exception:
                    pass
            raise


def _custom_api_profiles(*, include_credentials: bool) -> list[dict]:
    # Settings must still render nonsecret metadata while the OS store is locked.
    if include_credentials:
        _migrate_profile_secrets()
    profiles = get_setting("custom_api_profiles", [])
    if isinstance(profiles, list) and profiles:
        result = deepcopy(profiles)
        for profile in result:
            ref = profile.get("credential_ref")
            if include_credentials:
                profile["api_key"] = _read_credential_ref(str(ref)) if ref else ""
            else:
                profile.pop("api_key", None)
        return result
    return [{"id": "legacy", "name": "Custom API",
             "base_url": get_setting("custom_api_base_url", "") or os.environ.get("AI_LABS_API_BASE_URL", ""),
             **({"api_key": _credential("custom_api_key")} if include_credentials else {}),
             "model": get_setting("custom_api_model", "") or os.environ.get("AI_LABS_MODEL", ""),
             "context": get_setting("custom_api_context", os.environ.get("AI_LABS_MODEL_CONTEXT", 128000)),
             "max_output": get_setting("custom_api_max_output", os.environ.get("AI_LABS_MODEL_MAX_OUTPUT", 8192)),
             "models": [], "role_models": {}}]


def get_custom_api_profiles() -> list[dict]:
    return _custom_api_profiles(include_credentials=True)


def get_custom_api_profile() -> dict:
    profiles = get_custom_api_profiles()
    selected = get_setting("custom_api_profile", "")
    return next((p for p in profiles if p.get("id") == selected), profiles[0])


def _get_custom_api_profile_settings() -> dict:
    profiles = _custom_api_profiles(include_credentials=False)
    selected = get_setting("custom_api_profile", "")
    return next((p for p in profiles if p.get("id") == selected), profiles[0])


def set_custom_model(model: str) -> None:
    # The metadata view strips keys; migrate first so writing it cannot discard
    # a legacy secret that has not yet reached the OS store.
    _migrate_profile_secrets()
    profiles = _custom_api_profiles(include_credentials=False)
    selected = _get_custom_api_profile_settings()["id"]
    for profile in profiles:
        if profile["id"] == selected:
            profile["model"] = model
    set_settings({"custom_api_profiles": profiles, "custom_api_profile": selected,
                  "custom_api_model": model})


def get_api_key() -> str:
    """Credential for the currently selected model provider."""
    return get_custom_api_key() if get_api_provider() == "custom" else get_openrouter_api_key()


def get_custom_api_base_url() -> str:
    return str(_get_custom_api_profile_settings().get("base_url") or "")


def get_aa_key() -> str:
    """Artificial Analysis key — benchmark + "coming soon" model data.

    Separate from the OpenRouter key because it is a different account with a
    different quota (1,000/day vs 500/day). Same precedence: Settings first,
    then the environment, so a packaged build can take the key from either.
    """
    return _credential("aa_key")

def get_model() -> str:
    from .config import DEFAULT_MODEL
    if get_api_provider() == "custom":
        return str(_get_custom_api_profile_settings().get("model") or "")
    selected = (
        get_setting("openrouter_model", "")
        or os.environ.get("OPENROUTER_MODEL", "")
        or DEFAULT_MODEL
    )
    from .budget import model_is_blocked
    return DEFAULT_MODEL if model_is_blocked(selected) else selected


def get_model_context() -> int:
    raw = _get_custom_api_profile_settings().get("context", 128000)
    try:
        return max(4096, min(2_000_000, int(raw)))
    except (TypeError, ValueError):
        return 128000


def get_model_max_output() -> int:
    raw = _get_custom_api_profile_settings().get("max_output", 8192)
    try:
        return max(512, min(256_000, int(raw)))
    except (TypeError, ValueError):
        return 8192

def get_github_token() -> str:
    return _credential("github_token")

# ---- cache (separate bounded store with TTL; never part of store.json) ----
def get_cache(key: str, max_age_s: int | None = None) -> Any | None:
    with _LOCK:
        _ensure_cache_migrated()
        return _local_cache.get(_cache_path(), key, max_age_s)

def set_cache(key: str, data: Any) -> None:
    with _LOCK:
        if not _ensure_cache_migrated(before_eviction=True):
            return
        try:
            _local_cache.set(_cache_path(), key, data)
        except OSError:
            # Cache is disposable; a failed cache write must not break the app.
            pass

def get_cache_status() -> dict:
    """Bounded-cache diagnostics (entry count, bytes, stale count)."""
    with _LOCK:
        return _local_cache.status(_cache_path())

# ---- bookmarks ----
def get_bookmarks() -> list:
    # Retain the legacy ID-only reader for callers outside the discovery UI.
    return _selected("bookmarks", [])


def get_bookmark_library(live_groups=()) -> tuple[list[str], list[dict]]:
    """Resolve saved IDs, but never substitute or fetch a different item."""
    return _bookmark_library(live_groups)


def _bookmark_library(live_groups=(), *, require_save=False):
    from . import bookmark_library as BL
    with _LOCK:
        data = _cached_all(strict=True)
        ids = BL.saved_ids(data.get("bookmarks"))
        raw = data.get("bookmark_entries", {})
        entries = {}
        if isinstance(raw, dict):
            for bid in ids:
                value = raw.get(bid)
                if isinstance(value, dict) and value.get("id") == bid:
                    record = BL.snapshot(value.get("kind"), value)
                    if record is not None:
                        entries[bid] = record
        missing = set(ids) - set(entries)
        recovered = {}

        def remember(kind, value):
            record = BL.snapshot(kind, value)
            if record is not None and record["id"] in missing:
                bid = record["id"]
                recovered[bid] = record
                missing.remove(bid)

        if missing:
            for kind, items in live_groups:
                for item in items:
                    if isinstance(item, dict) and BL.bookmark_id(item.get("id")) in missing:
                        remember(kind, item)
            if missing:
                for kind, item in _local_cache.bookmark_rows(_cache_path(), missing):
                    remember(kind, item)
                for kind, item in BL.cached_rows(data.get("cache"), missing):
                    remember(kind, item)
        if recovered:
            entries.update(recovered)
            # Backfill only known IDs. Raw historical IDs are never removed,
            # and existing complete bookmark metadata stays authoritative.
            if isinstance(raw, dict):
                updated = deepcopy(data)
                updated["bookmark_entries"] = {**raw, **recovered}
                try:
                    _save_all(updated)
                except OSError:
                    if require_save:
                        raise
                    # Keep the recovered local card visible even if this copy
                    # cannot be persisted right now; no bookmark is removed.
                    pass
        return ids, BL.library_rows(ids, entries)


def save_bookmark(kind: str, item: dict) -> None:
    from .bookmark_library import snapshot
    record = snapshot(kind, item)
    if record is None:
        raise ValueError("This item has no safe bookmark details.")
    with _LOCK:
        data = _load_all()
        ids = data.get("bookmarks", [])
        entries = data.get("bookmark_entries", {})
        if not isinstance(ids, list) or not isinstance(entries, dict):
            raise ValueError("Saved bookmark data has an unexpected format and was preserved.")
        bid = record["id"]
        if bid not in ids:
            ids = [*ids, bid]
        data["bookmarks"] = ids
        data["bookmark_entries"] = {**entries, bid: record}
        _save_all(data)


def remove_bookmarks(ids) -> None:
    """Idempotent removal. Repeating a click never restores an old bookmark."""
    from .bookmark_library import bookmark_id
    wanted = {value for value in ids if bookmark_id(value)}
    if not wanted:
        return
    with _LOCK:
        data = _load_all()
        existing = data.get("bookmarks", [])
        if not isinstance(existing, list):
            raise ValueError("Saved bookmark data has an unexpected format and was preserved.")
        retained = [value for value in existing
                    if not bookmark_id(value) or value not in wanted]
        if retained == existing:
            return
        data["bookmarks"] = retained
        entries = data.get("bookmark_entries")
        if isinstance(entries, dict):
            data["bookmark_entries"] = {bid: record for bid, record in entries.items()
                                       if bid not in wanted}
        _save_all(data)


def toggle_bookmark(item_id: str) -> list:
    """Compatibility for old internal tools that only provide an item ID."""
    from .bookmark_library import bookmark_id
    if not bookmark_id(item_id):
        raise ValueError("Invalid bookmark ID.")
    with _LOCK:
        d = _load_all()
        b = d.get("bookmarks", [])
        if not isinstance(b, list):
            raise ValueError("Saved bookmark data has an unexpected format and was preserved.")
        if item_id in b:
            remove_bookmarks((item_id,))
            return [value for value in b if value != item_id]
        d["bookmarks"] = [*b, item_id]
        _save_all(d)
        return d["bookmarks"]


# ---- legacy AI history (single stream, previous version) — only used to migrate once ----
def get_history() -> list:
    return _selected("ai_history", [])

def migrate_legacy_history() -> str:
    with _LOCK:
        """Convert the old version's `ai_history` into one conversation. Returns the new id ("" if none).

        The old version stored a single stream in `ai_history`; this version stores
        multiple conversations in `chats`. Without migrating, old history disappears
        from the app.
        """
        if _cached_all().get("chat_migrated_v1") or get_setting("chat_migrated_v1", False):
            return ""
        old = get_history()
        d = _load_all()
        d["ai_history"] = []
        d["chat_migrated_v1"] = True
        if not old:
            _save_all(d)
            return ""
        msgs = []
        for h in reversed(old[:40]):           # store keeps newest first → oldest first
            if not isinstance(h, dict):
                continue
            ts = float(h.get("ts") or 0)
            if h.get("input"):
                msgs.append({"role": "user", "text": str(h["input"]), "ts": ts})
            if h.get("output"):
                msgs.append({"role": "assistant", "text": str(h["output"]), "ts": ts,
                             "kind": str(h.get("type") or "")})
        c = {"id": uuid.uuid4().hex[:8], "title": "Legacy History (before multiple chats)",
             "created": msgs[0]["ts"] if msgs else _now(), "updated": _now(),
             "model": "", "messages": msgs[-MAX_CHAT_MSGS:]}
        chats = [x for x in (d.get("chats") or []) if isinstance(x, dict) and x.get("id") != c["id"]]
        d["chats"] = [c] + chats[:MAX_CHATS - 1]
        d["chat_current"] = c["id"]
        _save_all(d)
        return c["id"]

    # ============================ CONVERSATIONS ============================
    # Each conversation: {id, title, created, updated, model, messages:[{role,text,ts,kind}]}
    # `messages` stores the RAW AI text (markdown preserved so reopening renders
    # exactly like when first received); display always goes through md.py so
    # stray markup is never exposed.

def _now() -> float:
    return time.time()

def _clean_conv(c: dict) -> dict:
    """Normalize + trim a conversation loaded from disk (old data may have type drift)."""
    msgs = []
    for m in (c.get("messages") or []):
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        message = {"role": role, "text": str(m.get("text") or ""),
                   "ts": float(m.get("ts") or 0), "kind": str(m.get("kind") or "")}
        # Keep stable identities needed by non-destructive, latest-turn retry.
        for identity in ("turn_id", "retry_of"):
            if m.get(identity):
                message[identity] = str(m[identity])
        msgs.append(message)
    return {
        "id": str(c.get("id") or uuid.uuid4().hex[:8]),
        "title": str(c.get("title") or "Conversation"),
        "created": float(c.get("created") or 0),
        "updated": float(c.get("updated") or c.get("created") or 0),
        "model": str(c.get("model") or ""),
        "messages": msgs[-MAX_CHAT_MSGS:],
    }

def get_conversations() -> list[dict]:
    """List of conversations, NEWEST FIRST."""
    out = [_clean_conv(c) for c in (_selected("chats", []) or []) if isinstance(c, dict)]
    out.sort(key=lambda c: c["updated"] or c["created"], reverse=True)
    return out

def get_conversation(cid: str) -> dict | None:
    for c in get_conversations():
        if c["id"] == cid:
            return c
    return None

def new_conversation(title: str = "New Conversation", model: str = "") -> dict:
    with _LOCK:
        c = {"id": uuid.uuid4().hex[:8], "title": title, "created": _now(), "updated": _now(),
             "model": model, "messages": []}
        d = _load_all()
        chats = [x for x in (d.get("chats") or []) if isinstance(x, dict) and x.get("id") != c["id"]]
        d["chats"] = [c] + chats[:MAX_CHATS - 1]
        d["chat_current"] = c["id"]
        _save_all(d)
        return _clean_conv(c)

def save_conversation(conv: dict) -> dict:
    with _LOCK:
        """Overwrite the conversation by id, move it to the top, trim if over the limit."""
        c = _clean_conv(conv)
        c["updated"] = _now()
        if not c["created"]:
            c["created"] = c["updated"]
        d = _load_all()
        chats = [x for x in (d.get("chats") or [])
                 if isinstance(x, dict) and x.get("id") != c["id"]]
        d["chats"] = [c] + chats[:MAX_CHATS - 1]
        d["chat_current"] = c["id"]
        _save_all(d)
        return _clean_conv(c)

def delete_conversation(cid: str) -> None:
    with _LOCK:
        d = _load_all()
        d["chats"] = [x for x in (d.get("chats") or [])
                      if isinstance(x, dict) and x.get("id") != cid]
        if d.get("chat_current") == cid:
            d["chat_current"] = d["chats"][0].get("id", "") if d["chats"] else ""
        _save_all(d)

def rename_conversation(cid: str, title: str) -> None:
    with _LOCK:
        d = _load_all()
        for x in (d.get("chats") or []):
            if isinstance(x, dict) and x.get("id") == cid:
                x["title"] = (title or "").strip()[:120] or "Conversation"
                x["updated"] = _now()
                break
        _save_all(d)

def current_conversation_id() -> str:
    return str(_selected("chat_current") or "")

def set_current_conversation_id(cid: str) -> None:
    with _LOCK:
        d = _load_all()
        d["chat_current"] = cid or ""
        _save_all(d)

def chat_title_from(text: str) -> str:
    """Conversation title taken from the first question (single line, 60 chars)."""
    t = " ".join(str(text or "").split())
    return (t[:57] + "…") if len(t) > 60 else (t or "New Conversation")


# ============================ REQUEST COUNTING (QUOTA) ============================
# Stored per UTC day so restarting the app does not recount from 0 — the free quota of
# OpenRouter is "1000 requests/UTC day", counting requests through this app and
# everything else sharing the key, so recounting from scratch is the fastest way to
# burn the quota.
USAGE_KEEP_DAYS = 7


def get_usage(utc_date: str, *, scope: str = "legacy") -> dict:
    """Request usage stats for one UTC day and the same local credential revision."""
    with _LOCK:
        store = _cached_all()
        if scope == "legacy":
            usage = store.get("usage")
        else:
            scopes = store.get("openrouter_usage_v2")
            usage = scopes.get(scope) if isinstance(scopes, dict) else None
        v = usage.get(utc_date) if isinstance(usage, dict) else None
        return deepcopy(v) if isinstance(v, dict) else {}


def save_usage(utc_date: str, data: dict, *, scope: str = "legacy") -> None:
    """Save scoped counters; keep at most seven UTC days."""
    with _LOCK:
        d = _load_all()
        earliest = _shift_date(utc_date, -(USAGE_KEEP_DAYS - 1))

        def prune(days):
            return {k: v for k, v in days.items()
                    if isinstance(k, str) and k >= earliest and isinstance(v, dict)} if isinstance(days, dict) else {}

        legacy = prune(d.get("usage"))
        scopes = d.get("openrouter_usage_v2")
        scopes = ({k: recent for k, days in scopes.items() if (recent := prune(days))}
                  if isinstance(scopes, dict) else {})
        if scope == "legacy":
            legacy[utc_date] = data
        else:
            scopes.setdefault(scope, {})[utc_date] = data
        if legacy or "usage" in d:
            d["usage"] = legacy
        if scopes or "openrouter_usage_v2" in d:
            d["openrouter_usage_v2"] = scopes
        _save_all(d)


def _shift_date(utc_date: str, days: int) -> str:
    try:
        import datetime as _dt
        d = _dt.date.fromisoformat(utc_date) + _dt.timedelta(days=days)
        return d.isoformat()
    except Exception:
        return utc_date


def get_crew_run(run_id: str) -> dict | None:
    runs = _selected("crew_runs", [])
    for r in runs:
        if isinstance(r, dict) and r.get("id") == run_id:
            return r
    return None


def save_crew_run(run: dict, *, expected_commit_id: str | None = None) -> None:
    """Upsert a compact row without rolling back a later attempt or reordering retries."""
    run_id = run.get("id")
    if not isinstance(run_id, str) or not run_id.strip() or run.get("run_id", run_id) != run_id:
        raise ValueError("Invalid history run ID")
    if expected_commit_id is not None:
        if (not isinstance(expected_commit_id, str) or not expected_commit_id.strip()
                or run.get("commit_id") != expected_commit_id or run.get("run_id") != run_id
                or type(run.get("commit_sequence")) is not int or run["commit_sequence"] < 1):
            raise ValueError("History row does not match the expected commit")
    with _LOCK:
        d = _load_all()
        runs = [row for row in (d.get("crew_runs") or []) if isinstance(row, dict)]
        matches = [row for row in runs if row.get("id") == run_id]
        for row in matches:
            if row.get("dir") and row["dir"] != run.get("dir"):
                raise ValueError("History run ID belongs to another directory")
            if not row.get("commit_id"):
                continue  # an unversioned history row can be upgraded
            if expected_commit_id is None:
                raise ValueError("An unverified row cannot replace a committed run")
            if row["commit_id"] != expected_commit_id:
                sequence = row.get("commit_sequence")
                if type(sequence) is not int or sequence >= run["commit_sequence"]:
                    raise ValueError("History contains a newer or conflicting commit")
        if matches == [run]:
            return
        d["crew_runs"] = [run] + [row for row in runs if row.get("id") != run_id][:19]
        _save_all(d)
