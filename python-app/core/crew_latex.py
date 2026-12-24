"""Conference LaTeX projects with bundled, pinned author styles and strict compilation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

TEMPLATES = {"cvpr": ("cvpr2027", "cvpr", "ieeenat_fullname"),
             "iclr": ("iclr2026", "iclr2026_conference", "iclr2026_conference")}
ESCAPE = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
          "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
          "–": "--", "—": "---", "−": "-", "’": "'", "“": "``", "”": "''",
          "±": r"\ensuremath{\pm}", "≤": r"\ensuremath{\leq}", "≥": r"\ensuremath{\geq}",
          "≈": r"\ensuremath{\approx}", "×": r"\ensuremath{\times}"}


def escape(text):
    return "".join(ESCAPE.get(c, c) for c in str(text))


def _citation_text(text, keys):
    from .crew_claims import citation_records

    def prose(s):
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
        return escape(re.sub(r"\*\*(.*?)\*\*", r"\1", s))

    parts, end = [], 0
    for record in citation_records(text):
        ids, locators = record["indices"], record["locators"]
        if record["invalid"] or any(n not in keys for n in ids):
            raise ValueError("Citation absent from exported bibliography or invalid locator")
        parts.append(prose(text[end:record["start"]]))
        if locators:
            for n in ids:
                note = ", ".join(locators.get(n, []))
                option = "[" + escape(note) + "]" if note else ""
                parts.append(r"\cite" + option + "{" + keys[n] + "}")
        else:
            parts.append(r"\cite{" + ",".join(keys[n] for n in ids) + "}")
        end = record["end"]
    return "".join(parts) + prose(text[end:])


_MATH = re.compile(r"\$\$.*?\$\$|(?<!\\)\$[^$\n]+\$")


def inline(text, keys):
    tokens = re.split("(" + _MATH.pattern + r"|`[^`]+`)", text)
    out = []
    for token in tokens:
        if _MATH.fullmatch(token):
            if re.search(r"\\(?:input|include|write|openin|openout|read|catcode|csname|usepackage|documentclass)\b", token):
                raise ValueError("Unsafe TeX command in supplied math")
            out.append(token)
        elif token.startswith("`") and token.endswith("`"):
            out.append(r"\texttt{" + escape(token[1:-1]) + "}")
        else:
            out.append(_citation_text(token, keys))
    return "".join(out)


def indices(report):
    """Use the claim audit grammar, excluding bibliography entries and code."""
    from .crew_claims import citation_records
    from .crew_revision import split_sections
    prefix, sections = split_sections(report)
    text = prefix + "".join(section["text"] for section in sections
                            if not re.fullmatch(r"(?:\d+(?:\.\d+)*\.?\s+)?(?:references|sources|bibliography)",
                                                section["title"], re.I))
    text = re.sub(r"(?ms)^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[ \t]*$", "", text)
    cited = set()
    for record in citation_records(_MATH.sub("", text)):
        if record["invalid"]:
            raise ValueError("Invalid numbered citation or locator in the selected draft")
        cited.update(record["indices"])
    return sorted(cited)


def document(report, papers, template="cvpr", authors=None):
    report=re.sub(r'(?m)^<!-- labs-table:[^\n]* -->\s*\n?', '', report)
    from .crew_polish import _bib_key
    cited = indices(report)
    if any(not 1 <= i <= len(papers) for i in cited):
        raise ValueError("Report has out-of-range citations")
    keys = {i: _bib_key(papers[i-1], i) for i in cited}
    if template == "plain":
        bst = "plain"
        head = r"\documentclass[11pt]{article}" + "\n" + r"\usepackage[margin=1in]{geometry}"
    elif template == "cvpr":
        bst = TEMPLATES[template][2]
        head = (r"\documentclass[10pt,twocolumn,letterpaper]{article}" + "\n" +
                r"\usepackage[review]{cvpr}" + "\n" + r"\def\confName{CVPR}\def\confYear{2027}\def\cvprPaperID{0000}")
    elif template == "iclr":
        bst = TEMPLATES[template][2]
        head = r"\documentclass{article}" + "\n" + r"\usepackage{iclr2026_conference,times}"
    else:
        raise ValueError("Choose plain, cvpr or iclr for a source project")
    head += "\n" + r"\usepackage[utf8]{inputenc}\usepackage[T1]{fontenc}" + "\n"
    head += r"\usepackage{amsmath,amssymb,graphicx,booktabs,tabularx,url,flafter}" + "\n" + r"\usepackage[hidelinks]{hyperref}" + "\n"
    lines, body, title = report.splitlines(), [], "Research draft"
    in_list, code, abstract, refs = False, False, False, False
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            if in_list:
                body.append(r"\end{itemize}"); in_list = False
            body.append(r"\end{verbatim}" if code else r"\begin{verbatim}")
            code = not code; i += 1; continue
        if code:
            if r"\end{verbatim}" in line:
                raise ValueError("Code listing contains a verbatim terminator")
            body.append(line); i += 1; continue
        if line.startswith("# "):
            title = line[2:].strip(); i += 1; continue
        heading = re.match(r"^(#{2,4})\s+(.*)", line)
        if heading:
            if in_list:
                body.append(r"\end{itemize}"); in_list = False
            if abstract:
                body.append(r"\end{abstract}"); abstract = False
            label = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", heading[2]).strip()
            if label.casefold() in {"references", "sources", "bibliography"}:
                refs = True; i += 1; continue
            refs = False
            if label.casefold() == "abstract":
                body.append(r"\begin{abstract}"); abstract = True
            else:
                cmd = {2: "section", 3: "subsection", 4: "subsubsection"}[len(heading[1])]
                body.append("\\" + cmd + "{" + inline(label, keys) + "}")
            i += 1; continue
        if refs or line.startswith(">"):
            i += 1; continue
        if line.strip().startswith("|"):
            table = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                row = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in row):
                    table.append(row)
                i += 1
            columns = len(table[0]) if table else 0
            if not columns or any(len(row) != columns for row in table):
                raise ValueError("Malformed Markdown table")
            wide = template == "cvpr" and columns > 4
            environment = "table*" if wide else "table"
            body += ["\\begin{" + environment + "}[t]" if wide else r"\begin{table}[htbp]", r"\centering\small",
                     r"\begin{tabularx}{\linewidth}{" + "X" * columns + "}", r"\toprule"]
            for number, row in enumerate(table):
                body.append(" & ".join(inline(cell, keys) for cell in row) + r" \\")
                if number == 0:
                    body.append(r"\midrule")
            body += [r"\bottomrule\end{tabularx}", "\\end{" + environment + "}"]
            continue
        image = re.fullmatch(r"!\[([^\]]*)\]\(([^)]+)\)", line.strip())
        if image:
            path = Path(image[2])
            if path.is_absolute() or ".." in path.parts or re.search(r"[{}\\]", image[2]):
                raise ValueError("Unsafe figure path")
            body += [r"\begin{figure}[t]\centering", r"\includegraphics[width=\linewidth]{" + image[2] + "}",
                     r"\caption{" + inline(image[1], keys) + "}", r"\end{figure}"]
        elif re.match(r"^\s*[-*]\s+", line):
            if not in_list:
                body.append(r"\begin{itemize}"); in_list = True
            body.append(r"\item " + inline(re.sub(r"^\s*[-*]\s+", "", line), keys))
        else:
            if in_list:
                body.append(r"\end{itemize}"); in_list = False
            body.append(inline(line, keys))
        i += 1
    if code:
        raise ValueError("Unclosed Markdown code fence")
    if in_list: body.append(r"\end{itemize}")
    if abstract: body.append(r"\end{abstract}")
    author = " \\and ".join(escape(a) for a in authors) if authors else "Anonymous authors"
    head += r"\title{" + inline(title, keys) + "}\n" + r"\author{" + author + "}\n"
    bibliography = r"\bibliographystyle{" + bst + "}\n" + r"\bibliography{references}" + "\n" if keys else ""
    tail = "\n" + bibliography + r"\end{document}" + "\n"
    return head + "\\begin{document}\n\\maketitle\n" + "\n".join(body) + tail


def export_project(report, papers, output, template="cvpr", *, figure_base=None, authors=None):
    from . import workspace as WS
    from .crew_polish import to_bibtex
    from .research_project import unlinked
    output = Path(output).absolute()
    unlinked(output.parent,output.name)
    source_report_sha256 = hashlib.sha256(report.encode("utf8")).hexdigest()
    if output.exists() and any(output.iterdir()):
        raise ValueError("Choose an empty LaTeX project folder; existing sources are preserved")
    output.mkdir(parents=True, exist_ok=True)
    assets = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "assets/latex"
    if template == "plain":
        name, metadata = "plain", {"files": []}
    else:
        name = TEMPLATES[template][0]
        metadata = json.loads((assets / "sources.json").read_text(encoding="utf8"))[name]
    generated = {}
    source_figures={}
    def save(name, data):
        WS.atomic_write(output / name, data)
        generated[name] = hashlib.sha256(data).hexdigest()
    for item in metadata["files"]:
        data = (assets / name / item["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("Bundled style digest mismatch")
        save(item["file"], data)
    if template != "plain":
        save('STYLE_NOTICE.md',(assets/'NOTICE.md').read_bytes())
    for match in list(re.finditer(r"!\[([^\]]*)\]\(([^)]+)\)", report)):
        if figure_base is None:
            raise ValueError("Figure source folder is required")
        base = Path(figure_base).resolve()
        source = unlinked(base,match[2])
        if not source.is_relative_to(base) or not source.is_file() or source.is_symlink() or source.suffix.lower() not in {".png", ".jpg", ".jpeg", ".pdf"}:
            raise ValueError("Figure must be a regular supported file within the source folder")
        from .research_project import read_bytes
        data = read_bytes(source)
        source_figures[match[2]]=hashlib.sha256(data).hexdigest()
        target = "figures/" + hashlib.sha256(data).hexdigest()[:12] + source.suffix.lower()
        (output / "figures").mkdir(exist_ok=True)
        save(target, data)
        report = report.replace(match[0], "![" + match[1] + "](" + target + ")")
    save("main.tex", document(report, papers, template, authors).encode("utf8"))
    save("references.bib", to_bibtex(papers, indices(report)).encode("utf8"))
    manifest = {"template": name, "template_source": metadata, "files": generated,
                'source_figure_hashes':source_figures,
                "source_report_sha256": source_report_sha256,
                "scope": "Anonymous review-format draft; verify venue rules, submission ID and author metadata before submission."}
    save("manifest.json", json.dumps(manifest, indent=2).encode("utf8"))
    return {"project": str(output), "main": str(output / "main.tex"), "manifest": manifest}


def compile_project(project, compiler="tectonic", timeout=180, *, image_digest=None, runner=None):
    """Compatibility entrypoint: prepared isolation only, never a host compiler."""
    from .research_export import compile_draft
    from .venue_profiles import resolve_profile
    from .research_project import unlinked,read_record
    from . import storage
    try:
        manifest=json.loads(read_record(unlinked(Path(project).absolute(),'manifest.json')))
        profile_id={'cvpr2027':'cvpr-2027-review','iclr2026':'iclr-2026-review'}.get(manifest.get('template'))
        if profile_id is None:raise ValueError('Unknown generated conference template')
        if type(timeout) is not int or not 1<=timeout<=3600:raise ValueError('Invalid compile timeout')
        digest=image_digest if image_digest is not None else storage.get_setting('research_runtime_image','')
        validation=compile_draft(Path(project),resolve_profile(profile_id),digest,runner=runner,timeout_seconds=timeout)
        result={**validation,'validation':validation,'isolated_status':validation['status'],
                'status':'success' if validation['status']=='compiled' else 'error' if validation['status']=='failed' else validation['status'],
                'layout_warnings':validation.get('layout_findings',[])}
        from .research_project import sha
        result['sha256']=sha({k:v for k,v in result.items() if k!='sha256'})
        return result
    except (ValueError,TypeError,KeyError,OSError) as exc:
        return {'status':'error','pdf':None,'error':str(exc),'host_fallback':False}


def package_project(project, destination):
    """Package only verified generated files, never runtime prompts or inputs."""
    from .research_export import SOURCE_NAME
    from .research_project import unlinked,read_record
    project = Path(project).absolute()
    unlinked(project.parent,project.name)
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf8"))
    checked = []
    for name, expected in manifest["files"].items():
        if not isinstance(name,str) or not SOURCE_NAME.fullmatch(name):
            raise ValueError('Non-allowlisted manuscript source')
        path = unlinked(project,name)
        if not path.is_relative_to(project) or not path.is_file() or hashlib.sha256(read_record(path)).hexdigest() != expected:
            raise ValueError("LaTeX project file changed or escaped the project folder")
        checked.append((name, path))
    destination=Path(destination).absolute();unlinked(destination.parent,destination.name)
    if destination.exists():raise ValueError('Choose a fresh source package path')
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, path in checked:
            archive.write(path, name)
        archive.write(project / "manifest.json", "manifest.json")
    return str(destination)
