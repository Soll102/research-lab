"""Pinned official acquisition and bounded, allowlisted PaperWritingBench import.

No ZIP member is executed. Original PDFs, figures and upstream judge annotations
never enter the writing projection. Hashes detect drift, not scientific validity.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import urllib.request
import zipfile

from core.research_project import canonical, sha, unlinked, read_record

REPOSITORY = "yiwen-song/PaperWritingBench"
REVISION = "fbcfcafd042184ca954954b08dfcb92bd7942b51"
ARCHIVE_SHA256 = "02c1a7d2e23996e37761d004ddf5cea03c7a51a490f32d617334a329aee2da7d"
ARCHIVE_BYTES = 1143836074
METADATA_BLOB = "7782f6d18b52bf0155c3dd5bad9d59f45e9e8340"
CARD_BLOB = "3aad06a5cb3e69abc064e322098e127f7ba5f427"
VENUES = ("cvpr2025", "iclr2025")
PAPER_ID = re.compile(r"(cvpr2025|iclr2025)_[a-f0-9]{10}")
INPUT_NAMES = ("idea_sparse.md", "idea_dense.md", "experimental_log.md")
MAX_TEXT = 2 * 1024 * 1024


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def blob_hash(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def checked_metadata(data: bytes) -> list[dict]:
    if len(data) > MAX_TEXT or blob_hash(data) != METADATA_BLOB:
        raise ValueError("Official metadata bytes changed")
    rows = json.loads(data.decode("utf8"))
    if not isinstance(rows, list) or len(rows) != 200:
        raise ValueError("Expected the official 200-paper metadata")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"venue", "id", "num_figures", "num_tables", "paper_dir"}:
            raise ValueError("Unknown paper metadata fields")
        if not PAPER_ID.fullmatch(row["id"]) or row["id"] in seen or row["venue"] not in VENUES:
            raise ValueError("Invalid/duplicate paper identity")
        if not row["id"].startswith(row["venue"] + "_") or row["paper_dir"] != f"{row['venue']}/papers/{row['id']}":
            raise ValueError("Paper path and venue disagree")
        if any(type(row[k]) is not int or not 0 <= row[k] <= 100 for k in ("num_figures", "num_tables")):
            raise ValueError("Invalid figure/table counts")
        seen.add(row["id"])
    if any(sum(r["venue"] == venue for r in rows) != 100 for venue in VENUES):
        raise ValueError("Expected 100 papers per venue")
    return rows


def verify_cache(cache: Path) -> tuple[list[dict], dict]:
    cache = Path(cache).absolute()
    metadata = read_record(unlinked(cache, "metadata.json"))
    rows = checked_metadata(metadata)
    card = read_record(unlinked(cache, "README.upstream.md"))
    if blob_hash(card) != CARD_BLOB:
        raise ValueError("Official dataset card changed")
    archive = unlinked(cache, "datasets.zip")
    if archive.stat().st_size != ARCHIVE_BYTES or file_hash(archive) != ARCHIVE_SHA256:
        raise ValueError("Official archive identity mismatch")
    return rows, {"repository": REPOSITORY, "revision": REVISION,
                  "archive_sha256": ARCHIVE_SHA256, "archive_bytes": ARCHIVE_BYTES,
                  "metadata_sha256": sha(metadata), "card_sha256": sha(card),
                  "dataset_license_declared": "Apache-2.0",
                  "source_asset_licenses": "Not independently verified; original PDFs/figures are not redistributed.",
                  "input_scope": "LLM-reconstructed materials from published papers, not original lab notebooks."}


def fetch_dataset(cache: Path) -> dict:
    """Explicit download (~1.14 GB), with full identity checks and no model access."""
    cache = Path(cache).absolute()
    unlinked(cache.parent, cache.name)
    if cache.exists():
        _, identity = verify_cache(cache)
        return identity
    cache.mkdir(parents=True)
    for remote, local, expected_size in (("metadata.json", "metadata.json", MAX_TEXT),
                                         ("README.md", "README.upstream.md", MAX_TEXT),
                                         ("datasets.zip", "datasets.zip", ARCHIVE_BYTES)):
        url = f"https://huggingface.co/datasets/{REPOSITORY}/resolve/{REVISION}/{remote}?download=true"
        target = unlinked(cache, local)
        partial = unlinked(cache, local + ".partial")
        with urllib.request.urlopen(url, timeout=120) as response, partial.open("xb") as handle:
            total = 0
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > expected_size:
                    raise ValueError("Download exceeds the pinned/bounded size")
                handle.write(chunk)
        partial.rename(target)
        if remote == "metadata.json":
            checked_metadata(target.read_bytes())
        elif remote == "README.md" and blob_hash(target.read_bytes()) != CARD_BLOB:
            raise ValueError("Official dataset card changed")
        print(json.dumps({"event": "downloaded", "file": remote, "bytes": total}), flush=True)
    _, identity = verify_cache(cache)
    return identity


def split_metadata(rows: list[dict], seed: str = "ailabs-writing-v1", pilot_per_venue: int = 10) -> dict:
    if not isinstance(seed, str) or not seed or len(seed) > 128:
        raise ValueError("Bounded explicit split seed required")
    if type(pilot_per_venue) is not int or not 1 <= pilot_per_venue <= 20:
        raise ValueError("Pilot must contain 1–20 papers per venue")
    pilot, heldout = [], []
    for venue in VENUES:
        ranked = sorted((r for r in rows if r["venue"] == venue),
                        key=lambda r: (sha((seed + ":" + r["id"]).encode()), r["id"]))
        pilot.extend(r["id"] for r in ranked[:pilot_per_venue])
        heldout.extend(r["id"] for r in ranked[pilot_per_venue:])
    return {"seed": seed, "pilot_per_venue": pilot_per_venue, "pilot": pilot, "heldout": heldout,
            "scope": "Development split fixed before generation; public-paper memorization is still possible."}


def case_id(paper_id: str) -> str:
    if not PAPER_ID.fullmatch(paper_id):
        raise ValueError("Unknown paper ID")
    return paper_id.replace("_", "-")


def _members(archive: zipfile.ZipFile) -> dict:
    infos = archive.infolist()
    if len(infos) > 10000:
        raise ValueError("Archive member limit exceeded")
    bank = {}
    for item in infos:
        name = item.filename
        # ZipInfo normalizes backslashes on Windows and truncates NULs on all
        # hosts. Validate the original central-directory name as well.
        if item.orig_filename != name:
            raise ValueError("Unsafe archive member name normalization")
        path = PurePosixPath(name)
        if (not name or "\\" in name or ":" in name or name.startswith("/")
                or any(p in ("", ".", "..") for p in name.rstrip("/").split("/"))
                or path.parts[0] != "datasets"):
            raise ValueError("Unsafe archive member")
        mode = item.external_attr >> 16
        if stat.S_ISLNK(mode) or item.flag_bits & 1:
            raise ValueError("Linked/encrypted archive members are forbidden")
        if name in bank:
            raise ValueError("Duplicate archive member")
        bank[name] = item
    return bank


def import_materials(cache: Path, output: Path, *, split: str = "pilot", seed: str = "ailabs-writing-v1",
                     pilot_per_venue: int = 10) -> dict:
    rows, upstream = verify_cache(cache)
    partition = split_metadata(rows, seed, pilot_per_venue)
    if split not in ("pilot", "heldout", "all"):
        raise ValueError("Unknown study split")
    selected = partition[split] if split != "all" else partition["pilot"] + partition["heldout"]
    row_bank = {r["id"]: r for r in rows}
    prepared, cases = {}, []
    with zipfile.ZipFile(unlinked(Path(cache), "datasets.zip")) as archive:
        bank = _members(archive)
        for paper in selected:
            row = row_bank[paper]
            sid = case_id(paper)
            files = {}
            for name in INPUT_NAMES:
                member = f"datasets/{row['paper_dir']}/raw_materials/{name}"
                info = bank.get(member)
                if info is None or info.is_dir() or not 1 <= info.file_size <= MAX_TEXT:
                    raise ValueError("Missing/oversized writing input: " + member)
                # Bounded read, CRC verification by zipfile; no extractall().
                with archive.open(info) as handle:
                    raw = handle.read(MAX_TEXT + 1)
                if len(raw) != info.file_size or not raw.decode("utf-8-sig").strip():
                    raise ValueError("Invalid writing input bytes")
                rel = f"materials/{sid}/{name}"
                files[name] = {"path": rel, "sha256": sha(raw), "bytes": len(raw), "archive_member": member}
                prepared[rel] = raw
            cases.append({"id": sid, "paper_id": paper, "venue": row["venue"], "files": files})
    study = {"schema": 1, "suite": "PaperWritingBench / AI Labs writing protocol v1",
             "upstream": upstream, "split": split, "partition": partition, "cases": cases,
             "representation": "markdown", "primary_quality": "independent human pairwise preference",
             "original_paper_in_writer_inputs": False, "upstream_judgments_in_writer_inputs": False,
             "scientific_validity": "unassessed", "human_review": None}
    study["sha256"] = sha(study)
    output = Path(output).absolute()
    unlinked(output.parent, output.name)
    if output.exists():
        raise ValueError("Choose a fresh study output; old inputs are immutable")
    # Validate every selected input before any study file is created.
    output.mkdir(parents=True)
    for rel, raw in prepared.items():
        target = unlinked(output, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    (output / "metadata.upstream.json").write_bytes(read_record(unlinked(Path(cache), "metadata.json")))
    (output / "README.upstream.md").write_bytes(read_record(unlinked(Path(cache), "README.upstream.md")))
    (output / "study.json").write_bytes(canonical(study))
    return study


def load_study(root: Path) -> dict:
    root = Path(root).absolute()
    study = json.loads(read_record(unlinked(root, "study.json")))
    if study.get("schema") != 1 or study.get("sha256") != sha({k: v for k, v in study.items() if k != "sha256"}):
        raise ValueError("Study identity changed")
    upstream = study["upstream"]
    if (upstream.get("repository"), upstream.get("revision"), upstream.get("archive_sha256")) != (REPOSITORY, REVISION, ARCHIVE_SHA256):
        raise ValueError("Study is not bound to the pinned official release")
    metadata = read_record(unlinked(root, "metadata.upstream.json"))
    rows = checked_metadata(metadata)
    card = read_record(unlinked(root, "README.upstream.md"))
    if (sha(metadata) != upstream["metadata_sha256"] or blob_hash(card) != CARD_BLOB
            or sha(card) != upstream["card_sha256"]):
        raise ValueError("Frozen upstream provenance changed")
    if study["partition"] != split_metadata(rows, study["partition"]["seed"], study["partition"]["pilot_per_venue"]):
        raise ValueError("Study partition no longer matches the frozen selection protocol")
    seen = set()
    for case in study["cases"]:
        sid = case_id(case["paper_id"])
        if case["id"] != sid or sid in seen or case["venue"] not in VENUES or set(case["files"]) != set(INPUT_NAMES):
            raise ValueError("Invalid study case")
        seen.add(sid)
        for name, binding in case["files"].items():
            if binding["path"] != f"materials/{sid}/{name}":
                raise ValueError("Unexpected production input path")
            raw = read_record(unlinked(root, binding["path"]))
            if len(raw) != binding["bytes"] or len(raw) > MAX_TEXT or sha(raw) != binding["sha256"]:
                raise ValueError("Frozen writing input changed")
            raw.decode("utf-8-sig", errors="strict")
    selected = study["partition"][study["split"]] if study["split"] != "all" else study["partition"]["pilot"] + study["partition"]["heldout"]
    if [c["paper_id"] for c in study["cases"]] != selected or set(study["partition"]["pilot"]) & set(study["partition"]["heldout"]):
        raise ValueError("Frozen study selection changed")
    return study


def writer_inputs(root: Path, study: dict, sid: str, density: str = "sparse") -> dict:
    if density not in ("sparse", "dense"):
        raise ValueError("Unknown idea density")
    case = next((c for c in study["cases"] if c["id"] == sid), None)
    if case is None:
        raise ValueError("Case not selected in this study")
    result = {}
    for role, name in (("idea", f"idea_{density}.md"), ("experimental_log", "experimental_log.md")):
        binding = case["files"][name]
        raw = read_record(unlinked(Path(root), binding["path"]))
        if sha(raw) != binding["sha256"]:
            raise ValueError("Writing input changed")
        result[role] = raw.decode("utf-8-sig")
    return result
