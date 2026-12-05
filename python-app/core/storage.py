"""Ultra-lightweight local storage: 1 JSON file (cache + bookmarks + conversations + settings).

Key read priority: in-app settings (store.json) > .env file > environment variables.
"""
from __future__ import annotations
import json
import os
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any
from . import config as _config  # noqa: F401 — import to make sure .env has been loaded
from .config import data_dir
from .atomic_io import atomic_write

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

MAX_CHATS = 60          # keep at most 60 conversations, newest first
MAX_CHAT_MSGS = 80      # each conversation keeps at most 80 turns
MAX_MSG_CHARS = 120_000 # truncate very long answers when saving (avoid bloating store.json)

def _db_path() -> Path:
    return data_dir() / "store.json"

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
def get_setting(key: str, default: Any = "") -> Any:
    with _LOCK:
        return deepcopy(_cached_all().get("settings", {}).get(key, default))

def set_setting(key: str, value: Any) -> None:
    set_settings({key: value})


def set_settings(values: dict) -> None:
    with _LOCK:
        current = _cached_all().get("settings", {})
        if all(key in current and current[key] == value for key, value in values.items()):
            return
        d = _load_all()
        d.setdefault("settings", {}).update(values)
        _save_all(d)

def get_api_provider() -> str:
    """Active text-generation backend. OpenRouter remains the default."""
    if _config.DISTRIBUTION == "openrouter-free":
        return "openrouter"
    value = (get_setting("api_provider", "")
             or os.environ.get("AI_LABS_API_PROVIDER", "")
             or "openrouter")
    return "custom" if str(value).strip().lower() in {"custom", "openai-compatible"} else "openrouter"


def get_openrouter_api_key() -> str:
    saved = get_setting("openrouter_key", "")
    return saved or os.environ.get("OPENROUTER_API_KEY", "")


def get_custom_api_key() -> str:
    return str(get_custom_api_profile().get("api_key") or "")


def get_custom_api_profiles() -> list[dict]:
    profiles = get_setting("custom_api_profiles", [])
    if isinstance(profiles, list) and profiles:
        return profiles
    return [{"id": "legacy", "name": "Custom API",
             "base_url": get_setting("custom_api_base_url", "") or os.environ.get("AI_LABS_API_BASE_URL", ""),
             "api_key": get_setting("custom_api_key", "") or os.environ.get("AI_LABS_API_KEY", ""),
             "model": get_setting("custom_api_model", "") or os.environ.get("AI_LABS_MODEL", ""),
             "context": get_setting("custom_api_context", os.environ.get("AI_LABS_MODEL_CONTEXT", 128000)),
             "max_output": get_setting("custom_api_max_output", os.environ.get("AI_LABS_MODEL_MAX_OUTPUT", 8192)),
             "models": [], "role_models": {}}]


def get_custom_api_profile() -> dict:
    profiles = get_custom_api_profiles()
    selected = get_setting("custom_api_profile", "")
    return next((p for p in profiles if p.get("id") == selected), profiles[0])


def set_custom_model(model: str) -> None:
    profiles = get_custom_api_profiles()
    selected = get_custom_api_profile()["id"]
    for profile in profiles:
        if profile["id"] == selected:
            profile["model"] = model
    set_settings({"custom_api_profiles": profiles, "custom_api_profile": selected,
                  "custom_api_model": model})


def get_api_key() -> str:
    """Credential for the currently selected model provider."""
    return get_custom_api_key() if get_api_provider() == "custom" else get_openrouter_api_key()


def get_custom_api_base_url() -> str:
    return str(get_custom_api_profile().get("base_url") or "")


def get_aa_key() -> str:
    """Artificial Analysis key — benchmark + "coming soon" model data.

    Separate from the OpenRouter key because it is a different account with a
    different quota (1,000/day vs 500/day). Same precedence: Settings first,
    then the environment, so a packaged build can take the key from either.
    """
    saved = get_setting("aa_key", "")
    if saved:
        return saved
    return os.environ.get("AA_API_KEY", "")

def get_model() -> str:
    from .config import DEFAULT_MODEL
    if get_api_provider() == "custom":
        return str(get_custom_api_profile().get("model") or "")
    selected = (
        get_setting("openrouter_model", "")
        or os.environ.get("OPENROUTER_MODEL", "")
        or DEFAULT_MODEL
    )
    from .budget import model_is_blocked
    return DEFAULT_MODEL if model_is_blocked(selected) else selected


def get_model_context() -> int:
    raw = get_custom_api_profile().get("context", 128000)
    try:
        return max(4096, min(2_000_000, int(raw)))
    except (TypeError, ValueError):
        return 128000


def get_model_max_output() -> int:
    raw = get_custom_api_profile().get("max_output", 8192)
    try:
        return max(512, min(256_000, int(raw)))
    except (TypeError, ValueError):
        return 8192

def get_github_token() -> str:
    return get_setting("github_token", "") or os.environ.get("GITHUB_TOKEN", "")

# ---- cache (with TTL) ----
def get_cache(key: str, max_age_s: int) -> Any | None:
    with _LOCK:
        d = _cached_all().get("cache", {}).get(key)
        if not d or time.time() - d.get("ts", 0) > max_age_s:
            return None
        return deepcopy(d.get("data"))

def set_cache(key: str, data: Any) -> None:
    with _LOCK:
        d = _load_all()
        d.setdefault("cache", {})[key] = {"ts": time.time(), "data": data}
        _save_all(d)

    # ---- bookmarks ----
def get_bookmarks() -> list:
    return _selected("bookmarks", [])

def toggle_bookmark(item_id: str) -> list:
    with _LOCK:
        d = _load_all()
        b = d.get("bookmarks", [])
        b = [x for x in b if x != item_id] if item_id in b else b + [item_id]
        d["bookmarks"] = b
        _save_all(d)
        return b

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
        msgs.append({"role": role, "text": str(m.get("text") or ""),
                     "ts": float(m.get("ts") or 0), "kind": str(m.get("kind") or "")})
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


def get_usage(utc_date: str) -> dict:
    """Request usage stats for one UTC day."""
    with _LOCK:
        v = _cached_all().get("usage", {}).get(utc_date)
        return deepcopy(v) if isinstance(v, dict) else {}


def save_usage(utc_date: str, data: dict) -> None:
    with _LOCK:
        """Save stats for one UTC day + prune old days (keep at most USAGE_KEEP_DAYS)."""
        d = _load_all()
        usage = {k: v for k, v in (d.get("usage") or {}).items()
                 if isinstance(v, dict) and k > _shift_date(utc_date, -(USAGE_KEEP_DAYS - 1))}
        usage[utc_date] = data
        d["usage"] = usage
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


def save_crew_run(run: dict) -> None:
    with _LOCK:
        """Save/lock one crew run. Keep at most the 20 most recent in store.json
        (the real content lives in the run/ directory; here it is just an index
        so the app can reopen it)."""
        d = _load_all()
        runs = [x for x in (d.get("crew_runs") or [])
                if isinstance(x, dict) and x.get("id") != run.get("id")]
        d["crew_runs"] = [run] + runs[:19]
        _save_all(d)
