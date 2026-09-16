"""Lưu local siêu nhẹ: 1 file JSON (cache + bookmark + history + settings).

Thứ tự ưu tiên khi đọc key: Cài đặt trong app (store.json) > file .env > biến môi trường.
"""
from __future__ import annotations
import json
import os
import time
from pathlib import Path
from typing import Any
from . import config as _config  # noqa: F401 — import để chắc chắn .env đã được nạp
from .config import data_dir

def _db_path() -> Path:
    return data_dir() / "store.json"

def _load_all() -> dict:
    try:
        return json.loads(_db_path().read_text(encoding="utf-8"))
    except Exception:
        return {}

def _save_all(d: dict) -> None:
    try:
        _db_path().write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

# ---- settings ----
def get_setting(key: str, default: Any = "") -> Any:
    return _load_all().get("settings", {}).get(key, default)

def set_setting(key: str, value: Any) -> None:
    d = _load_all()
    d.setdefault("settings", {})[key] = value
    _save_all(d)

def get_api_key() -> str:
    saved = get_setting("openrouter_key", "")
    if saved:
        return saved
    return os.environ.get("OPENROUTER_API_KEY", "")

def get_model() -> str:
    from .config import DEFAULT_MODEL
    return (
        get_setting("openrouter_model", "")
        or os.environ.get("OPENROUTER_MODEL", "")
        or DEFAULT_MODEL
    )

def get_github_token() -> str:
    return get_setting("github_token", "") or os.environ.get("GITHUB_TOKEN", "")

# ---- cache (có TTL) ----
def get_cache(key: str, max_age_s: int) -> Any | None:
    d = _load_all().get("cache", {}).get(key)
    if not d:
        return None
    if time.time() - d.get("ts", 0) > max_age_s:
        return None
    return d.get("data")

def set_cache(key: str, data: Any) -> None:
    d = _load_all()
    d.setdefault("cache", {})[key] = {"ts": time.time(), "data": data}
    _save_all(d)

# ---- bookmarks / history ----
def get_bookmarks() -> list:
    return _load_all().get("bookmarks", [])

def toggle_bookmark(item_id: str) -> list:
    d = _load_all()
    b = d.get("bookmarks", [])
    b = [x for x in b if x != item_id] if item_id in b else b + [item_id]
    d["bookmarks"] = b
    _save_all(d)
    return b

def get_history() -> list:
    return _load_all().get("ai_history", [])

def push_history(entry: dict) -> list:
    d = _load_all()
    h = [entry] + d.get("ai_history", [])
    d["ai_history"] = h[:50]
    _save_all(d)
    return d["ai_history"]

def clear_history() -> None:
    d = _load_all()
    d["ai_history"] = []
    _save_all(d)
