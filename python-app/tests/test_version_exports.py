import io
import json
from pathlib import Path
import sys
import zipfile

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import version_exports as exports
from core.research_project import sha
from core.writing_assistant import DraftVersionStore


def project(base):
    text = "# Demo\n\n## Results\n\nOne study reported latency [2]."
    (base / "draft.md").write_bytes(text.encode())
    data = (b"@article{ref1, title={First study}, author={J. Smith}, year={2001}}\n"
            b"@article{ref2, title={Second study}, author={P. Jones}, year={2002}}\n")
    (base / "papers.bib").write_bytes(data)
    store = DraftVersionStore.for_manuscript(base, "draft.md", text)
    initial = store.initialize(text)
    return store, initial, data


def test_export_the_selected_revision_with_no_invented_or_uncited_sources(tmp_path):
    store, v1, data = project(tmp_path)
    assert "citation [2]" in exports.blocked_reason(tmp_path, "draft.md", v1, "bib")
    assert exports.inspect_catalog(data, v1) == [(2, "Second study")]
    exports.bind(tmp_path, "draft.md", v1, "papers.bib", sha(data))
    start = v1["content"].index("One study")
    v2 = store.edit_manually(start=start, end=start + 9, replacement="A single study")
    for ver in (v1, v2):
        bib = exports.render(tmp_path, "draft.md", ver, "bib")
        assert b"Second study" in bib and b"First study" not in bib
        assert b"TI  - Second study" in exports.render(tmp_path, "draft.md", ver, "ris")
        raw = exports.render(tmp_path, "draft.md", ver, "zip")
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            assert archive.read("references.bib") == bib
            assert json.loads(archive.read("manifest.json"))["source_report_sha256"] == ver["sha256"]
            assert (b"A single study" in archive.read("main.tex")) == (ver == v2)
    start = v2["content"].index("[2]")
    v3 = store.edit_manually(start=start, end=start + 3, replacement="[1]")
    with pytest.raises(ValueError, match="citation"):
        exports.render(tmp_path, "draft.md", v3, "bib")
    (tmp_path / "papers.bib").write_bytes(data.replace(b"Second study", b"Another title"))
    with pytest.raises(ValueError, match="changed"):
        exports.render(tmp_path, "draft.md", v2, "zip")


def test_no_citation_or_unknown_format_is_explained_and_changed_origin_blocks_copy(tmp_path):
    (tmp_path / "draft.md").write_bytes(b"Short text.")
    store = DraftVersionStore.for_manuscript(tmp_path, "draft.md", "Short text.")
    version = store.initialize("Short text.")
    assert "no numbered citations" in exports.blocked_reason(tmp_path, "draft.md", version, "bib")
    assert not exports.blocked_reason(tmp_path, "draft.md", version, "zip")
    with pytest.raises(ValueError, match="Unsupported"):
        exports.render(tmp_path, "draft.md", version, "bogus")
    (tmp_path / "draft.md").write_text("Different")
    assert exports.blocked_reason(tmp_path, "draft.md", version, "zip")


def test_studio_menu_saves_versioned_sources_and_refuses_changes(tmp_path):
    from core.research_studio_ui import ResearchStudioPanel
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    _, version, data = project(tmp_path)
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.btn_w_load.click()
    panel._refresh_formats()
    assert not panel.w_formats["bib"].isEnabled()
    exports.bind(tmp_path, "draft.md", version, "papers.bib", sha(data))
    panel._refresh_formats()
    for key in ("zip", "bib", "ris"):
        action = panel.w_formats[key]
        assert action.isEnabled()
        action.trigger()
        assert (tmp_path / "exports" / f"draft-v1.{key}").is_file()
    (tmp_path / "draft.md").write_bytes(b"External edit")
    panel.btn_w_export.click()
    assert not (tmp_path / "exports/draft-v1.md").exists() and "blocked" in panel.w_status.text()
    panel.close()
    app.processEvents()
