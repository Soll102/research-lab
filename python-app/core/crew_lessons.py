"""Cross-run learning (AutoResearchClaw / MetaClaw equivalent).

Failures and warnings from each run are distilled into short lessons stored in
`%LOCALAPPDATA%\\NewsReports\\lessons.json`. The top lessons are injected into
the manager and critic prompts of later runs, so the same mistake is not
repeated. Pure code, 0 requests.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

MAX_LESSONS = 50
MAX_TEXT = 240


def _path(path=None) -> Path:
    if path is not None:
        return Path(path)
    from . import config
    return config.data_dir() / "lessons.json"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())[:MAX_TEXT]


def _key(text: str) -> str:
    return _norm(text).lower()[:120]


def load(path=None) -> list[dict]:
    p = _path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and x.get("text")]
    except Exception:
        pass
    return []


def save(lessons: list[dict], path=None) -> bool:
    p = _path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(lessons[:MAX_LESSONS], ensure_ascii=False, indent=2),
                     encoding="utf-8")
        return True
    except Exception:
        return False


def extract(summary: dict) -> list[dict]:
    """Distill lessons from one run summary (warnings, errors, failed steps)."""
    out: list[dict] = []
    if not isinstance(summary, dict):
        return out
    for w in (summary.get("warnings") or []):
        t = _norm(str(w))
        if len(t) >= 12:
            out.append({"text": t, "tag": "warning"})
    err = summary.get("error")
    if summary.get("status") in ("error", "rejected") and err:
        out.append({"text": _norm(f"Run ended {summary['status']}: {err}"), "tag": "error"})
    for s in (summary.get("steps") or []):
        if not isinstance(s, dict) or s.get("ok", True):
            continue
        note = _norm(str(s.get("note") or ""))
        title = _norm(str(s.get("title") or ""))
        if note and len(note) >= 10:
            out.append({"text": _norm(f"{title}: {note}"), "tag": s.get("stage") or "step"})
    return out


def record(new_lessons: list[dict], path=None) -> int:
    """Merge lessons (dedup by normalized text), bumping `count`. Returns added count."""
    lessons = load(path)
    index = {_key(x["text"]): x for x in lessons}
    added = 0
    for item in new_lessons or []:
        text = _norm(item.get("text") or "")
        if len(text) < 12:
            continue
        k = _key(text)
        if k in index:
            index[k]["count"] = int(index[k].get("count") or 1) + 1
            index[k]["last_seen"] = time.strftime("%Y-%m-%d")
        else:
            rec = {"text": text, "tag": item.get("tag") or "general", "count": 1,
                   "last_seen": time.strftime("%Y-%m-%d")}
            lessons.append(rec)
            index[k] = rec
            added += 1
    lessons.sort(key=lambda x: (-int(x.get("count") or 1), x.get("last_seen") or ""))
    save(lessons[:MAX_LESSONS], path)
    return added


def top(k: int = 5, path=None) -> list[dict]:
    lessons = load(path)
    lessons.sort(key=lambda x: (-int(x.get("count") or 1), x.get("last_seen") or ""))
    return lessons[:max(0, k)]


def prompt_block(k: int = 5, path=None) -> str:
    """Markdown bullet block for prompt injection; '' when there is nothing."""
    rows = top(k, path)
    if not rows:
        return ""
    lines = ["", "LESSONS FROM PREVIOUS RUNS (avoid repeating these mistakes):"]
    lines += [f"- {r['text']}" for r in rows]
    return "\n".join(lines) + "\n"


def record_run(crew, summary: dict, path=None) -> int:
    """Convenience: extract from a finished run and store it."""
    try:
        lessons = extract(summary)
        # include failed steps from the live crew (summary may be truncated)
        for s in (getattr(crew, "steps", []) or []):
            if not getattr(s, "ok", True) and (s.note or ""):
                lessons.append({"text": _norm(f"{s.title}: {s.note}"),
                                "tag": s.stage or "step"})
        return record(lessons, path)
    except Exception:
        return 0
