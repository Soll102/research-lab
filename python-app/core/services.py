"""Gọi API tin tức + GitHub + OpenRouter. Dùng requests đồng bộ (chạy trong QThread)."""
from __future__ import annotations
import datetime as dt
import html
import json
import re
import threading
import time
import xml.etree.ElementTree as _ET
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote as _quote
import requests
from . import config

TIMEOUT = 15
HEADERS_GH = {"Accept": "application/vnd.github+json", "User-Agent": "NewsReports-PySide"}
HEADERS_WEB = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NewsReports",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}

# arXiv yêu cầu không quá 1 request / 3 giây. Crew bắn 2 truy vấn liên tiếp nên
# phải tự giãn cách, nếu không sẽ bị timeout/throttle (đã gặp thật: "HTTPSC..."
# giữa lượt chạy). Khoá để an toàn khi nhiều thread cùng gọi.
ARXIV_MIN_GAP = 2.0
_arxiv_lock = threading.Lock()
_arxiv_last = [0.0]


def _polite_arxiv():
    """Chờ cho đủ giãn cách tối thiểu giữa 2 lần gọi arXiv."""
    with _arxiv_lock:
        wait = ARXIV_MIN_GAP - (time.monotonic() - _arxiv_last[0])
    if wait > 0:
        time.sleep(wait)
    with _arxiv_lock:
        _arxiv_last[0] = time.monotonic()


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


def _github_search_api(q: str, sort: str, per_page: int, token: str) -> list[dict]:
    """Gọi GitHub Search API, trả danh sách repo đã chuẩn hoá.

    Dùng chung cho trending-fallback và tìm kiếm trực tiếp. Lỗi 403/429 được
    đổi thành thông báo tiếng Việt có hướng xử lý (thêm token).
    """
    import os
    import time as _time
    headers = dict(HEADERS_GH)
    token = token or os.environ.get("GITHUB_TOKEN", "")
    if token:  # có token thì Search API tăng từ 10 lên 30 request/phút
        headers["Authorization"] = f"Bearer {token}"
    if sort not in ("stars", "forks", "updated"):
        sort = "stars"
    r = requests.get(config.GITHUB_SEARCH,
                     params={"q": q, "sort": sort, "order": "desc",
                             "per_page": max(1, min(int(per_page or 25), 50))},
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


def search_repos(query: str, language: str = "", per_page: int = 25,
                 token: str = "", sort: str = "stars") -> list[dict]:
    """Tìm repo GitHub theo từ khoá (Search API). sort: stars | forks | updated.

    Khác trending (repo hot theo kỳ): tìm kiếm trả repo khớp từ khoá nhất,
    không có số "+N sao trong kỳ" nên card chỉ hiện tổng sao/forks.
    """
    q = (query or "").strip()
    if not q:
        return []
    if language:
        # Ngôn ngữ có dấu cách (vd "Jupyter Notebook") phải bọc ngoặc kép,
        # không GitHub parse sai từ khoá.
        lang = language.strip()
        q += f' language:"{lang}"' if " " in lang else f" language:{lang}"
    if sort not in ("stars", "forks", "updated"):
        sort = "stars"
    return _github_search_api(q, sort, max(1, min(per_page, 50)), token)


def _search_trending(range_: str, language: str, per_page: int, token: str) -> list[dict]:
    """Cách cũ: Search API xấp xỉ trending (chỉ dùng khi scrape lỗi)."""
    q = _trending_query(range_)
    if language:
        lang = language.strip()
        q += f' language:"{lang}"' if " " in lang else f" language:{lang}"
    return _github_search_api(q, "stars", per_page, token)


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


# ================= RESEARCH PAPERS (arXiv / HF / Semantic Scholar / OpenAlex) =================
# Nguồn free, không cần key. Port từ papers-variant, giữ nguyên logic gốc.


def _clean_text(s) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _arxiv_to_paper(entry) -> dict:
    ns = {"atom": "http://www.w3.org/2005/Atom",
          "arxiv": "http://arxiv.org/schemas/atom"}

    def _txt(tag: str) -> str:
        el = entry.find(f"atom:{tag}", ns)
        return (el.text or "").strip() if el is not None and el.text else ""

    pid = _txt("id")  # https://arxiv.org/abs/2601.12345v1
    arxiv_id = pid.rsplit("/abs/", 1)[-1] if "/abs/" in pid else pid
    authors = [a.find("atom:name", ns).text.strip()
               for a in entry.findall("atom:author", ns)
               if a.find("atom:name", ns) is not None]
    pdf_url = ""
    for link in entry.findall("atom:link", ns):
        if link.get("title") == "pdf" or (link.get("type") or "") == "application/pdf":
            pdf_url = link.get("href", "")
            break
    if not pdf_url and arxiv_id:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
    cats = [c.get("term", "") for c in entry.findall("atom:category", ns)]
    return {
        "id": f"arxiv-{arxiv_id}",
        "source": "arXiv",
        "arxiv_id": arxiv_id,
        "title": _clean_text(_txt("title")),
        "authors": authors,
        "abstract": _clean_text(_txt("summary")),
        "published": _txt("published"),
        "updated": _txt("updated"),
        "url": pid or f"https://arxiv.org/abs/{arxiv_id}",
        "pdf_url": pdf_url,
        "categories": cats,
        "citations": 0,
        "venue": ", ".join(cats[:3]),
    }


def _parse_year_range(year_range="") -> tuple:
    """'2025-2026' -> (2025, 2026); 'Tất cả'/'' -> (0, 0)."""
    if isinstance(year_range, (tuple, list)) and len(year_range) == 2:
        try:
            a, b = int(year_range[0]), int(year_range[1])
            return (min(a, b), max(a, b)) if a and b else (0, 0)
        except Exception:
            return (0, 0)
    nums = [int(x) for x in re.findall(r"20\d{2}", str(year_range or ""))]
    if not nums:
        return (0, 0)
    if len(nums) == 1:
        return (nums[0], nums[0])
    return (min(nums[0], nums[1]), max(nums[0], nums[1]))


def _paper_year(p: dict) -> int:
    for k in ("published", "updated"):
        m = re.search(r"(20\d{2})", str(p.get(k, "") or ""))
        if m:
            try:
                return int(m.group(1))
            except Exception:
                pass
    try:
        return int(p.get("year", 0) or 0)
    except Exception:
        return 0


def _filter_by_year(papers: list, year_range) -> list:
    yf, yt = _parse_year_range(year_range)
    if not yf and not yt:
        return papers
    return [p for p in papers if yf <= _paper_year(p) <= yt or _paper_year(p) == 0][:50]


def fetch_arxiv(query: str = "artificial intelligence LLM",
                categories: str = "cat:cs.AI+OR+cat:cs.CL+OR+cat:cs.CV+OR+cat:cs.LG",
                max_results: int = 25,
                sort_by: str = "submittedDate",
                year_range="") -> list:
    """Paper AI mới nhất từ arXiv. sort_by: submittedDate | relevance."""
    sort_by = sort_by if sort_by in ("relevance", "lastUpdatedDate", "submittedDate") else "submittedDate"
    q = (query or "").strip()
    if categories and q:
        search = f"({q})+AND+({categories})"
    else:
        search = q or categories or "cat:cs.AI"
    if ":" not in search.replace("https://", ""):
        search = f"all:{search}"
    params = {
        "search_query": search,
        "start": 0,
        "max_results": max(1, min(max_results * 2 if year_range else max_results, 50)),
        "sortBy": sort_by,
        "sortOrder": "descending",
    }
    # thử lại 1 lần khi lỗi mạng thoáng qua (timeout/reset giữa chừng rất hay gặp
    # ở export.arxiv.org); kèm giãn cách theo đúng yêu cầu của arXiv
    last_err: Exception | None = None
    for hop in range(2):
        try:
            _polite_arxiv()
            r = requests.get(config.ARXIV_API, params=params,
                             headers={"User-Agent": "NewsReports/1.0"}, timeout=25)
            r.raise_for_status()
            break
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(2.0)
    else:
        raise last_err or RuntimeError("arXiv không phản hồi")
    root = _ET.fromstring(r.text)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    papers = [_arxiv_to_paper(e) for e in root.findall("atom:entry", ns)]
    if year_range:
        papers = _filter_by_year(papers, year_range)[:max_results]
    return papers[:max_results] if max_results else papers


def fetch_hf_daily(date: str = "", limit: int = 25) -> list:
    """Paper hot nhất ngày từ HuggingFace Daily Papers (có upvote cộng đồng)."""
    if not date:
        date = dt.date.today().isoformat()
    r = requests.get(config.HF_DAILY_PAPERS,
                     params={"date": date, "limit": max(1, min(limit, 50))},
                     headers=HEADERS_WEB, timeout=20)
    r.raise_for_status()
    data = r.json()
    items = data if isinstance(data, list) else data.get("papers", data.get("data", []))
    out = []
    for p in items:
        paper = p.get("paper", p) if isinstance(p, dict) else {}
        arxiv_id = paper.get("id") or p.get("id") or ""
        pdf = f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else ""
        out.append({
            "id": f"hf-{arxiv_id or paper.get('title', '')[:30]}",
            "source": "HF Daily",
            "arxiv_id": arxiv_id,
            "title": paper.get("title", "") or p.get("title", ""),
            "authors": [a.get("name", "") if isinstance(a, dict) else str(a)
                        for a in (paper.get("authors", []) or p.get("authors", []))][:8],
            "abstract": paper.get("summary", "") or p.get("summary", "") or "",
            "published": paper.get("publishedAt", "") or p.get("publishedAt", "") or date,
            "updated": "",
            "url": f"https://huggingface.co/papers/{arxiv_id}" if arxiv_id else "https://huggingface.co/papers",
            "pdf_url": pdf,
            "categories": [],
            "citations": 0,
            "upvotes": p.get("upvotes", paper.get("upvotes", 0)) or 0,
            "venue": "HuggingFace Daily Papers",
        })
    # fallback hôm qua nếu hôm nay chưa có (cuối tuần / lệch múi giờ)
    if not out:
        y = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        if date != y:
            return fetch_hf_daily(y, limit)
    return out


def fetch_hf_search(query: str = "", limit: int = 12) -> list:
    """Tìm paper theo từ khoá trên HuggingFace Papers (có upvote cộng đồng).

    Khác `fetch_hf_daily` (chỉ lấy paper hot theo ngày, không tra theo chủ đề).
    API public, không cần key: GET /api/papers/search?q=... → list các item, mỗi
    item có `paper: {id (arXiv id), title, authors[], publishedAt, summary?}` và
    các trường top-level `title/summary/upvoted/publishedAt`. Cả hai tầng đều
    phải đọc được vì field xuất hiện không đồng đều giữa các item.
    """
    q = (query or "").strip()
    if not q:
        return []
    r = requests.get(config.HF_PAPERS_SEARCH, params={"q": q},
                     headers=HEADERS_WEB, timeout=20)
    r.raise_for_status()
    data = r.json()
    items = data if isinstance(data, list) else data.get("papers", data.get("data", []))
    out = []
    for p in items[: max(1, min(limit * 2, 60))]:
        if not isinstance(p, dict):
            continue
        paper = p.get("paper") if isinstance(p.get("paper"), dict) else {}
        arxiv_id = str(paper.get("id") or p.get("id") or "").strip()
        authors = []
        for a in (paper.get("authors", []) or p.get("authors", []))[:8]:
            name = a.get("name", "") if isinstance(a, dict) else str(a)
            if name:
                authors.append(name)
        published = (paper.get("publishedAt") or p.get("publishedAt") or "")
        out.append({
            "id": f"hf-{arxiv_id or (paper.get('title') or p.get('title', ''))[:30]}",
            "source": "HF Papers",
            "arxiv_id": arxiv_id,
            "title": paper.get("title", "") or p.get("title", ""),
            "authors": authors,
            "abstract": paper.get("summary", "") or p.get("summary", "") or "",
            "published": published,
            "updated": "",
            "url": (f"https://huggingface.co/papers/{arxiv_id}" if arxiv_id
                    else "https://huggingface.co/papers"),
            "pdf_url": f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else "",
            "categories": [],
            "citations": 0,
            "upvotes": int(p.get("upvoted", paper.get("upvoted", 0)) or 0),
            "venue": "HuggingFace Papers",
        })
        if len(out) >= max(1, limit):
            break
    return out


def fetch_semantic_scholar_hot(query: str = "large language model",
                               year_from: int = 2025,
                               limit: int = 25,
                               year_to: int = 0,
                               year_range="") -> list:
    """Paper nhiều trích dẫn từ Semantic Scholar. Free, không cần key."""
    if year_range:
        yf, yt = _parse_year_range(year_range)
        if yf:
            year_from = yf
        if yt:
            year_to = yt
    year_param = f"{year_from}-{year_to}" if year_to else f"{year_from}-"
    params = {
        "query": query,
        "year": year_param,
        "limit": max(1, min(limit, 50)),
        "sort": "citationCount",
        "fields": "title,abstract,authors,year,url,openAccessPdf,citationCount,venue,publicationDate,externalIds",
    }
    # S2 bulk API rate-limit rất gắt khi không có key (429 liên tục, đo thật).
    # Thử lại 1 lần sau vài giây thay vì bỏ luôn nguồn này.
    last_err: Exception | None = None
    r = None
    for hop in range(2):
        try:
            r = requests.get(config.SEMANTIC_SCHOLAR_API, params=params,
                             headers={"User-Agent": "NewsReports/1.0"}, timeout=25)
            r.raise_for_status()
            break
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(5.0)
    if r is None:
        raise last_err or RuntimeError("Semantic Scholar không phản hồi")
    out = []
    for p in (r.json().get("data") or [])[:max(1, min(limit, 50))]:
        ext = p.get("externalIds") or {}
        arxiv_id = ext.get("ArXiv") or ""
        pdf = (p.get("openAccessPdf") or {}).get("url", "") or \
            (f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else "")
        out.append({
            "id": f"s2-{p.get('paperId', p.get('title', ''))}",
            "source": "Semantic Scholar",
            "arxiv_id": arxiv_id,
            "title": p.get("title", ""),
            "authors": [a.get("name", "") for a in (p.get("authors") or [])][:8],
            "abstract": p.get("abstract", "") or "",
            "published": p.get("publicationDate", "") or str(p.get("year", "")),
            "updated": "",
            "url": p.get("url", "") or f"https://arxiv.org/abs/{arxiv_id}",
            "pdf_url": pdf,
            "categories": [],
            "citations": p.get("citationCount", 0) or 0,
            "venue": p.get("venue", "") or "",
        })
    return out


def _openalex_abstract(work: dict) -> str:
    """Dựng lại abstract từ `abstract_inverted_index` của OpenAlex.

    OpenAlex không trả abstract dạng chuỗi mà trả chỉ mục ngược
    `{từ: [vị trí...]}` (để tiết kiệm băng thông). Dựng lại bằng cách đặt từng
    từ đúng vị trí và nối lại. Trả "" nếu không có chỉ mục (một số work thiếu).
    """
    inv = (work or {}).get("abstract_inverted_index") or {}
    if not isinstance(inv, dict) or not inv:
        return ""
    try:
        size = max(max(v) for v in inv.values() if v) + 1
        words = [""] * size
        for w, poses in inv.items():
            for i in poses:
                if 0 <= int(i) < size and not words[int(i)]:
                    words[int(i)] = str(w)
        return re.sub(r"\s+", " ", " ".join(w for w in words if w)).strip()
    except Exception:
        return ""


def fetch_openalex_hot(query: str = "artificial intelligence",
                       year_from: int = 2025,
                       per_page: int = 25,
                       year_to: int = 0,
                       year_range="") -> list:
    """Paper trích dẫn nhiều nhất từ OpenAlex (250M+ works, free, không key)."""
    if year_range:
        yf, yt = _parse_year_range(year_range)
        if yf:
            year_from = yf
        if yt:
            year_to = yt
    filt = f"from_publication_date:{year_from}-01-01"
    if year_to:
        filt += f",to_publication_date:{year_to}-12-31"
    r = requests.get(config.OPENALEX_API, params={
        "search": query,
        "filter": filt,
        "sort": "cited_by_count:desc",
        "per-page": max(1, min(per_page, 50)),
    }, headers={"User-Agent": "NewsReports/1.0 (mailto:newsreports@local)"}, timeout=25)
    r.raise_for_status()
    out = []
    for w in (r.json().get("results") or []):
        doi = w.get("doi", "") or ""
        pdf = (w.get("best_oa_location") or {}).get("pdf_url", "") or ""
        authors = []
        for a in (w.get("authorships") or [])[:8]:
            au = (a.get("author") or {}).get("display_name", "")
            if au:
                authors.append(au)
        # OpenAlex gom nhiều định danh trong `ids` — nhưng KHÔNG có key "arxiv"
        # riêng; arXiv id nằm trong DOI dạng 10.48550/arxiv.XXXX. Lấy nó để crew
        # đọc full-text qua ar5iv và để khử trùng chéo với kết quả arXiv/S2.
        arxiv_id = ""
        _ids = (w.get("ids") or {})
        for _k in ("arxiv", "arxiv_id"):
            _v = str(_ids.get(_k) or "")
            if _v:
                arxiv_id = _v.rsplit("/", 1)[-1].strip()
                break
        if not arxiv_id:
            _m = re.search(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})(v\d+)?",
                           str(_ids.get("doi") or ""), re.I)
            if _m:
                arxiv_id = _m.group(1)
        out.append({
            "id": f"oa-{w.get('id', '')}",
            "source": "OpenAlex",
            "arxiv_id": arxiv_id,
            "title": w.get("title", "") or "",
            "authors": authors,
            "abstract": _openalex_abstract(w),
            "published": w.get("publication_date", "") or "",
            "updated": "",
            "url": doi or (w.get("id", "") or ""),
            "pdf_url": pdf,
            "categories": [],
            "citations": w.get("cited_by_count", 0) or 0,
            "venue": ((w.get("primary_location") or {}).get("source") or {}).get("display_name", "") or "",
        })
    return out


def fetch_crossref(query: str = "", limit: int = 6) -> list:
    """Metadata học thuật rộng từ Crossref (free, không key). Thường KHÔNG có
    abstract — giá trị chính là DOI/venue/năm để khử trùng chéo và phủ nguồn
    journal (merge_papers tự bổ sung abstract từ nguồn khác khi trùng)."""
    kw = (query or "").strip()
    if not kw:
        return []
    r = requests.get("https://api.crossref.org/works", params={
        "query.bibliographic": kw,
        "rows": max(1, min(limit, 100)),
        "select": "DOI,title,author,published,URL,is-referenced-by-count,container-title",
    }, headers={"User-Agent": "NewsReports/1.0 (mailto:newsreports@local)"}, timeout=25)
    r.raise_for_status()
    out = []
    for w in ((r.json().get("message") or {}).get("items") or []):
        if not isinstance(w, dict):
            continue
        title = " ".join(w.get("title") or []).strip()
        if not title:
            continue
        authors = []
        for a in (w.get("author") or [])[:8]:
            if not isinstance(a, dict):
                continue
            nm = f"{a.get('given', '')} {a.get('family', '')}".strip()
            if nm:
                authors.append(nm)
        pub = ((w.get("published") or {}).get("date-parts") or [[]])[0]
        if not pub:
            # Có bản ghi chỉ có published-print / published-online.
            for _k in ("published-print", "published-online"):
                pub = ((w.get(_k) or {}).get("date-parts") or [[]])[0]
                if pub:
                    break
        year = str(pub[0]) if pub else ""
        doi = (w.get("DOI") or "").strip().lower()
        venue = " ".join(w.get("container-title") or []).strip()
        out.append({
            "id": f"cr-{doi}" if doi else f"cr-{_norm_doi_title(title)}",
            "source": "Crossref",
            "arxiv_id": "",
            "title": title,
            "authors": authors,
            "abstract": "",
            "published": f"{year}-01-01" if year else "",
            "updated": "",
            "url": f"https://doi.org/{doi}" if doi else (w.get("URL") or ""),
            "pdf_url": "",
            "categories": [],
            "citations": w.get("is-referenced-by-count", 0) or 0,
            "venue": venue,
            "doi": doi,
        })
    return out


def _norm_doi_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:40] or "notitle"


def _xml_text(el) -> str:
    """Text đầy đủ của element kể cả khi có markup con (<i>/<b>/<sup>...).

    `findtext()` chỉ lấy text trước thẻ con đầu tiên ("RAG with <i>Foo</i>" →
    "RAG with ") — abstract PubMed đầy thẻ định dạng nên bắt buộc itertext.
    """
    if el is None:
        return ""
    return "".join(el.itertext()).strip()


def _parse_pubmed_xml(text: str) -> list:
    """Đọc efetch XML của PubMed thành dict schema app. Lỗi parse → []."""
    try:
        root = _ET.fromstring(text)
    except Exception:
        return []
    out = []
    for art in root.findall(".//PubmedArticle"):
        pmid = (art.findtext("./MedlineCitation/PMID") or "").strip()
        title = _xml_text(art.find("./MedlineCitation/Article/ArticleTitle"))
        if not title:
            continue
        authors = []
        for au in art.findall("./MedlineCitation/Article/AuthorList/Author")[:8]:
            last = (au.findtext("LastName") or "").strip()
            fore = (au.findtext("ForeName") or "").strip()
            nm = f"{fore} {last}".strip()
            if nm:
                authors.append(nm)
        journal = (art.findtext("./MedlineCitation/Article/Journal/Title")
                   or art.findtext("./MedlineCitation/Article/Journal/ISOAbbreviation")
                   or "").strip()
        year = (art.findtext("./MedlineCitation/Article/Journal/JournalIssue/PubDate/Year")
                or art.findtext("./MedlineCitation/Article/ArticleDate/Year") or "").strip()
        if not year:
            # Có bài chỉ ghi khoảng chữ ("2023 Jan-Feb") trong MedlineDate.
            m = re.search(r"(19|20)\d{2}", art.findtext(
                "./MedlineCitation/Article/Journal/JournalIssue/PubDate/MedlineDate") or "")
            year = m.group(0) if m else ""
        abs_parts = []
        for a in art.findall("./MedlineCitation/Article/Abstract/AbstractText"):
            label = (a.get("Label") or a.get("NlmCategory") or "").strip()
            txt = _xml_text(a)
            if txt:
                abs_parts.append(f"[{label}] {txt}" if label else txt)
        abstract = "\n".join(abs_parts)
        doi = ""
        for el in art.findall("./PubmedData/ArticleIdList/ArticleId"):
            if (el.get("IdType") or "").lower() == "doi" and (el.text or "").strip():
                doi = el.text.strip().lower()
                break
        out.append({
            "id": f"pm-{pmid}" if pmid else f"pm-{_norm_doi_title(title)}",
            "source": "PubMed",
            "arxiv_id": "",
            "title": title,
            "authors": authors,
            "abstract": abstract,
            "published": f"{year}-01-01" if year else "",
            "updated": "",
            "url": f"https://doi.org/{doi}" if doi else (
                f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else ""),
            "pdf_url": "",
            "categories": [],
            "citations": 0,
            "venue": journal,
            "doi": doi,
        })
    return out


_NCBI_GAP = 0.4
_NCBI_LOCK = threading.Lock()
_NCBI_LAST = [0.0]


def fetch_pubmed(query: str = "", limit: int = 6) -> list:
    """Y sinh từ PubMed E-utilities (free, không key). Hai lượt gọi
    (esearch lấy id, efetch lấy chi tiết) nên giữ nhịp ≤3 req/s theo quy định NCBI."""
    kw = (query or "").strip()
    if not kw:
        return []
    n = max(1, min(limit, 100))
    r = requests.get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={
        "db": "pubmed", "term": kw, "retmax": n, "retmode": "json", "sort": "relevance",
    }, headers={"User-Agent": "NewsReports/1.0"}, timeout=25)
    r.raise_for_status()
    ids = [str(i) for i in
           ((r.json().get("esearchresult") or {}).get("idlist") or [])[:n]]
    if not ids:
        return []
    with _NCBI_LOCK:
        wait = _NCBI_GAP - (time.monotonic() - _NCBI_LAST[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r2 = requests.get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi", params={
                "db": "pubmed", "id": ",".join(ids), "retmode": "xml",
            }, headers={"User-Agent": "NewsReports/1.0"}, timeout=30)
            r2.raise_for_status()
            return _parse_pubmed_xml(r2.text)
        finally:
            _NCBI_LAST[0] = time.monotonic()


def fetch_europepmc(query: str = "", limit: int = 6) -> list:
    """Y sinh châu Âu từ Europe PMC (free, không key, có sẵn abstract)."""
    kw = (query or "").strip()
    if not kw:
        return []
    n = max(1, min(limit, 100))
    r = requests.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search", params={
        "query": kw, "format": "json", "pageSize": n, "resultType": "core",
    }, headers={"User-Agent": "NewsReports/1.0"}, timeout=25)
    r.raise_for_status()
    out = []
    for d in ((r.json().get("resultList") or {}).get("result") or []):
        if not isinstance(d, dict):
            continue
        title = (d.get("title") or "").strip()
        if not title:
            continue
        authors = [a.strip() for a in str(d.get("authorString") or "").split(", ") if a.strip()][:8]
        _ji = d.get("journalInfo") or {}
        _jj = _ji.get("journal") if isinstance(_ji, dict) else None
        journal = (_jj.get("title", "") if isinstance(_jj, dict) else "") or ""
        year = (str(d.get("pubYear") or "")
                or str(d.get("firstPublicationDate") or "")[:4]).strip()
        doi = (d.get("doi") or "").strip().lower()
        pmid = (d.get("pmid") or "").strip()
        out.append({
            "id": f"ep-{doi}" if doi else f"ep-{pmid or _norm_doi_title(title)}",
            "source": "Europe PMC",
            "arxiv_id": "",
            "title": title,
            "authors": authors,
            "abstract": (d.get("abstractText") or "").strip(),
            "published": f"{year}-01-01" if year else "",
            "updated": "",
            "url": f"https://doi.org/{doi}" if doi else (
                f"https://europepmc.org/article/MED/{pmid}" if pmid else ""),
            "pdf_url": "",
            "categories": [],
            "citations": d.get("citedByCount", 0) or 0,
            "venue": journal,
            "doi": doi,
        })
    return out


def fetch_doaj(query: str = "", limit: int = 6) -> list:
    """Bài open-access từ DOAJ (free, không key) — mạnh ở sức khỏe/môi trường."""
    kw = (query or "").strip()
    if not kw:
        return []
    n = max(1, min(limit, 100))
    r = requests.get(f"https://doaj.org/api/search/articles/{_quote(kw, safe='')}",
                     params={"pageSize": n},
                     headers={"User-Agent": "NewsReports/1.0"}, timeout=25)
    r.raise_for_status()
    out = []
    for d in (r.json().get("results") or []):
        if not isinstance(d, dict):
            continue
        b = d.get("bibjson") or {}
        if not isinstance(b, dict):
            continue
        title = (b.get("title") or "").strip()
        if not title:
            continue
        authors = [str(a.get("name") or "").strip()
                   for a in (b.get("author") or [])[:8] if isinstance(a, dict)]
        authors = [a for a in authors if a]
        year = str(b.get("year") or "").strip()
        doi = ""
        link = ""
        for ident in (b.get("identifier") or []):
            if not isinstance(ident, dict):
                continue
            t = (ident.get("type") or "").lower()
            v = (ident.get("id") or "").strip()
            if t == "doi" and v and not doi:
                doi = v.lower()
            if t == "url" and v and not link:
                link = v
        for ln in (b.get("link") or []):
            if not isinstance(ln, dict):
                continue
            if (ln.get("url") or "").strip() and not link:
                link = ln["url"].strip()
        journal = ((b.get("journal") or {}) if isinstance(b.get("journal"), dict)
                   else {}).get("title", "") or ""
        journal = journal.strip()
        out.append({
            "id": f"dj-{doi}" if doi else f"dj-{_norm_doi_title(title)}",
            "source": "DOAJ",
            "arxiv_id": "",
            "title": title,
            "authors": authors,
            "abstract": (b.get("abstract") or "").strip(),
            "published": f"{year}-01-01" if year else "",
            "updated": "",
            "url": f"https://doi.org/{doi}" if doi else link,
            "pdf_url": "",
            "categories": [],
            "citations": 0,
            "venue": journal,
            "doi": doi,
        })
    return out


def fetch_research(source: str, query: str, limit: int = 25, year_range="") -> list:
    """Router chung cho trang Papers. source: arxiv | hf | semantic | openalex."""
    s = (source or "arxiv").lower()
    if "hugging" in s or s.startswith("hf"):
        papers = fetch_hf_daily("", limit)
        return _filter_by_year(papers, year_range) if year_range else papers
    if "semantic" in s:
        yf, yt = _parse_year_range(year_range) if year_range else (2025, 0)
        return fetch_semantic_scholar_hot(query or "large language model",
                                          yf or 2025, limit, yt)
    if "openalex" in s:
        yf, yt = _parse_year_range(year_range) if year_range else (2025, 0)
        return fetch_openalex_hot(query or "artificial intelligence",
                                  yf or 2025, limit, yt)
    return fetch_arxiv(query or "artificial intelligence LLM",
                       max_results=limit, year_range=year_range)


def _http_error(status: int, body: str) -> str:
    """Đổi lỗi HTTP của OpenRouter thành thông báo tiếng Việt dễ hiểu."""
    if status == 429:
        return ("Model đang bị giới hạn lượt (429) — provider tạm hết quota. "
                "Đổi model ở combo góc phải trang AI (vd: cohere/north-mini-code:free) hoặc chờ vài phút.")
    if status == 401:
        return "API key không hợp lệ hoặc hết hạn (401) — kiểm tra lại ở mục Cài đặt."
    if status == 402:
        return "Tài khoản OpenRouter hết credit (402) — nạp thêm hoặc chọn model có hậu tố :free."
    if status == 404:
        return f"Không tìm thấy model (404) — kiểm tra lại ID model: {body[:120]}"
    if 500 <= status < 600:
        return f"OpenRouter đang lỗi phía họ ({status}) — thử lại sau ít phút."
    return f"OpenRouter lỗi {status}: {body[:200]}"


# ================================ LỚP AI ================================
# Một hàm duy nhất `stream_chat(messages, key, model)` chạy mọi loại lượt (tóm tắt /
# gợi ý / hỏi đáp). Trước đây mỗi loại một hàm riêng nên dễ lệch nhau; giờ prompt
# dựng ở đây, còn UI chỉ lo chuyện hiển thị.

# Độ dài câu trả lời (token) — chặn model miễn phí kéo dài không dứt.
LENGTH_CHOICES = {"Nhanh": 1200, "Vừa": 3000, "Sâu": 8000}
DEFAULT_LENGTH = "Vừa"

# Quy tắc định dạng dùng chung: đây là hàng phòng thủ thứ hai sau md.py. Nếu không
# nhắc, model hay trả về `**` lơ lửng, `###` dính liền câu, code fence không đóng —
# đúng loại "lỗi ký tự md" mà md.py phải dọn.
FORMAT_RULES = (
    "ĐỊNH DẠNG (bắt buộc):\n"
    "- Markdown chuẩn, tiếng Việt có dấu đầy đủ.\n"
    "- `##` cho tiêu đề mục, `- ` cho gạch đầu dòng, `**in đậm**` chỉ cho ý thật sự quan trọng.\n"
    "- Mọi dấu `**`, ` ``` `, `*`, `_` phải có dấu đóng tương ứng. TUYỆT ĐỐI không để dấu thừa ở cuối câu.\n"
    "- Code fence luôn có dấu mở và dấu đóng riêng dòng.\n"
    "- Không dùng bảng Markdown.\n"
    "- Trả lời thẳng nội dung, không mở đầu kiểu 'Dưới đây là...', không kết bằng lời hỏi lại."
)


# Các endpoint bắt buộc reasoning: gửi effort="none" sẽ bị 400
# ("Reasoning is mandatory for this endpoint and cannot be disabled.").
# Ghi nhớ sau lần đầu. QUAN TRỌNG: sau đó vẫn gửi effort="low" chứ không gửi
# rỗng — đo thật với prompt planner cho thấy bỏ hẳn tham số là cách chậm nhất
# và dễ hỏng nhất (reasoning phình to rồi TRẢ VỀ RỖNG trong khi effort=low cho
# ra nội dung trong 27s).
_NO_DISABLE_REASONING: set[str] = set()
FALLBACK_EFFORT = "low"


def _reasoning_field(model: str, effort: str, exclude: bool = True) -> dict:
    if model in _NO_DISABLE_REASONING:
        return {"reasoning": {"effort": FALLBACK_EFFORT, "exclude": exclude}}
    if not effort:
        return {}
    return {"reasoning": {"effort": effort, "exclude": exclude}}


def _mandatory_reasoning(r, model: str) -> bool:
    return (r.status_code == 400 and "reasoning" in (r.text or "").lower()
            and ("mandatory" in r.text.lower() or "cannot be disabled" in r.text.lower()))


def _post(messages: list[dict], api_key: str, model: str, max_tokens: int, stream: bool,
          effort: str = "", exclude_reasoning: bool = True, timeout=(20, 300)):
    if not api_key:
        raise RuntimeError("Chưa có OpenRouter API key. Vào mục Cài đặt để nhập key.")
    body = {"model": model, "messages": messages, "max_tokens": int(max_tokens)}
    if stream:
        body["stream"] = True
    if effort:
        # Model reasoning sinh reasoning TRƯỚC rồi mới sinh câu trả lời, và token
        # reasoning ĐẾM VÀO max_tokens. Không chặn thì một câu hỏi dễ ăn hết hạn
        # mức → content = null → "AI không trả về nội dung" dù request vẫn 200.
        # Đây là lỗi đã gặp thật.
        # effort: none = tắt, low = suy nghĩ ít, high = hết sức (chế độ "power").
        # exclude: bật thì không trả reasoning về (giữ mình sạch); tắt thì trả về
        # để đo được model suy nghĩ bao nhiêu (chỉ dùng ở chế độ hết sức).
        body.update(_reasoning_field(model, effort, exclude_reasoning))
    return requests.post(config.OPENROUTER_ENDPOINT, timeout=timeout,
                         headers={"Content-Type": "application/json",
                                  "Authorization": f"Bearer {api_key}",
                                  "HTTP-Referer": "https://newsreports.local",
                                  "X-Title": "NewsReports PySide"},
                         json=body, stream=stream)


def _usage_of(j: dict) -> dict:
    """Số token thật, gồm cả token reasoning (nếu provider có báo)."""
    u = j.get("usage") or {}
    comp = int(u.get("completion_tokens") or 0)
    rt = int((u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
    return {"prompt": int(u.get("prompt_tokens") or 0), "completion": comp,
            "reasoning": rt, "total": comp + rt}


def _content_of(delta_or_msg) -> str:
    """OpenRouter có model trả content dạng chuỗi, có model trả list các đoạn."""
    c = delta_or_msg
    if isinstance(c, list):
        return "".join(p.get("text", "") for p in c if isinstance(p, dict))
    if isinstance(c, str):
        return c
    return str(c or "")


def chat_stream(messages: list[dict], api_key: str, model: str,
                max_tokens: int = 3000, should_stop=None, stats: dict | None = None,
                effort: str = ""):
    """Generator SSE — yield toàn bộ text tích lũy sau mỗi đoạn nhận được.

    `should_stop()` → người dùng bấm Dừng: đóng stream và trả về phần đã có.
    `stats` (dict, cho UI đọc) nhận {'stopped':bool,'finish':str} để hiện
    "đã dừng" / "bị cắt do giới hạn độ dài".
    """
    if stats is None:
        stats = {}
    r = _post(messages, api_key, model, max_tokens, True, effort=effort)
    if _mandatory_reasoning(r, model):
        _NO_DISABLE_REASONING.add(model)
        r = _post(messages, api_key, model, max_tokens, True, effort=FALLBACK_EFFORT)
    if r.status_code != 200:
        raise RuntimeError(_http_error(r.status_code, r.text))
    acc = ""
    buf = b""
    # Đọc byte thô rồi tự decode UTF-8: iter_lines(decode_unicode=True) của requests
    # decode SSE bằng latin-1 (stream không có charset) → vỡ tiếng Việt ("ChÃ o báº¡n!").
    for chunk in r.iter_content(chunk_size=1024):
        if should_stop is not None and should_stop():
            stats["stopped"] = True
            break
        buf += chunk
        while b"\n" in buf:
            line_b, buf = buf.split(b"\n", 1)
            line = line_b.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                if not acc.strip():
                    raise RuntimeError("AI không trả về nội dung.")
                return
            try:
                j = json.loads(data)
            except Exception:
                continue
            piece = ""
            for ch in (j.get("choices") or [{}]):
                if not isinstance(ch, dict):
                    continue
                if ch.get("finish_reason"):
                    stats["finish"] = ch["finish_reason"]
                piece += _content_of((ch.get("delta") or {}).get("content"))
            if piece:
                acc += piece
                yield acc
    try:
        r.close()
    except Exception:
        pass
    if not acc.strip():
        raise RuntimeError("AI không trả về nội dung (model đã bị chặn hoặc không hỗ trợ).")


def _clip(items: list, n: int) -> list:
    return list(items)[:n] if n else list(items)


def _lines_for(news: list, repos: list, papers: list) -> str:
    out = []
    for i, n in enumerate(_clip(news, 30), 1):
        out.append(f"{i}. [tin] {n['title']}\n   Nguồn: {n['url']}")
    for i, r in enumerate(_clip(repos, 20), len(out) + 1):
        out.append(f"{i}. [repo] {r['full_name']} — {r.get('desc') or ''}\n   Link: {r['url']}")
    for i, p in enumerate(_clip(papers, 15), len(out) + 1):
        out.append(f"{i}. [paper] {p['title']} ({p.get('venue') or p.get('source') or ''}, "
                   f"{len(p.get('authors') or [])} tác giả)\n"
                   f"   Tóm tắt: {(p.get('abstract') or '')[:600]}\n   Link: {p.get('url') or ''}")
    return "\n\n".join(out) or "(không có mục nào được chọn)"


def _turns(history: list[dict], limit: int = 6) -> list[dict]:
    """Các lượt gần nhất của chính cuộc trò chuyện này → ngữ cảnh hỏi tiếp."""
    out = []
    for m in history[-limit:]:
        role = "user" if m.get("role") == "user" else "assistant"
        text = str(m.get("text") or "").strip()
        if text:
            out.append({"role": role, "content": text[:4000]})
    return out


def msgs_summarize(news: list, repos: list, papers: list, history=()) -> list[dict]:
    return [
        {"role": "system", "content": (
            "Bạn là trợ lý tin công nghệ tiếng Việt. Tóm tắt CHI TIẾT, ĐẦY ĐỦ — "
            "không rút gọn. Mỗi mục một tiêu đề `## <tên> (nguồn)`, rồi 3-6 gạch đầu dòng "
            "nêu: bối cảnh, nội dung chính, số liệu/chi tiết đáng chú ý, điểm mạnh, hạn chế. "
            "Kết mỗi mục bằng một dòng `**Vì sao quan trọng:** ...`. "
            "Cuối cùng có mục `## Tổng hợp` liệt kê xu hướng chung và điều gì đáng theo dõi.\n"
            + FORMAT_RULES)},
        *_turns(list(history), 4),
        {"role": "user", "content": "Tóm tắt chi tiết các mục sau:\n\n" + _lines_for(news, repos, papers)},
    ]


def msgs_ideas(news: list, repos: list, papers: list, history=()) -> list[dict]:
    return [
        {"role": "system", "content": (
            "Bạn là cố vấn sản phẩm. Đề xuất ý tưởng khả thi 2-4 tuần cho một dev Việt Nam. "
            "Mỗi ý tưởng: `## <tên ý tưởng>`, một dòng vấn đề, giải pháp, tech stack, "
            "bước đầu tiên cụ thể, rủi ro. Đưa 5 ý tưởng, ưu tiên ý khác biệt thật sự.\n"
            + FORMAT_RULES)},
        *_turns(list(history), 4),
        {"role": "user", "content": (
            "Dựa trên các mục đã chọn, gợi ý 5 ý tưởng project/startup mới.\n\n"
            + _lines_for(news, repos, papers))},
    ]


def msgs_ask(context: str, question: str, history=()) -> list[dict]:
    return [
        {"role": "system", "content": (
            "Bạn là trợ lý nghiên cứu công nghệ, trả lời tiếng Việt, đi thẳng vào vấn đề, "
            "không lặp lại câu hỏi. Nếu không biết thì nói thẳng không biết, không bịa.\n"
            + FORMAT_RULES)},
        *_turns(list(history), 8),
        {"role": "user", "content": (
            (f"Ngữ cảnh đang chọn trong app:\n{context}\n\n" if context else "")
            + f"Câu hỏi: {question}")},
    ]


def context_lines(n: list, r: list, p: list) -> str:
    """Ngữ cảnh gửi kèm câu hỏi: tiêu đề + mô tả + trích đoạn abstract."""
    lines = [f"- [tin] {x['title']} ({x['url']})" for x in n]
    lines += [f"- [repo] {x['full_name']}: {x.get('desc') or ''} ({x['url']})" for x in r]
    lines += [f"- [paper] {x['title']} — {(x.get('abstract') or '')[:400]}"
              f" ({x.get('url') or ''})" for x in p]
    return "\n".join(lines)


# ================== GỌI KHÔNG STREAM (cho crew, cần số token) ==================

DECISIONS_ENDPOINT = "https://openrouter.ai/api/alpha/decisions"


def decide_call(model: str, state, questions: dict, api_key: str,
                timeout=(20, 90)) -> dict:
    """Gọi Decisions endpoint (model ra quyết định, không phải chat).

    Khác chat/completions: body {model, state, questions}, trả typed answers
    {noul 0..1 | choice | score} kèm probabilities + usage.cost (USD).
    Trả {"answers", "usage", "model"} — raise RuntimeError khi HTTP lỗi.
    """
    if not (api_key or "").strip():
        raise RuntimeError("Decisions: thiếu API key.")
    r = requests.post(DECISIONS_ENDPOINT,
                      headers={"Authorization": f"Bearer {api_key}",
                               "Content-Type": "application/json",
                               "User-Agent": "NewsReports/1.0"},
                      json={"model": (model or "").strip(), "state": state,
                            "questions": questions or {}},
                      timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"Decisions lỗi {r.status_code}: {(r.text or '')[:300]}")
    try:
        j = r.json()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Decisions trả body không phải JSON (HTTP 200): {e}") from e
    if not isinstance(j, dict):
        raise RuntimeError("Decisions trả JSON lệch kiểu (không phải object).")
    return {"answers": j.get("answers") or {}, "usage": j.get("usage") or {},
            "model": j.get("model") or model}


def probe_decisions(model_id: str, api_key: str) -> dict:
    """Gọi thử decisions model (tốn 1 request). Tự chọn schema theo model:
    span-* cần state {input, output} + câu hỏi noul (đo thật, sai schema là 400);
    model khác giả định state tự do + noul (sai thì probe báo ok=False, đọc text
    để biết). Trả {"ok", "text", "ms"} như probe_model."""
    mid = (model_id or "").strip()
    t0 = time.time()
    try:
        if "/span-" in mid.lower() or mid.lower().startswith("span-"):
            state = {
                "input": [{"role": "user",
                           "content": "Paper: Reranking for RAG. Worth citing?"}],
                "output": {"role": "assistant",
                           "content": "This paper is relevant."},
            }
            questions = {"relevant": {
                "type": "noul",
                "instructions": "Is the paper relevant?",
                "criteria": {"true": "Relevant.", "false": "Not relevant."}}}
        else:
            state = {"ping": "1+1=?", "want": "one word: ok"}
            questions = {"ok": {
                "type": "noul",
                "instructions": "Reply true.",
                "criteria": {"true": "True.", "false": "False."}}}
        res = decide_call(mid, state, questions, api_key)
        ms = int((time.time() - t0) * 1000)
        cost = (res.get("usage") or {}).get("cost", "n/a")
        return {"ok": True,
                "text": f"answers={json.dumps(res['answers'], ensure_ascii=False)[:200]} "
                        f"cost={cost}",
                "ms": ms}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": f"{type(e).__name__}: {e}"[:300],
                "ms": int((time.time() - t0) * 1000)}


def probe_model(model_id: str, api_key: str, timeout=(20, 60)) -> dict:
    """Gọi thử 1 request ngắn để biết model có dùng được với key này không.

    Thường tốn đúng 1 request (kể cả khi lỗi); có thể thành 2 nếu endpoint bắt
    buộc reasoning (tự thử lại effort=low). Trả {"ok", "text", "ms"} — UI hiện
    thẳng, không cần đọc log. Model không tồn tại → 404, key bị chặn → 403,
    quá tải → 429.
    """
    t0 = time.time()
    try:
        out = chat_complete(
            [{"role": "user", "content": "Trả lời đúng một từ: ok"}],
            api_key, (model_id or "").strip(), max_tokens=50,
            retry_on_empty=False, timeout=timeout)
        return {"ok": True, "text": (out or "").strip()[:200],
                "ms": int((time.time() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": f"{type(e).__name__}: {e}"[:300],
                "ms": int((time.time() - t0) * 1000)}


def chat_complete(messages: list[dict], api_key: str, model: str, max_tokens: int = 3000,
                  should_stop=None, stats: dict | None = None, effort: str = "none",
                  retry_on_empty: bool = True, exclude_reasoning: bool = True,
                  timeout=(20, 300)) -> str:
    """Một lần gọi trọn vẹn, trả text + điền `stats['usage']`.

    Crew dùng hàm này thay `chat_stream` vì: (1) cần `usage` để đo tài nguyên mỗi
    request, (2) mỗi bước crew là một việc lớn, không cần hiện từng đoạn.

    `effort` bật/tắt reasoning (xem `_post`). Nếu model vẫn trả content rỗng —
    vì suy nghĩ hết hạn mức hoặc vì nó cố chừa chỗ cho suy nghĩ — thì thử lại
    một lần: tắt reasoning hẳn và nhân đôi max_tokens. Không có bước này thì một
    câu hỏi cỡ trung bình làm hỏng cả chặng.
    """
    if stats is None:
        stats = {}
    if should_stop is not None and should_stop():
        raise RuntimeError("Đã dừng.")
    r = _post(messages, api_key, model, max_tokens, False, effort=effort,
              exclude_reasoning=exclude_reasoning, timeout=timeout)
    if _mandatory_reasoning(r, model):
        # Endpoint này bắt buộc reasoning → không tắt được (400). Ghi nhớ và thử
        # lại ở mức "low" thay vì bỏ hẳn tham số: xem FALLBACK_EFFORT.
        _NO_DISABLE_REASONING.add(model)
        r = _post(messages, api_key, model, max_tokens, False, effort=FALLBACK_EFFORT,
                  exclude_reasoning=exclude_reasoning, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(_http_error(r.status_code, r.text))
    j = r.json()
    ch = (j.get("choices") or [{}])[0]
    text = _content_of((ch.get("message") or {}).get("content"))
    stats["usage"] = _usage_of(j)
    stats["usage"]["model"] = j.get("model") or model
    stats["finish"] = ch.get("finish_reason") or ""
    stats["reasoning_len"] = len((ch.get("message") or {}).get("reasoning") or "")
    # Text suy nghĩ thô — chỉ có khi caller xin (exclude_reasoning=False, vd crew
    # bật "Hiện suy nghĩ AI"). Giữ riêng khỏi text trả lời để không lọt vào báo cáo.
    stats["reasoning_text"] = "" if exclude_reasoning else _content_of(
        (ch.get("message") or {}).get("reasoning"))
    if not text.strip():
        if retry_on_empty and (stats["reasoning_len"] or stats["finish"] == "length"):
            r2 = _post(messages, api_key, model, int(max_tokens) * 2, False,
                       effort="none" if effort != "none" else "",
                       exclude_reasoning=exclude_reasoning, timeout=timeout)
            if r2.status_code == 200:
                j2 = r2.json()
                c2 = (j2.get("choices") or [{}])[0]
                t2 = _content_of((c2.get("message") or {}).get("content"))
                if t2.strip():
                    stats["usage"] = _usage_of(j2)
                    stats["usage"]["model"] = j2.get("model") or model
                    stats["finish"] = c2.get("finish_reason") or ""
                    stats["retried"] = True
                    # Làm mới reasoning theo lượt thành công — giữ số cũ của lượt
                    # rỗng là sai (viewer hiện suy nghĩ của câu trả lời khác).
                    stats["reasoning_len"] = len(
                        (c2.get("message") or {}).get("reasoning") or "")
                    stats["reasoning_text"] = "" if exclude_reasoning else _content_of(
                        (c2.get("message") or {}).get("reasoning"))
                    return t2
        if stats["reasoning_len"]:
            raise RuntimeError("Model chỉ suy nghĩ, không trả lời (hết max_tokens).")
        raise RuntimeError("AI không trả về nội dung.")
    return text
