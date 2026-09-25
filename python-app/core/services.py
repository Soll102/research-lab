"""Gọi API tin tức + GitHub + OpenRouter. Dùng requests đồng bộ (chạy trong QThread)."""
from __future__ import annotations
import datetime as dt
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
import requests
from . import config

TIMEOUT = 15
HEADERS_GH = {"Accept": "application/vnd.github+json", "User-Agent": "NewsReports-PySide"}


def _hn_item(session: requests.Session, i: int) -> dict | None:
    """Tải 1 tin HN. Dùng chung Session để tái sử dụng kết nối (nhanh hơn nhiều)."""
    try:
        it = session.get(f"{config.HN_BASE}/item/{i}.json", timeout=TIMEOUT).json()
    except Exception:
        return None
    if not it or not it.get("title"):
        return None
    ts = it.get("time")
    return {
        "id": f"hn-{it.get('id')}",
        "source": "HackerNews",
        "title": it.get("title", ""),
        "url": it.get("url") or f"https://news.ycombinator.com/item?id={it.get('id')}",
        "points": it.get("score", 0),
        "comments": it.get("descendants", 0),
        "author": it.get("by", ""),
        "published": dt.datetime.fromtimestamp(ts).isoformat() if ts else "",
        "desc": "",
    }


def fetch_hackernews(kind: str = "top", limit: int = 25) -> list[dict]:
    endpoint = {"new": "newstories", "best": "beststories"}.get(kind, "topstories")
    with requests.Session() as s:
        ids = s.get(f"{config.HN_BASE}/{endpoint}.json", timeout=TIMEOUT).json()[:limit]
        # Tải song song 10 request/lượt thay vì nối tiếp → nhanh gấp ~5-8 lần
        with ThreadPoolExecutor(max_workers=10) as ex:
            items = list(ex.map(lambda i: _hn_item(s, i), ids))
    return [x for x in items if x]


def fetch_devto(per_page: int = 20) -> list[dict]:
    r = requests.get(f"{config.DEVTO_API}?per_page={per_page}&state=rising", timeout=TIMEOUT)
    r.raise_for_status()
    return [{
        "id": f"devto-{a.get('id')}",
        "source": "Dev.to",
        "title": a.get("title", ""),
        "url": a.get("url", ""),
        "points": a.get("public_reactions_count", 0),
        "comments": a.get("comments_count", 0),
        "author": (a.get("user") or {}).get("name", ""),
        "published": a.get("published_at", ""),
        "desc": a.get("description", ""),
        "tags": a.get("tag_list", []),
    } for a in r.json()]


def _trending_query(range_: str) -> str:
    """Query riêng cho từng khoảng thời gian (fallback khi scrape lỗi).

    Lưu ý: GitHub index số sao chậm ~24-48h với repo mới tạo, nên filter
    created + stars với cửa sổ 1 ngày luôn trả về rỗng. Tab Ngày dùng
    pushed (repo phổ biến có commit mới) thay cho created.
    """
    today = dt.date.today()
    if range_ == "daily":
        since = (today - dt.timedelta(days=1)).isoformat()
        return f"pushed:>{since} stars:>=50"
    if range_ == "weekly":
        since = (today - dt.timedelta(days=7)).isoformat()
        return f"created:>{since} stars:>50"
    since = (today - dt.timedelta(days=30)).isoformat()
    return f"created:>{since} stars:>100"


def _scrape_trending(range_: str, language: str) -> list[dict]:
    """Bóc tách trang github.com/trending — khớp 1:1 với web.

    Trang trending không có API chính thức; thuật toán của GitHub (số sao
    tăng trong khoảng thời gian, theo từng repo) không tái tạo được qua
    Search API nên phải đọc trực tiếp trang HTML.
    """
    url = config.GITHUB_TRENDING
    if language:
        url += "/" + language.strip().lower().replace(" ", "-")
    r = requests.get(url, params={"since": range_}, headers=HEADERS_GH, timeout=TIMEOUT)
    r.raise_for_status()
    text = r.text
    out = []
    for block in re.split(r'<article[^>]*class="Box-row', text)[1:]:
        m = re.search(r'<h2[^>]*>.*?href="/([^"]+)"', block, re.S)
        if not m:
            continue
        full_name = html.unescape(m.group(1)).strip()
        if full_name.count("/") != 1 or full_name.lower().startswith("sponsors/"):
            continue  # bỏ link sponsor / nút bấm không phải repo
        desc = ""
        p = re.search(r'<p class="[^"]*">\s*(.*?)\s*</p>', block, re.S)
        if p:
            desc = html.unescape(re.sub(r"<[^>]+>", "", p.group(1))).strip()
        lang = ""
        lm = re.search(r'itemprop="programmingLanguage">([^<]+)<', block)
        if lm:
            lang = html.unescape(lm.group(1)).strip()
        stars, forks = 0, 0
        s = re.search(r'href="/[^"]+/stargazers"[^>]*>(.*?)</a>', block, re.S)
        if s:
            n = re.search(r"([\d,]+)", re.sub(r"<[^>]+>", " ", s.group(1)))
            stars = int(n.group(1).replace(",", "")) if n else 0
        f = re.search(r'href="/[^"]+/forks"[^>]*>(.*?)</a>', block, re.S)
        if f:
            n = re.search(r"([\d,]+)", re.sub(r"<[^>]+>", " ", f.group(1)))
            forks = int(n.group(1).replace(",", "")) if n else 0
        pm = re.search(r"([\d,]+)\s+stars?\s+(today|this week|this month)", block)
        out.append({
            "id": f"gh-{full_name}",
            "full_name": full_name,
            "url": f"https://github.com/{full_name}",
            "desc": desc,
            "lang": lang,
            "stars": stars,
            "forks": forks,
            "stars_period": int(pm.group(1).replace(",", "")) if pm else 0,
            "period": pm.group(2) if pm else "",
            "owner": full_name.split("/")[0],
        })
    return out


def _search_trending(range_: str, language: str, per_page: int, token: str) -> list[dict]:
    """Cách cũ: Search API xấp xỉ trending (chỉ dùng khi scrape lỗi)."""
    import os
    import time as _time
    q = _trending_query(range_)
    if language:
        q += f" language:{language}"
    headers = dict(HEADERS_GH)
    token = token or os.environ.get("GITHUB_TOKEN", "")
    if token:  # có token thì Search API tăng từ 10 lên 30 request/phút
        headers["Authorization"] = f"Bearer {token}"
    r = requests.get(config.GITHUB_SEARCH,
                     params={"q": q, "sort": "stars", "order": "desc", "per_page": per_page},
                     headers=headers, timeout=TIMEOUT)
    if r.status_code in (403, 429):
        wait = ""
        try:
            secs = max(0, int(r.headers.get("x-ratelimit-reset", 0)) - int(_time.time()))
            if secs:
                wait = f" Thử lại sau khoảng {secs // 60} phút {secs % 60} giây."
        except Exception:
            pass
        raise RuntimeError(
            "GitHub giới hạn request (10 request/phút nếu không có token). "
            + wait.strip()
            + " Thêm GITHUB_TOKEN để tăng lên 30/phút."
        )
    r.raise_for_status()
    out = []
    for it in r.json().get("items", []):
        out.append({
            "id": it.get("id"),
            "full_name": it.get("full_name", ""),
            "url": it.get("html_url", ""),
            "desc": it.get("description") or "",
            "lang": it.get("language") or "",
            "stars": it.get("stargazers_count", 0),
            "forks": it.get("forks_count", 0),
            "owner": (it.get("owner") or {}).get("login", ""),
            "avatar": (it.get("owner") or {}).get("avatar_url", ""),
        })
    return out


def fetch_trending(range_: str = "daily", language: str = "", per_page: int = 25,
                   token: str = "") -> list[dict]:
    """Trending thật từ github.com/trending. Lỗi scrape → fallback Search API."""
    try:
        data = _scrape_trending(range_, language)
        if data:
            return data
    except Exception:
        pass
    return _search_trending(range_, language, per_page, token)


def _chat(messages: list[dict], api_key: str, model: str) -> str:
    if not api_key:
        raise RuntimeError("Chưa có OpenRouter API key. Vào mục Cài đặt để nhập key.")
    r = requests.post(config.OPENROUTER_ENDPOINT, timeout=60,
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {api_key}",
                               "HTTP-Referer": "https://newsreports.local",
                               "X-Title": "NewsReports PySide"},
                      json={"model": model, "messages": messages})
    if r.status_code != 200:
        raise RuntimeError(f"OpenRouter lỗi {r.status_code}: {r.text[:300]}")
    j = r.json()
    try:
        return j["choices"][0]["message"]["content"]
    except Exception:
        raise RuntimeError("AI không trả về nội dung.")


def _chat_stream(messages: list[dict], api_key: str, model: str):
    """Generator stream SSE từ OpenRouter — yield text tích lũy từng bước.

    Dùng cho UI hiển thị AI trả lời dần dần. Lỗi → raise (worker bắt).
    """
    if not api_key:
        raise RuntimeError("Chưa có OpenRouter API key. Vào mục Cài đặt để nhập key.")
    r = requests.post(config.OPENROUTER_ENDPOINT, timeout=(15, 180),
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {api_key}",
                               "HTTP-Referer": "https://newsreports.local",
                               "X-Title": "NewsReports PySide"},
                      json={"model": model, "messages": messages, "stream": True},
                      stream=True)
    if r.status_code != 200:
        raise RuntimeError(f"OpenRouter lỗi {r.status_code}: {r.text[:300]}")
    acc = ""
    for raw in r.iter_lines(decode_unicode=True):
        if not raw or not raw.startswith("data:"):
            continue
        data = raw[5:].strip()
        if data == "[DONE]":
            break
        try:
            j = json.loads(data)
            delta = (j.get("choices") or [{}])[0].get("delta") or {}
            piece = delta.get("content") or ""
        except Exception:
            continue
        if piece:
            acc += piece
            yield acc
    if not acc.strip():
        raise RuntimeError("AI không trả về nội dung.")


def _summarize_msgs(news: list[dict], repos: list[dict]) -> list[dict]:
    lines = [f"{i + 1}. {n['title']}\n   Link: {n['url']}" for i, n in enumerate(news)]
    lines += [f"{len(news) + i + 1}. {r['full_name']} — {r['desc']}\n   Link: {r['url']}"
              for i, r in enumerate(repos)]
    return [
        {"role": "system", "content": "Bạn là trợ lý tin công nghệ tiếng Việt. Tóm tắt ngắn gọn, gạch đầu dòng, nêu điểm chính + vì sao quan trọng với lập trình viên."},
        {"role": "user", "content": "Tóm tắt các tin sau bằng tiếng Việt:\n\n" + "\n\n".join(lines)},
    ]


def _ideas_msgs(news: list[dict], repos: list[dict]) -> list[dict]:
    n = "\n".join(f"{i + 1}. {x['title']} ({x['url']})" for i, x in enumerate(news)) or "(chưa chọn tin)"
    r = "\n".join(f"{i + 1}. {x['full_name']} — {x['desc']} [{x['lang']}]" for i, x in enumerate(repos)) or "(chưa chọn repo)"
    return [
        {"role": "system", "content": "Bạn là cố vấn sản phẩm. Đề xuất ý tưởng khả thi 2-4 tuần cho dev Việt Nam. Mỗi ý tưởng: tên, vấn đề, giải pháp, tech stack, bước đầu tiên."},
        {"role": "user", "content": f"Tin tức:\n{n}\n\nRepo trending:\n{r}\n\nGợi ý 5 ý tưởng project/startup mới. Tiếng Việt."},
    ]


def _ask_msgs(context: str, question: str) -> list[dict]:
    return [
        {"role": "system", "content": "Bạn là trợ lý công nghệ, trả lời tiếng Việt, ngắn gọn nhưng đủ sâu."},
        {"role": "user", "content": f"Ngữ cảnh:\n{context}\n\nCâu hỏi: {question}"},
    ]


def summarize(news: list[dict], repos: list[dict], api_key: str, model: str) -> str:
    return _chat(_summarize_msgs(news, repos), api_key, model)


def summarize_stream(news: list[dict], repos: list[dict], api_key: str, model: str):
    return _chat_stream(_summarize_msgs(news, repos), api_key, model)


def suggest_ideas(news: list[dict], repos: list[dict], api_key: str, model: str) -> str:
    return _chat(_ideas_msgs(news, repos), api_key, model)


def suggest_ideas_stream(news: list[dict], repos: list[dict], api_key: str, model: str):
    return _chat_stream(_ideas_msgs(news, repos), api_key, model)


def ask(context: str, question: str, api_key: str, model: str) -> str:
    return _chat(_ask_msgs(context, question), api_key, model)


def ask_stream(context: str, question: str, api_key: str, model: str):
    return _chat_stream(_ask_msgs(context, question), api_key, model)
