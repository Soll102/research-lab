"""Tool cho Data Agent (và các node khác) — HTTP thường, KHÔNG tốn quota suy luận.

Phạm vi trung thực của Data Agent trong app này: chỉ những API miễn phí đã có
sẵn (8 nguồn paper + tin tức HN/Dev.to + GitHub trending) và bộ dữ liệu đóng gói
của sklearn. KHÔNG có internet tổng quát, KHÔNG tải dataset ngoài — prompt của
node data phải nói rõ giới hạn này, nếu không model sẽ bịa số liệu thống kê.

8 nguồn paper bổ trợ nhau, không trùng lặp vai trò:
- arXiv: mới nhất theo chủ đề (sort submittedDate/relevance).
- Semantic Scholar: lọc theo số trích dẫn (sort citationCount) — bài có trọng lượng.
- OpenAlex: 250M+ works, tìm tốt với câu hỏi tự nhiên dài, có abstract dựng lại
  từ inverted index.
- HF Papers search: tìm theo từ khoá + upvote cộng đồng — bài đang được chú ý.
- Crossref: metadata học thuật rộng (DOI/venue/năm), phủ journal mà preprint thiếu.
- PubMed: y sinh (abstract đầy đủ qua efetch).
- Europe PMC: y sinh châu Âu, có abstract + số trích dẫn.
- DOAJ: journal open-access — mạnh ở sức khỏe/môi trường.
Khử trùng qua arXiv id (bỏ hậu tố version), DOI và tiêu đề chuẩn hoá, vì cùng
một paper xuất hiện ở cả 3-4 nguồn với id khác nhau.
"""
from __future__ import annotations

import html as _html
import re
import threading
import time

import requests

from . import services


def _norm_arxiv(aid: str) -> str:
    """'2607.11933v2' -> '2607.11933'. Cùng paper ở các nguồn khác nhau hay lệch
    version (v1/v2) — không chuẩn hoá thì khử trùng hỏng."""
    return re.sub(r"v\d+$", "", (aid or "").lower().strip())


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (title or "").lower())


def paper_keys(p: dict) -> list[str]:
    """Các khoá định danh của 1 paper. Hai bản ghi chung nhau ≥1 khoá là một."""
    keys: list[str] = []
    aid = _norm_arxiv(p.get("arxiv_id") or "")
    if aid:
        keys.append("arxiv:" + aid)
    doi = ""
    url = (p.get("url") or "").lower().strip()
    m = re.search(r"10\.\d{4,}/[^\s?#]+", url)
    if m:
        doi = m.group(0).rstrip(".,;)")
        keys.append("doi:" + doi)
    t = _norm_title(p.get("title") or "")
    if len(t) > 12:
        keys.append("title:" + t)
    return keys


def merge_papers(lists: list[list[dict]]) -> list[dict]:
    """Gộp nhiều danh sách paper, khử trùng. Bản ghi đầu tiên thắng (giữ nguyên
    nguồn gốc của nó); nhưng nếu bản sau có abstract mà bản trước không có thì
    lấy abstract bổ sung — vì digest/evidence sống bằng abstract."""
    pool: dict[str, dict] = {}
    order: list[str] = []

    def _put(p: dict) -> None:
        keys = paper_keys(p)
        hit = next((k for k in keys if k in pool), "")
        if not hit:
            anchor = keys[0] if keys else f"noid:{len(order)}"
            pool[anchor] = dict(p)
            order.append(anchor)
            for k in keys[1:]:
                pool[k] = pool[anchor]
            return
        cur = pool[hit]
        if not (cur.get("abstract") or "") and (p.get("abstract") or ""):
            cur["abstract"] = p["abstract"]
        if not (cur.get("pdf_url") or "") and (p.get("pdf_url") or ""):
            cur["pdf_url"] = p["pdf_url"]
        for k in keys:
            pool[k] = cur

    for lst in lists:
        for p in lst or []:
            if isinstance(p, dict) and (p.get("title") or "").strip():
                _put(p)
    seen: set[str] = set()
    out = []
    for a in order:
        pid = id(pool[a])
        if pid not in seen:
            seen.add(pid)
            out.append(pool[a])
    return out


def _ascii_keywords(keywords: str) -> str:
    """Biến thể truy vấn chỉ gồm từ thuần latin/số, cho nguồn kén tiếng Việt.

    Đo thật: Semantic Scholar trả về RỖNG (không báo lỗi) khi truy vấn có từ
    tiếng Việt có dấu ("...reranker cải RAG dense retrieval sao" → 0), trong khi
    bản rút gọn tiếng Anh ("cross-encoder reranker") → 6 kết quả.
    """
    words = [w for w in (keywords or "").split()
             if all((not c.isalpha()) or c.isascii() for c in w)]
    return " ".join(words)


def tool_search_papers(keywords: str, per_source: int = 6,
                       year_from: int = 2017) -> tuple[list[dict], list[str]]:
    """Tra cả 8 nguồn paper, khử trùng. Trả (papers, errors).

    `year_from` mặc định 2017 (kỷ nguyên deep learning) chứ không phải năm gần
    đây — vì lọc năm gắt sẽ loại hết paper gốc (RLHF 2017, DPO 2023...), mà survey
    thiếu paper gốc thì không gọi là survey được. Bước lọc (có điểm + trích dẫn)
    sẽ tự cân bằng giữa mới và kinh điển. `keywords` là chuỗi từ khoá đã rút gọn
    (crew.keyword_query) — OpenAlex và HF search đều xử lý tốt chuỗi từ khoá thuần.
    Semantic Scholar hay 429 nên bọc riêng từng nguồn: một nguồn lỗi không làm
    hỏng cả lượt. Nguồn kén tiếng Việt (S2, Crossref, PubMed, Europe PMC, DOAJ)
    dùng bản rút gọn latin (_ascii_keywords).
    """
    kw = (keywords or "").strip()
    if not kw:
        return [], ["truy vấn rỗng"]
    lat = _ascii_keywords(kw) or kw
    got: list[list[dict]] = []
    errors: list[str] = []
    try:
        got.append(services.fetch_arxiv(kw, max_results=per_source,
                                        sort_by="relevance"))
    except Exception as e:  # noqa: BLE001
        errors.append(f"arxiv: {e}")
    try:
        got.append(services.fetch_semantic_scholar_hot(lat, year_from, per_source))
    except Exception as e:  # noqa: BLE001
        errors.append(f"semantic: {e}")
    try:
        got.append(services.fetch_openalex_hot(kw, year_from, per_source))
    except Exception as e:  # noqa: BLE001
        errors.append(f"openalex: {e}")
    try:
        got.append(services.fetch_hf_search(kw, per_source))
    except Exception as e:  # noqa: BLE001
        errors.append(f"hf: {e}")
    try:
        got.append(services.fetch_crossref(lat, per_source))
    except Exception as e:  # noqa: BLE001
        errors.append(f"crossref: {e}")
    try:
        got.append(services.fetch_pubmed(lat, per_source))
    except Exception as e:  # noqa: BLE001
        errors.append(f"pubmed: {e}")
    try:
        got.append(services.fetch_europepmc(lat, per_source))
    except Exception as e:  # noqa: BLE001
        errors.append(f"europepmc: {e}")
    try:
        got.append(services.fetch_doaj(lat, per_source))
    except Exception as e:  # noqa: BLE001
        errors.append(f"doaj: {e}")
    return merge_papers(got), errors


def tool_news(query: str = "", limit: int = 10) -> list[dict]:
    """Tin HackerNews/Dev.to có sẵn trong app. Lọc thô theo từ khoá nếu có."""
    items: list[dict] = []
    try:
        items += services.fetch_hackernews("top", 25) or []
    except Exception:
        pass
    try:
        items += services.fetch_devto(20) or []
    except Exception:
        pass
    if query:
        words = [w.lower() for w in re.split(r"\s+", query.strip()) if len(w) > 2]
        items = [n for n in items
                 if any(w in (n.get("title", "") + " " + (n.get("desc") or "")).lower()
                        for w in words)]
    return items[: max(1, limit)]


def tool_trending(range_: str = "weekly", limit: int = 10) -> list[dict]:
    """Repo GitHub trending thật (scrape github.com/trending, có fallback API)."""
    try:
        return (services.fetch_trending(range_, "", limit) or [])[: max(1, limit)]
    except Exception:
        return []


def tool_abstract(arxiv_id: str) -> str:
    """Lấy abstract đầy đủ theo arXiv id, để Evidence kiểm chứng trích dẫn.
    arXiv API hỗ trợ tìm theo `id:` nên không cần thêm code mạng mới."""
    aid = (arxiv_id or "").strip()
    if not aid:
        return ""
    try:
        ps = services.fetch_arxiv(f"id:{aid}", max_results=1, sort_by="relevance") or []
    except Exception:
        return ""
    for p in ps:
        if (p.get("arxiv_id") or "").lower().startswith(aid.lower()):
            return p.get("abstract") or ""
    return (ps[0].get("abstract") or "") if ps else ""


_AR5IV_GAP = 1.0
_ar5iv_lock = threading.Lock()
_ar5iv_last = [0.0]


def _strip_html(html: str) -> str:
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", _html.unescape(html)).strip()


def tool_fulltext(arxiv_id: str, max_chars: int = 3000) -> str:
    """Đọc full-text paper qua ar5iv (HTML), trả excerpt Introduction + Conclusion.

    Vì sao chỉ lấy 2 phần này: survey cần nhất là "hỏi gì" (Introduction) và
    "tìm ra gì" (Conclusion) — full paper 30-60k ký tự không nhét vừa context khi
    làm cho 5 paper cùng lúc. arXiv id không có bản HTML (404) thì trả "" chứ
    không lỗi — không phải paper nào cũng convert được.
    """
    aid = re.sub(r"v\d+$", "", (arxiv_id or "").strip())
    if not aid:
        return ""
    with _ar5iv_lock:
        wait = _AR5IV_GAP - (time.monotonic() - _ar5iv_last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        r = requests.get(f"https://ar5iv.org/html/{aid}", timeout=25,
                         headers={"User-Agent": "NewsReports/1.0"})
        r.raise_for_status()
        html = r.text
    except Exception:
        return ""
    finally:
        with _ar5iv_lock:
            _ar5iv_last[0] = time.monotonic()
    sections: list[tuple[str, str]] = []
    for part in re.split(r"<section[^>]*>", html)[1:]:
        m = re.search(r"<h2[^>]*>(.*?)</h2>", part, re.S)
        title = _strip_html(m.group(1)) if m else ""
        txt = _strip_html(part)
        if len(txt) > 200:
            sections.append((title, txt))
    if not sections:
        return ""
    intro = next((t for h, t in sections if "intro" in h.lower()),
                 sections[0][1])
    concl = next((t for h, t in reversed(sections)
                  if any(k in h.lower() for k in ("conclu", "discuss", "limitation",
                                                  "future work", "closing"))),
                 sections[-1][1] if len(sections) > 1 else "")
    out = f"[Introduction]\n{intro[:1800]}"
    if concl and concl[:500] not in intro:
        out += f"\n\n[Conclusion]\n{concl[:1200]}"
    return out[:max_chars].strip()


def brief_papers(papers: list[dict], abstract_chars: int = 500,
                 max_items: int = 16, extended_chars: int = 1200) -> list[dict]:
    """Rút gọn danh sách paper thành digest cho model đọc (giới hạn ký tự để
    vừa context của cả model 32k). Paper nào có `extended` (full-text excerpt)
    thì kèm theo — đó là nguồn trích dẫn chính cho Evidence, vì abstract quá
    ngắn để kiểm chứng chi tiết."""
    out = []
    for i, p in enumerate((papers or [])[: max_items], 1):
        out.append({
            "idx": i,
            "id": p.get("id"),
            "title": (p.get("title") or "")[: 180],
            "authors": (p.get("authors") or [])[: 4],
            "year": (p.get("published") or "")[: 4],
            "citations": p.get("citations", 0),
            "venue": p.get("venue", ""),
            "url": p.get("url", ""),
            "abstract": (p.get("abstract") or "")[: abstract_chars],
            "extended": (p.get("extended") or "")[: extended_chars],
        })
    return out
