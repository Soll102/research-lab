"""Gọi API tin tức + GitHub + OpenRouter. Dùng requests đồng bộ (chạy trong QThread)."""
from __future__ import annotations
import datetime as dt
import html
import json
import re
import xml.etree.ElementTree as _ET
from concurrent.futures import ThreadPoolExecutor
import requests
from . import config

TIMEOUT = 15
HEADERS_GH = {"Accept": "application/vnd.github+json", "User-Agent": "NewsReports-PySide"}
HEADERS_WEB = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NewsReports",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}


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
    r = requests.get(config.ARXIV_API, params={
        "search_query": search,
        "start": 0,
        "max_results": max(1, min(max_results * 2 if year_range else max_results, 50)),
        "sortBy": sort_by,
        "sortOrder": "descending",
    }, headers={"User-Agent": "NewsReports/1.0"}, timeout=25)
    r.raise_for_status()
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
    r = requests.get(config.SEMANTIC_SCHOLAR_API, params={
        "query": query,
        "year": year_param,
        "limit": max(1, min(limit, 50)),
        "sort": "citationCount",
        "fields": "title,abstract,authors,year,url,openAccessPdf,citationCount,venue,publicationDate,externalIds",
    }, headers={"User-Agent": "NewsReports/1.0"}, timeout=25)
    r.raise_for_status()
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
        out.append({
            "id": f"oa-{w.get('id', '')}",
            "source": "OpenAlex",
            "arxiv_id": "",
            "title": w.get("title", "") or "",
            "authors": authors,
            "abstract": "",
            "published": w.get("publication_date", "") or "",
            "updated": "",
            "url": doi or (w.get("id", "") or ""),
            "pdf_url": pdf,
            "categories": [],
            "citations": w.get("cited_by_count", 0) or 0,
            "venue": ((w.get("primary_location") or {}).get("source") or {}).get("display_name", "") or "",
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
        raise RuntimeError(_http_error(r.status_code, r.text))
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
        raise RuntimeError(_http_error(r.status_code, r.text))
    acc = ""
    buf = b""
    # Đọc byte thô rồi tự decode UTF-8: iter_lines(decode_unicode=True) của requests
    # decode SSE bằng latin-1 (stream không có charset) → vỡ tiếng Việt ("ChÃ o báº¡n!").
    for chunk in r.iter_content(chunk_size=1024):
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
                delta = (j.get("choices") or [{}])[0].get("delta") or {}
                piece = delta.get("content") or ""
            except Exception:
                continue
            if piece:
                acc += piece
                yield acc
    if not acc.strip():
        raise RuntimeError("AI không trả về nội dung.")


def _summarize_msgs(news: list, repos: list, papers: list = ()) -> list[dict]:
    lines = [f"{i + 1}. {n['title']}\n   Link: {n['url']}" for i, n in enumerate(news)]
    lines += [f"{len(news) + i + 1}. {r['full_name']} — {r['desc']}\n   Link: {r['url']}"
              for i, r in enumerate(repos)]
    if papers:
        base = len(news) + len(repos)
        lines += [f"{base + i + 1}. [paper] {p['title']} — {(p.get('abstract') or '')[:200]}\n   Link: {p['url']}"
                  for i, p in enumerate(papers)]
    return [
        {"role": "system", "content": (
            "Bạn là trợ lý tin công nghệ tiếng Việt. Hãy TÓM TẮT CHI TIẾT VÀ ĐẦY ĐỦ — "
            "KHÔNG tóm tắt ngắn gọn. Với mỗi mục hãy nêu: bối cảnh, nội dung chính, "
            "số liệu/chi tiết đáng chú ý, điểm mạnh và hạn chế nếu có, và vì sao nó quan trọng "
            "với lập trình viên. Trình bày Markdown rõ ràng, có tiêu đề cho từng mục, "
            "viết tiếng Việt có dấu đầy đủ.")},
        {"role": "user", "content": "Tóm tắt chi tiết (đầy đủ ý, không viết ngắn) các mục sau bằng tiếng Việt:\n\n" + "\n\n".join(lines)},
    ]


def _ideas_msgs(news: list, repos: list, papers: list = ()) -> list[dict]:
    n = "\n".join(f"{i + 1}. {x['title']} ({x['url']})" for i, x in enumerate(news)) or "(chưa chọn tin)"
    r = "\n".join(f"{i + 1}. {x['full_name']} — {x['desc']} [{x['lang']}]" for i, x in enumerate(repos)) or "(chưa chọn repo)"
    pp = "\n".join(f"{i + 1}. {x['title']} [{(x.get('venue') or x.get('source') or '')}]"
                   for i, x in enumerate(papers)) or "(chưa chọn paper)"
    return [
        {"role": "system", "content": "Bạn là cố vấn sản phẩm. Đề xuất ý tưởng khả thi 2-4 tuần cho dev Việt Nam. Mỗi ý tưởng: tên, vấn đề, giải pháp, tech stack, bước đầu tiên."},
        {"role": "user", "content": f"Tin tức:\n{n}\n\nRepo trending:\n{r}\n\nPaper nghiên cứu:\n{pp}\n\nGợi ý 5 ý tưởng project/startup mới. Tiếng Việt."},
    ]


def _ask_msgs(context: str, question: str) -> list[dict]:
    return [
        {"role": "system", "content": "Bạn là trợ lý công nghệ, trả lời tiếng Việt, ngắn gọn nhưng đủ sâu."},
        {"role": "user", "content": f"Ngữ cảnh:\n{context}\n\nCâu hỏi: {question}"},
    ]


def summarize(news: list, repos: list, api_key: str, model: str, papers: list = ()) -> str:
    return _chat(_summarize_msgs(news, repos, papers), api_key, model)


def summarize_stream(news: list, repos: list, api_key: str, model: str, papers: list = ()):
    return _chat_stream(_summarize_msgs(news, repos, papers), api_key, model)


def suggest_ideas(news: list, repos: list, api_key: str, model: str, papers: list = ()) -> str:
    return _chat(_ideas_msgs(news, repos, papers), api_key, model)


def suggest_ideas_stream(news: list, repos: list, api_key: str, model: str, papers: list = ()):
    return _chat_stream(_ideas_msgs(news, repos, papers), api_key, model)


def ask(context: str, question: str, api_key: str, model: str) -> str:
    return _chat(_ask_msgs(context, question), api_key, model)


def ask_stream(context: str, question: str, api_key: str, model: str):
    return _chat_stream(_ask_msgs(context, question), api_key, model)
