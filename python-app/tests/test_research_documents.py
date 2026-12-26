import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_pdf_review_identity_and_anchors(tmp_path):
    import fitz
    from core.research_documents import extract_pdf_review
    doc=fitz.open();page=doc.new_page();page.insert_text((72,72),'Synthetic observation 0.125 s.');path=tmp_path/'draft.pdf';doc.save(path);doc.close()
    r=extract_pdf_review(path)
    assert r['format']=='pdf' and r['pages']==1 and r['paragraphs'][0]['page']==1
    assert r['text_sha256'] and r['document_sha256'] and r['coverage']['visuals']=='unassessed'

def test_tex_is_not_markdown_and_macros_remain_unknown(tmp_path):
    from core.research_documents import extract_tex_review
    p=tmp_path/'main.tex';p.write_text(r'\newcommand{\special}{hidden}\special')
    r=extract_tex_review(p)
    assert r['format']=='latex' and r['coverage']['unsupported_macros']

def test_pdf_page_limit(tmp_path):
    import fitz
    from core.research_documents import extract_pdf_review
    doc=fitz.open()
    for _ in range(65):doc.new_page()
    p=tmp_path/'large.pdf';doc.save(p);doc.close()
    with pytest.raises(ValueError):extract_pdf_review(p)


def test_page_reader_dependencies_remain_available_to_the_desktop_app():
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtPdfWidgets import QPdfView
    assert QPdfDocument and QPdfView
    script = (Path(__file__).resolve().parents[1] / "build_exe.ps1").read_text("utf-8-sig")
    assert '"PySide6.QtPdf"' not in script and '"PySide6.QtPdfWidgets"' not in script
