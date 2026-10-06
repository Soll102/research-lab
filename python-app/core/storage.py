"""Lưu local siêu nhẹ: 1 file JSON (cache + bookmark + cuộc trò chuyện + settings).

Thứ tự ưu tiên khi đọc key: Cài đặt trong app (store.json) > file .env > biến môi trường.
"""
from __future__ import annotations
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any
from . import config as _config  # noqa: F401 — import để chắc chắn .env đã được nạp
from .config import data_dir

import threading as _th

# Mọi đọc/ghi store.json đều qua khoá này + ghi nguyên tử (file tạm rồi đổi tên).
# Lý do bắt buộc: app ghi file từ cả main thread (chat, crew, settings) lẫn worker
# thread (set_cache mỗi lần tải tin). Không khoá thì hai lần ghi đọc-sửa-ghi chồng
# lên nhau: JSON hỏng nửa chừng → _load_all trả {} → mất sạch settings/quota đã đếm
# (đã gặp thật: cài đặt backend sandbox "biến mất" giữa test, bộ đếm quota từng
# "không lưu được" dù code ghi đúng).
_LOCK = _th.RLock()

MAX_CHATS = 60          # giữ tối đa 60 cuộc trò chuyện, mới nhất trước
MAX_CHAT_MSGS = 80      # mỗi cuộc trò chuyện giữ tối đa 80 lượt
MAX_MSG_CHARS = 120_000 # cắt bản trả lời quá dài khi lưu (tránh phình store.json)

def _db_path() -> Path:
    return data_dir() / "store.json"

def _load_all() -> dict:
    with _LOCK:
        try:
            return json.loads(_db_path().read_text(encoding="utf-8"))
        except Exception:
            return {}

def _save_all(d: dict) -> None:
    with _LOCK:
        try:
            p = _db_path()
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            pass

# ---- settings ----
def get_setting(key: str, default: Any = "") -> Any:
    return _load_all().get("settings", {}).get(key, default)

def set_setting(key: str, value: Any) -> None:
    with _LOCK:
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
    with _LOCK:
        d = _load_all()
        d.setdefault("cache", {})[key] = {"ts": time.time(), "data": data}
        _save_all(d)

    # ---- bookmarks ----
def get_bookmarks() -> list:
    return _load_all().get("bookmarks", [])

def toggle_bookmark(item_id: str) -> list:
    with _LOCK:
        d = _load_all()
        b = d.get("bookmarks", [])
        b = [x for x in b if x != item_id] if item_id in b else b + [item_id]
        d["bookmarks"] = b
        _save_all(d)
        return b

    # ---- lịch sử AI cũ (1 luồng, bản trước) — chỉ dùng để migrate 1 lần ----
def get_history() -> list:
    return _load_all().get("ai_history", [])

def migrate_legacy_history() -> str:
    with _LOCK:
        """Chuyển `ai_history` của bản cũ thành 1 cuộc trò chuyện. Trả về id mới ("" nếu không có).

        Bản cũ lưu 1 luồng duy nhất trong `ai_history`; bản này lưu nhiều cuộc trò
        chuyện trong `chats`. Nếu không migrate thì lịch sử cũ biến mất khỏi app.
        """
        if get_setting("chat_migrated_v1", False):
            return ""
        old = get_history()
        d = _load_all()
        d["ai_history"] = []
        d["chat_migrated_v1"] = True
        if not old:
            _save_all(d)
            return ""
        msgs = []
        for h in reversed(old[:40]):           # store để mới trước → cũ trước
            if not isinstance(h, dict):
                continue
            ts = float(h.get("ts") or 0)
            if h.get("input"):
                msgs.append({"role": "user", "text": str(h["input"]), "ts": ts})
            if h.get("output"):
                msgs.append({"role": "assistant", "text": str(h["output"]), "ts": ts,
                             "kind": str(h.get("type") or "")})
        c = {"id": uuid.uuid4().hex[:8], "title": "Lịch sử cũ (trước khi có nhiều chat)",
             "created": msgs[0]["ts"] if msgs else _now(), "updated": _now(),
             "model": "", "messages": msgs[-MAX_CHAT_MSGS:]}
        chats = [x for x in (d.get("chats") or []) if isinstance(x, dict) and x.get("id") != c["id"]]
        d["chats"] = [c] + chats[:MAX_CHATS - 1]
        d["chat_current"] = c["id"]
        _save_all(d)
        return c["id"]

    # ============================ CUỘC TRÒ CHUYỆN ============================
    # Mỗi cuộc trò chuyện: {id, title, created, updated, model, messages:[{role,text,ts,kind}]}
    # `messages` lưu TEXT THÔ của AI (giữ nguyên markdown để mở lại vẫn render như
    # lúc mới nhận); phần hiển thị luôn đi qua md.py nên không bao giờ lộ dấu thừa.

def _now() -> float:
    return time.time()

def _clean_conv(c: dict) -> dict:
    """Chuẩn hoá + cắt bớt một cuộc trò chuyện nạp từ đĩa (dữ liệu cũ có thể lệch kiểu)."""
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
        "title": str(c.get("title") or "Cuộc trò chuyện"),
        "created": float(c.get("created") or 0),
        "updated": float(c.get("updated") or c.get("created") or 0),
        "model": str(c.get("model") or ""),
        "messages": msgs[-MAX_CHAT_MSGS:],
    }

def get_conversations() -> list[dict]:
    """Danh sách cuộc trò chuyện, MỚI NHẤT TRƯỚC."""
    out = [_clean_conv(c) for c in (_load_all().get("chats") or []) if isinstance(c, dict)]
    out.sort(key=lambda c: c["updated"] or c["created"], reverse=True)
    return out

def get_conversation(cid: str) -> dict | None:
    for c in get_conversations():
        if c["id"] == cid:
            return c
    return None

def new_conversation(title: str = "Cuộc trò chuyện mới", model: str = "") -> dict:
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
        """Ghi đè cuộc trò chuyện theo id, đưa lên đầu, cắt bớt nếu vượt giới hạn."""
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
                x["title"] = (title or "").strip()[:120] or "Cuộc trò chuyện"
                x["updated"] = _now()
                break
        _save_all(d)

def current_conversation_id() -> str:
    return str(_load_all().get("chat_current") or "")

def set_current_conversation_id(cid: str) -> None:
    with _LOCK:
        d = _load_all()
        d["chat_current"] = cid or ""
        _save_all(d)

def chat_title_from(text: str) -> str:
    """Tên cuộc trò chuyện lấy từ câu hỏi đầu tiên (1 dòng, 60 ký tự)."""
    t = " ".join(str(text or "").split())
    return (t[:57] + "…") if len(t) > 60 else (t or "Cuộc trò chuyện mới")


# ============================ ĐẾM REQUEST (QUOTA) ============================
# Lưu theo ngày UTC để khởi động lại app không bị đếm lại từ 0 — quota free của
# OpenRouter là "1000 request/ngày UTC", tính cả request đi qua app này lẫn mọi
# thứ khác dùng chung key, nên đếm lại từ đầu là cách nhanh nhất để cháy quota.
USAGE_KEEP_DAYS = 7


def get_usage(utc_date: str) -> dict:
    """Số liệu dùng request của 1 ngày UTC."""
    d = _load_all().get("usage", {})
    v = d.get(utc_date)
    return dict(v) if isinstance(v, dict) else {}


def save_usage(utc_date: str, data: dict) -> None:
    with _LOCK:
        """Ghi số liệu 1 ngày UTC + dọn ngày cũ (giữ tối đa USAGE_KEEP_DAYS)."""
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
    runs = _load_all().get("crew_runs", [])
    for r in runs:
        if isinstance(r, dict) and r.get("id") == run_id:
            return r
    return None


def save_crew_run(run: dict) -> None:
    with _LOCK:
        """Lưu/khoá một lần chạy crew. Giữ tối đa 20 lần gần nhất trong store.json
        (phần thật nằm ở thư mục run/, ở đây chỉ chỉ mục để app mở lại được)."""
        d = _load_all()
        runs = [x for x in (d.get("crew_runs") or [])
                if isinstance(x, dict) and x.get("id") != run.get("id")]
        d["crew_runs"] = [run] + runs[:19]
        _save_all(d)
