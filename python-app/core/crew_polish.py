"""QC & polish post-processing for `08_report.md`.

Chain (runs OUTSIDE the crew DAG, on an existing run folder):
    scan (0 requests) -> reference verify (Crossref, only for cited papers)
    -> controlled polish loop (LLM proposes, CODE decides clean)
    -> BibTeX / RIS / LaTeX export.

Rules kept from the design spec (docs/superpowers/plans/2026-10-15-qc-polish-report.md):
- A report with 0 findings costs 0 requests and stops immediately.
- `polish` never rewrites the whole report: only blocks around findings, with
  `@@@BLOCK n` markers. A malformed reply means "keep the previous version".
- `08_report.md` is NEVER overwritten — the original must stay for comparison.
- Crossref failure (429/timeout) means "unverified", never "match".
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# reference verification
# ---------------------------------------------------------------------------


def _first_author(p: dict) -> str:
    a = (p.get("authors") or [])
    if isinstance(a, str):
        return a.strip().split(",")[0].strip()
    if a and isinstance(a[0], str):
        return a[0].strip()
    return ""


def ref_verify(papers: list[dict], cited: list[int], stop=None) -> tuple[list[dict], str]:
    """Check cited references against Crossref metadata.

    Returns (findings, markdown table). Only CONFIRMED mismatches become
    findings; anything unverifiable is recorded in the table as "unverified".
    Papers without a `doi` key (OpenAlex shape) are skipped, not crashed on.
    """
    from . import services as SV

    findings: list[dict] = []
    rows = ["| # | Title | Year | Status |", "|---|---|---|---|"]
    papers = papers or []
    for i in cited:
        if stop is not None and stop():
            break
        if not (1 <= int(i) <= len(papers)):
            continue
        p = papers[int(i) - 1] or {}
        title = (p.get("title") or "").strip()
        doi = (p.get("doi") or "").strip()
        year = str(p.get("published") or "")[:4]
        short = title[:70].replace("|", "/")
        if not doi:
            rows.append(f"| {i} | {short} | {year} | no DOI |")
            continue
        try:
            meta = SV.crossref_lookup(doi)
        except Exception:
            rows.append(f"| {i} | {short} | {year} | unverified (Crossref error) |")
            time.sleep(0.2)
            continue
        if not meta:
            rows.append(f"| {i} | {short} | {year} | unverified (not found) |")
            time.sleep(0.2)
            continue
        problems = []
        ct = (meta.get("title") or "").strip().lower()
        if ct and title and ct[:60] not in title.lower() and title.lower()[:60] not in ct:
            problems.append("title")
        my = str(meta.get("year") or "")
        if my and year and my != year:
            problems.append("year")
        ma = (meta.get("authors") or [])
        fa = _first_author(p)
        if ma and fa and fa.split()[-1].lower() not in " ".join(ma).lower():
            problems.append("author")
        if problems:
            rows.append(f"| {i} | {short} | {year} | mismatch ({', '.join(problems)}) |")
            findings.append({
                "line": 1, "col": 1, "kind": "ref_mismatch",
                "excerpt": f"[{i}] {title[:60]}",
                "message": f"Reference [{i}] does not match Crossref metadata ({', '.join(problems)})",
                "severity": "medium",
                "fix_hint": "fix the citation from the DOI record or remove it",
            })
        else:
            rows.append(f"| {i} | {short} | {year} | match |")
        time.sleep(1.0)  # Crossref polite pool
    return findings, "\n".join(rows)


# ---------------------------------------------------------------------------
# library exports
# ---------------------------------------------------------------------------

_BIB_ESC = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "&": r"\&",
            "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "~": r"\textasciitilde{}",
            "^": r"\textasciicircum{}"}


def _bib_escape(s: str) -> str:
    return "".join(_BIB_ESC.get(ch, ch) for ch in str(s or ""))


def _publication_year(p):
    year = str(p.get("published") or p.get("year") or "")[:4]
    return year if re.fullmatch(r"[12][0-9]{3}", year) else ""


def _bibliographic_fields(paper):
    """Only one physical line per field, including untrusted imported metadata."""
    def line(value):
        return " ".join(str(value or "").split())

    fields = {key: line(paper.get(key)) for key in ("title", "venue", "url", "doi")}
    authors = paper.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    fields["authors"] = [line(author) for author in authors]
    fields["published"] = _publication_year(paper)
    return fields


def _bib_key(p: dict, idx: int) -> str:
    fa = _first_author(p).split()[-1] if _first_author(p) else "anon"
    yr = _publication_year(p) or "n.d."
    key = f"{fa}-{yr}-{idx}".lower()
    return re.sub(r"[^a-z0-9\-]+", "-", key).strip("-")


def to_bibtex(papers: list[dict], cited: list[int]) -> str:
    """BibTeX for CITED papers only (1-based indices)."""
    out = []
    papers = papers or []
    for i in cited:
        if not (1 <= int(i) <= len(papers)):
            continue
        paper = papers[int(i) - 1] or {}
        p = _bibliographic_fields(paper)
        title = _bib_escape(p.get("title") or "Untitled")
        au = " and ".join(_bib_escape(a) for a in p["authors"]) or "Unknown"
        venue, doi, url = (_bib_escape(p[key]) for key in ("venue", "doi", "url"))
        out.append("@article{%s,\n  title = {%s},\n  author = {%s},\n  year = {%s},\n"
                   "  journal = {%s},\n  doi = {%s},\n  url = {%s}\n}"
                   % (_bib_key(paper, i), title, au, p["published"], venue, doi, url))
    return "\n\n".join(out) + ("\n" if out else "")


def to_ris(papers: list[dict], cited: list[int]) -> str:
    """RIS for CITED papers only (1-based indices)."""
    out = []
    papers = papers or []
    for i in cited:
        if not (1 <= int(i) <= len(papers)):
            continue
        p = _bibliographic_fields(papers[int(i) - 1] or {})
        lines = ["TY  - JOUR"]
        lines += [f"AU  - {a}" for a in p["authors"]]
        lines.append(f"TI  - {p.get('title') or 'Untitled'}")
        yr = p["published"]
        if yr:
            lines.append(f"PY  - {yr}")
        if p.get("venue"):
            lines.append(f"JO  - {p.get('venue')}")
        if p.get("doi"):
            lines.append(f"DO  - {p.get('doi')}")
        if p.get("url"):
            lines.append(f"UR  - {p.get('url')}")
        lines += ["ER  - ", ""]
        out.append("\n".join(lines))
    return "\n".join(out)


LATEX_TEMPLATES = {
    "plain": "Plain article (arXiv-style)",
    "neurips": "NeurIPS 2025 — add the official neurips_2025.sty for exact styling",
    "iclr": "ICLR 2026 — bundled official conference template",
    "cvpr": "CVPR 2027 — bundled official author kit",
    "icml": "ICML 2026 — add the official icml2026.sty for exact styling",
}


def to_latex(report_md: str, papers: list[dict], cited: list[int],
             template: str = "plain") -> str:
    """Markdown report -> a compilable LaTeX article (arXiv-style).

    Sections from `## N. Title` headings; `[n]` citations become \\cite{key}
    entries pointing at the generated .bib; figures referenced as
    `![alt](figure.png)` become figure environments.
    """
    if template in {"cvpr", "iclr"}:
        from . import crew_latex as LATEX
        return "% " + LATEX_TEMPLATES[template] + "\n" + LATEX.document(report_md, papers or [], template)
    papers = papers or []
    keys = {}
    for i in cited:
        if 1 <= int(i) <= len(papers):
            keys[i] = _bib_key(papers[int(i) - 1] or {}, i)

    def cite_sub(m):
        nums = [int(x) for x in re.findall(r"\d+", m.group(0))]
        ks = [keys[n] for n in nums if n in keys]
        return r"\cite{%s}" % ",".join(ks) if ks else ""

    lines = report_md.split("\n")
    body: list[str] = []
    title = "Research Report"
    in_code = False
    code_buf: list[str] = []
    for ln in lines:
        if ln.strip().startswith("```"):
            if in_code:
                body.append("\\begin{verbatim}\n" + "\n".join(code_buf) + "\n\\end{verbatim}")
                code_buf, in_code = [], False
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(ln)
            continue
        if ln.startswith(">"):
            continue  # blockquote banners (quality gate) do not belong in the paper body
        if ln.startswith("# ") and title == "Research Report":
            title = ln[2:].strip()
            continue
        m = re.match(r"^(#{2,4})\s+(.*)$", ln)
        if m:
            lvl = len(m.group(1))
            txt = m.group(2).strip()
            cmd = {2: "section", 3: "subsection", 4: "subsubsection"}[lvl]
            body.append(f"\\{cmd}{{{_tex_escape(txt)}}}")
            continue
        im = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$", ln.strip())
        if im:
            body.append("\\begin{figure}[h]\n\\centering\n"
                        f"\\includegraphics[width=0.8\\linewidth]{{{im.group(2)}}}\n"
                        f"\\caption{{{_tex_escape(im.group(1) or 'Figure')}}}\n\\end{{figure}}")
            continue
        if ln.strip().startswith("|"):
            body.append("\\begin{verbatim}\n" + ln + "\n\\end{verbatim}")
            continue
        t = re.sub(r"\[(\d+(?:\s*,\s*\d+)*)\]", cite_sub, ln)
        body.append(_tex_escape_preserve(t))

    tpl = (template or "plain").lower()
    if tpl not in LATEX_TEMPLATES:
        tpl = "plain"
    head = ("% " + LATEX_TEMPLATES[tpl] + "\n"
            "\\documentclass[11pt]{article}\n"
            "\\usepackage[utf8]{inputenc}\n\\usepackage[T1]{fontenc}\n"
            "\\usepackage[margin=1in]{geometry}\n"
            "\\usepackage{graphicx}\n\\usepackage{hyperref}\n\\usepackage{amsmath}\n"
            "\\usepackage{booktabs}\n"
            "\\title{%s}\n\\author{Anonymous authors}\n\\date{\\today}\n"
            "\\begin{document}\n\\maketitle\n" % _tex_escape(title))
    tail = ("\n\\bibliographystyle{plain}\n\\bibliography{references}\n\\end{document}\n")
    return head + "\n".join(body) + tail


def word_count(md: str) -> int:
    """Words in the prose (code fences and markdown markers stripped)."""
    text = re.sub(r"```.*?```", " ", md or "", flags=re.S)
    text = re.sub(r"[#*_`>|\-]+", " ", text)
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", text))


_SLOP_PHRASES = (
    "it is important to note", "it is worth noting", "in this paper, we",
    "in conclusion", "delve into", "rich landscape", "rapidly evolving landscape",
    "plays a crucial role", "paves the way", "sheds light on", "game changer",
    "paradigm shift", "cutting-edge", "state-of-the-art solution",
)


def anti_slop(md: str) -> list[str]:
    """Conservative AI-slop scan: repeated sentences + boilerplate phrases."""
    import difflib
    text = re.sub(r"```.*?```", " ", md or "", flags=re.S)
    warnings: list[str] = []
    low = text.lower()
    for phrase in _SLOP_PHRASES:
        n = low.count(phrase)
        if n >= 2:
            warnings.append(f"boilerplate phrase repeated {n}x: '{phrase}'")
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", text)
                 if len(x.split()) >= 6]
    seen: list[str] = []
    for snt in sentences:
        for prev in seen[-40:]:
            if difflib.SequenceMatcher(None, snt.lower(), prev.lower()).ratio() > 0.92:
                warnings.append(f"near-duplicate sentence: '{snt[:80]}...'")
                break
        seen.append(snt)
        if len(warnings) >= 8:
            break
    return warnings[:8]


_TEX_MAP = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$",
            "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}",
            "^": r"\textasciicircum{}"}


def _tex_escape(s: str) -> str:
    return "".join(_TEX_MAP.get(ch, ch) for ch in str(s or ""))


def _tex_escape_preserve(s: str) -> str:
    """Escape text but keep LaTeX commands already inserted by cite_sub."""
    parts = re.split(r"(\\cite\{[^}]*\})", s)
    return "".join(p if p.startswith("\\cite{") else _tex_escape(p) for p in parts)


# ---------------------------------------------------------------------------
# controlled polish
# ---------------------------------------------------------------------------


def build_blocks(text: str, findings: list[dict]) -> list[tuple[int, int, str]]:
    """Merge finding neighbourhoods into (start, end, content) blocks (1-based).

    Only ``scope == "text"`` findings are considered. A ``scope == "corpus"``
    finding (a kept paper with a missing or mismatched abstract) points at the
    bibliography, not at prose — rewriting the paragraph next to it cannot repair
    a paper record, it only burns requests and risks damaging good text.
    """
    lines = (text or "").split("\n")
    n = len(lines)
    spans: list[tuple[int, int]] = []
    for f in findings or []:
        if (f.get("scope") or "text") != "text":
            continue
        try:
            ln = int(f.get("line") or 1)
        except Exception:
            ln = 1
        spans.append((max(1, ln - 3), min(n, ln + 3)))
    spans.sort()
    merged: list[list[int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b, "\n".join(lines[a - 1:b])) for a, b in merged]


_POLISH_SYS = (
    "You fix specific issues in a scientific report WITHOUT rewriting it. "
    "You receive numbered blocks and a list of issues per block. For each block, "
    "return the FULL corrected block between markers:\n"
    "@@@BLOCK <n>\n<corrected text>\n@@@END <n>\n"
    "Rules: change only what the listed issues require; keep every other sentence "
    "verbatim; keep markdown structure; never add new numbers, citations or claims; "
    "never drop citations. If a block needs no change, return it unchanged."
)


def polish(crew, text: str, findings: list[dict], lang: str = "keep") -> str | None:
    """Ask the model to fix only the flagged blocks. Returns None on malformed reply."""
    blocks = build_blocks(text, findings)
    if not blocks:
        return None
    lines = text.split("\n")
    parts = []
    for bi, (a, b, content) in enumerate(blocks, 1):
        issues = [f for f in findings or [] if a <= int(f.get("line") or 1) <= b]
        issue_txt = "\n".join(f"- [{f.get('kind')}] {f.get('message')} "
                              f"(fix: {f.get('fix_hint') or '-'})" for f in issues)
        parts.append(f"@@@BLOCK {bi}\n{content}\n@@@END {bi}\nISSUES for block {bi}:\n{issue_txt}")
    lang_rule = "\nRewrite generated prose in academic English only; never insert Vietnamese or bilingual prose."
    msgs = [
        {"role": "system", "content": _POLISH_SYS + lang_rule},
        {"role": "user", "content": "\n\n".join(parts)[:20000]},
    ]
    out = crew.ask("polish", "cham-sua", msgs, want_tokens=4000)
    found = re.findall(r"@@@BLOCK (\d+)\n(.*?)\n@@@END \1", out or "", re.S)
    if not found or len(found) != len(blocks):
        return None
    new_lines = list(lines)
    for (num, new_text), (a, b, _old) in sorted(zip(found, blocks),
                                                key=lambda x: -int(x[0][0])):
        new_lines[a - 1:b] = new_text.split("\n")
    return "\n".join(new_lines)


_REVIEW_SYS = (
    "You are a quality reviewer for a scientific report. Return JSON only:\n"
    '{"score": 0-20, "criteria": {"spelling": 0-5, "content": 0-5, '
    '"formatting": 0-5, "consistency": 0-5}, "verdict": "Clean|Revise", '
    '"remaining": [], "must_fix": ["..."]}\n'
    "Clean is only allowed when remaining is empty. Score strictly."
)


def review(crew, text: str, prev: list[dict]) -> dict:
    """Score the polished report. Broken JSON -> Revise + keep previous findings."""
    prev_txt = "\n".join(f"- [{f.get('kind')}] {f.get('message')}" for f in prev or [])
    out = crew.ask("polish_reviewer", "cham-sua", [
        {"role": "system", "content": _REVIEW_SYS},
        {"role": "user", "content": f"Report:\n{(text or '')[:12000]}\n\n"
                                    f"Issues from the previous round:\n{prev_txt or '(none)'}"},
    ], want_tokens=1500)
    try:
        data = json.loads((out or "").strip().strip("`"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        crit = data.get("criteria") or {}
        data["criteria"] = {k: int(crit.get(k) or 0)
                            for k in ("spelling", "content", "formatting", "consistency")}
        data["score"] = int(data.get("score") or sum(data["criteria"].values()))
        data["verdict"] = "Clean" if str(data.get("verdict", "")).lower() == "clean" else "Revise"
        data["remaining"] = data.get("remaining") or []
        data["must_fix"] = data.get("must_fix") or []
        if data["verdict"] == "Clean" and data["remaining"]:
            data["verdict"] = "Revise"
        return data
    except Exception:
        return {"score": 0, "criteria": {"spelling": 0, "content": 0,
                                         "formatting": 0, "consistency": 0},
                "verdict": "Revise", "remaining": list(prev or []),
                "must_fix": ["reviewer returned invalid JSON"]}


# ---------------------------------------------------------------------------
# orchestrator
# ---------------------------------------------------------------------------


def _english_findings(text: str) -> list[dict]:
    from . import crew_article as ARTICLE
    findings, in_refs = [], False
    for i, line in enumerate(text.splitlines(), 1):
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            in_refs = heading[1].casefold() in {"references", "sources"}
        if not in_refs and ARTICLE.language_issues(line):
            findings.append({"line": i, "col": 1, "kind": "formatting", "scope": "text",
                             "severity": "high", "excerpt": line[:200],
                             "message": "Labs article prose must be English, not Vietnamese/CJK.",
                             "fix_hint": "Translate this generated prose into academic English; preserve citations."})
    return findings


def check_local_report(text: str, run_dir: Path) -> list[dict]:
    """Read-only lint of the selected text. No HTTP, model, or artifact writes."""
    from . import crew_qc as QC, workspace as WS
    path = WS._jail("01_papers.json", base=Path(run_dir))
    papers = []
    if path.is_file():
        with path.open("rb") as stream:
            data = stream.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError("Saved references exceed the local check limit")
        papers = json.loads(data)
        if not isinstance(papers, list) or any(not isinstance(p, dict) for p in papers):
            raise ValueError("Saved references are not a valid list")
    return QC.scan(text, papers) + _english_findings(text)


def check_saved_draft(run_dir: Path, recipient: str, expected_report_sha256: str) -> None:
    """Recheck the saved version, workspace and live project grants before dispatch."""
    from . import crew_protocol, providers, research_project as P, research_sharing as S
    from . import sharing_store, workspace_branch

    record = workspace_branch.writable_checkpoint(run_dir)
    if not recipient or providers.current_config().recipient != recipient:
        raise PermissionError("The provider changed. Confirm AI polish again.")
    report = P.unlinked(run_dir, "08_report.md").read_text(encoding="utf-8")
    if not report.strip() or crew_protocol.digest(report) != expected_report_sha256:
        raise ValueError("Original draft changed. Reopen the run before polishing.")
    typed = P.validate_project_resume(run_dir, record)
    if typed is None:
        return
    if (record.get("provider") or {}).get("recipient", "openrouter") != recipient:
        raise PermissionError("Select the original project recipient before polishing.")
    if record["state"].get("report") != report:
        raise PermissionError("The draft does not match the saved project checkpoint.")
    live, _ = sharing_store.read_store(Path(record["workspace_root"]))
    S.require_derivation_grant(live, recipient)
    # Optional raw materials can disappear from the current projection on revocation.
    # A draft written from those materials still depends on their original grants.
    for material in typed["inventory"]["materials"]:
        try:
            S.require_grant(typed["sharing"], material["sha256"], "provider", recipient)
        except PermissionError:
            continue
        S.require_grant(live, material["sha256"], "provider", recipient)


FORMAT_FILES = {"bib_path": "09_bibliography.bib", "ris_path": "09_bibliography.ris",
                "tex_path": "09_paper.tex"}
FORMAT_RECEIPT = "09_polish_formats.json"


def saved_formats(run_dir, versions):
    """Recover only fixed output names bound to an available draft and their saved bytes."""
    from .research_project import unlinked, read_bytes, sha
    from .crew_protocol import digest
    run = Path(run_dir).absolute()
    try:
        receipt = json.loads(read_bytes(unlinked(run, FORMAT_RECEIPT)))
        if (not isinstance(receipt, dict) or receipt.get("schema") != 1
                or not isinstance(receipt.get("files"), dict)):
            return {}
        report = next((v for v in versions.values() if v and digest(v) == receipt.get("report_sha256")), None)
        if not report:
            return {}
        result = {"report": report, "receipt": receipt}
        for key, name in FORMAT_FILES.items():
            if key not in receipt["files"]:
                continue
            try:
                path = unlinked(run, name)
                if sha(read_bytes(path)) == receipt["files"][key]:
                    result[key] = str(path)
            except (OSError, ValueError):
                continue
        if "tex_path" in result and receipt.get("template") in ("cvpr", "iclr"):
            template = receipt.get("template")
            project = receipt.get("project")
            try:
                if not isinstance(project, str) or not re.fullmatch("[0-9a-f]{12}", project):
                    raise ValueError("Missing project identity")
                folder = unlinked(run, f"latex/{template}/{project}")
                manifest = read_bytes(unlinked(folder, "manifest.json"))
                if sha(manifest) != receipt.get("manifest_sha256"):
                    raise ValueError("Project manifest changed")
                result["latex_project"] = str(folder)
            except (OSError, ValueError):
                result.pop("tex_path")
        return result
    except (OSError, ValueError, RecursionError):
        return {}


def verified_format(run_dir, version, report, result, key):
    """Recheck after the file dialog and return the bytes or validated project to export."""
    from .research_project import unlinked, read_bytes, sha
    run = Path(run_dir).absolute()
    name = {"original": "08_report.md", "revised": "08_report_polished.md"}[version]
    current = read_bytes(unlinked(run, name)).decode("utf8").replace("\r\n", "\n").replace("\r", "\n")
    fresh = saved_formats(run, {version: current})
    if (current != report or not fresh.get(key) or fresh.get("receipt") != result.get("receipt")):
        raise ValueError("Draft or export changed. Reopen the saved run.")
    if key == "tex_path" and fresh.get("latex_project"):
        from .research_export import _sources
        from .venue_profiles import resolve_profile
        folder = Path(fresh["latex_project"])
        manifest, fingerprint, _ = _sources(folder, resolve_profile("generic"))
        if (fingerprint != fresh["receipt"]["manifest_sha256"]
                or manifest.get("source_report_sha256") != fresh["receipt"]["report_sha256"]):
            raise ValueError("LaTeX project changed. Recreate the export.")
        return folder
    data = read_bytes(unlinked(run, FORMAT_FILES[key]))
    if sha(data) != fresh["receipt"]["files"][key]:
        raise ValueError("Export changed. Reopen the saved run.")
    return data


def run_polish(question: str, api_key: str, run_dir: Path, task_kind: str = "research",
               lang: str = "keep", max_rounds: int = 5, stop=None, log=None,
               crew=None, template: str = "plain", expected_report_sha256: str | None = None) -> dict:
    """Run the whole QC -> polish -> export chain on an existing run folder."""
    from . import crew_qc as QC
    lang = "en"  # Labs polishing cannot switch the paper to Vietnamese/bilingual.

    run_dir = Path(run_dir)
    report_path = run_dir / "08_report.md"
    report = report_path.read_text(encoding="utf-8", errors="replace") if report_path.is_file() else ""
    if not report.strip():
        return {"status": "error", "stop_reason": "missing_08_report",
                "clean": False, "rounds": 0, "findings_left": 0,
                "report": "", "warnings": []}
    if expected_report_sha256 is not None:
        from .crew_protocol import digest
        if digest(report) != expected_report_sha256:
            return {"status": "error", "error": "Original draft changed. Reopen the run and review it before polishing."}

    if crew is None:
        from .crew import Crew
        crew = Crew(question, api_key, out_dir=run_dir, log=log)

    papers_path = run_dir / "01_papers.json"
    papers: list[dict] = []
    if papers_path.exists():
        try:
            papers = json.loads(papers_path.read_text(encoding="utf-8"))
            if not isinstance(papers, list):
                papers = []
        except Exception:
            papers = []
    crew.papers = papers
    crew.report = report

    findings = QC.scan(report, papers) + _english_findings(report)
    crew._write("08_qc.json", json.dumps(findings, ensure_ascii=False, indent=2))

    # cited indices (for reference verification + exports)
    try:
        from .crew import coverage_gaps
        cited = sorted({int(x) for x in (coverage_gaps(report, papers).get("cited") or [])})
    except Exception:
        cited = []

    warnings: list[str] = []
    latex_project = None
    if cited:
        ref_f, ref_md = ref_verify(papers, cited, stop=stop)
        crew._write("08_refcheck.md", ref_md)
        findings = findings + ref_f
        if ref_f:
            crew._write("08_qc.json", json.dumps(findings, ensure_ascii=False, indent=2))

    if stop is not None and stop():
        return {"status": "cancelled", "report": "", "rounds": 0, "findings_left": len(findings)}

    # ---- 4-layer citation audit (arXiv -> DOI -> title -> source) ----
    audit_res: dict = {}
    try:
        from . import crew_citations as CIT
        audit_res = CIT.audit(papers, cited, stop=stop)
        crew._write("08_citation_audit.json",
                    json.dumps(audit_res, ensure_ascii=False, indent=2))
        crew._write("08_citation_audit.md", CIT.to_markdown(audit_res))
        for r in audit_res.get("unverified") or []:
            findings.append({
                "line": 1, "col": 1, "kind": "ref_mismatch",
                "excerpt": f"[{r['index']}] {r['title'][:60]}",
                "message": f"Reference [{r['index']}] could not be verified by any layer "
                           f"(arXiv/DOI/title/source)",
                "severity": "medium",
                "fix_hint": "remove it or replace it with a verified source",
            })
        report, removed = CIT.strip_unverified(report, audit_res)
        if removed:
            crew._log("cham-sua", f"Removed {len(removed)} unverifiable references", ok=True,
                      note=f"refs {removed}")
            crew._write("08_report_polished.md", report)
        if audit_res.get("cited_unverified"):
            warnings.append("Cited but unverified references kept: "
                            + ", ".join(f"[{i}]" for i in audit_res["cited_unverified"]))
    except Exception as e:  # noqa: BLE001
        warnings.append(f"Citation audit skipped: {e}")

    # 0 findings -> no LLM call at all. Corpus-scope findings (broken paper
    # records) are reported but never trigger a rewrite: no amount of editing
    # prose repairs a paper whose abstract belongs to a different work.
    text_findings = [f for f in findings if (f.get("scope") or "text") == "text"]
    rounds = 0
    if text_findings:
        prev_sig, prev_weight = None, QC.severity_weight(text_findings)
        while rounds < max_rounds:
            if stop is not None and stop():
                break
            rounds += 1
            prev_report = report
            new_text = polish(crew, report, text_findings, lang=lang)
            if stop is not None and stop():
                break
            if new_text is None:
                crew._log("cham-sua", "Polish reply malformed — keeping previous version", ok=False)
                break
            report = new_text
            # re-run the hard gates after every polish round
            try:
                report, hw = crew.harden_report(report, crew.results or {}, papers,
                                                question, task_kind)
                warnings.extend(hw)
            except Exception:
                pass
            if (coverage_gaps(report, papers).get("bad") or []):
                report = prev_report
                findings.append({"line": 1, "col": 1, "kind": "citation",
                                 "excerpt": "[n]", "severity": "high",
                                 "message": "Polish introduced an out-of-range citation — reverted",
                                 "fix_hint": "keep only existing [n]"})
                crew._log("cham-sua", "Out-of-range citation — reverted this round", ok=False)
                break
            if stop is not None and stop():
                report = prev_report
                break
            rv = review(crew, report, findings)
            if stop is not None and stop():
                report = prev_report
                break
            crew._write("08_review_polish.json", json.dumps(rv, ensure_ascii=False, indent=2))
            findings = QC.scan(report, papers) + _english_findings(report)
            weight = QC.severity_weight(findings)
            sig = QC.signature(findings)
            if not findings or (rv.get("verdict") == "Clean" and not _english_findings(report)):
                break
            if prev_sig is not None and sig == prev_sig:
                crew._log("cham-sua", "Stop: findings unchanged after a round", ok=True)
                break
            if prev_weight and weight > prev_weight * 0.7:
                crew._log("cham-sua", "Stop: issues not decreasing", ok=True)
                break
            prev_sig, prev_weight = sig, weight
        if rounds > 0:
            crew._write("08_report_polished.md", report)

    clean = len(findings) == 0
    from .crew_protocol import digest
    from .research_project import read_bytes, sha, unlinked
    from .crew import coverage_gaps
    cited = sorted({int(x) for x in (coverage_gaps(report, papers).get("cited") or [])})
    receipt = {"schema": 1, "report_sha256": digest(report), "files": {}, "template": template}
    for key, render in (("bib_path", to_bibtex), ("ris_path", to_ris)):
        content = render(papers, cited)
        crew._write(FORMAT_FILES[key], content)
        if content.strip():
            receipt["files"][key] = digest(content)
    words = word_count(report)
    slop = anti_slop(report)
    if task_kind == "paper" and (words < 2500 or words > 9000):
        warnings.append(f"Paper length {words} words is outside the 2,500-9,000 target")
    if slop:
        warnings.append("Anti-slop: " + "; ".join(slop[:4]))
        crew._write("09_slop.txt", "\n".join(slop) + "\n")
    if cited or template in {"cvpr", "iclr"}:
        try:
            tex = to_latex(report, papers, cited, template=template)
            crew._write("09_paper.tex", tex)
            if template in {"cvpr", "iclr"}:
                from . import crew_latex as LATEX, crew_protocol as P
                folder = unlinked(run_dir.absolute(), f"latex/{template}/" + P.digest({"report": report, "papers": papers})[:12])
                if not (folder / "manifest.json").exists():
                    LATEX.export_project(report, papers, folder, template, figure_base=run_dir)
                receipt["project"] = folder.name
                receipt["manifest_sha256"] = sha(read_bytes(unlinked(folder, "manifest.json")))
                latex_project = str(folder)
            receipt["files"]["tex_path"] = digest(tex)
        except Exception as exc:
            warnings.append("LaTeX export failed: " + str(exc))
    crew._write(FORMAT_RECEIPT, json.dumps(receipt, sort_keys=True))
    return {"status": "cancelled" if stop is not None and stop() else "ok", "clean": clean, "rounds": rounds,
            "stop_reason": "clean" if clean else "max_rounds",
            "findings_left": len(findings), "report": report,
            "qc_path": str(run_dir / "08_qc.json"),
            "refs_path": str(run_dir / "08_refcheck.md"),
            "audit_path": str(run_dir / "08_citation_audit.md"),
            "audit": audit_res,
            "bib_path": str(run_dir / "09_bibliography.bib"),
            "ris_path": str(run_dir / "09_bibliography.ris"),
            "tex_path": str(run_dir / "09_paper.tex") if "tex_path" in receipt["files"] else None,
            "latex_project": latex_project,
            "words": words, "template": template,
            "warnings": warnings}
