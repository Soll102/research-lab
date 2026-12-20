"""Bounded snapshot/stream for explicitly approved manual OCI experiments only."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from .research_project import unlinked

DATA_CAP = 16 * 1024 * 1024
SOURCE_CAP = 128 * 1024
JOB_CAP = 16 * 1024
HEADER_CAP = 8192
INPUT_TMPFS_MB = 18
PATH = re.compile(r"(?:job\.json|experiment\.py|data/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\.(?:csv|tsv|json|jsonl|txt))")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Trusted bootstrap, not model-controlled source. Header hash in argv comes from
# the already approved snapshot, and no staged host file is mounted into Docker.
BOOTSTRAP = """
import hashlib, json, os, re, sys
from pathlib import Path
if os.getuid() != 65534 or os.getgid() != 65534:
    raise ValueError("Reviewed snapshot bootstrap must be unprivileged")
source = sys.stdin.buffer
header = source.readline(8193)
if len(header) > 8192 or not header.endswith(b"\\n") or hashlib.sha256(header).hexdigest() != sys.argv[1]:
    raise ValueError("Reviewed snapshot header failed verification")
entries = json.loads(header)
pattern = re.compile(r"(?:job\\.json|experiment\\.py|data/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\\.(?:csv|tsv|json|jsonl|txt))")
if not isinstance(entries, list) or not 2 <= len(entries) <= 10:
    raise ValueError("Reviewed snapshot file count mismatch")
seen = set()
total = 0
for row in entries:
    if not isinstance(row, list) or len(row) != 3:
        raise ValueError("Reviewed snapshot header record mismatch")
    path, n, digest = row
    if (not isinstance(path, str) or len(path) > 512 or not pattern.fullmatch(path)
            or path in seen or type(n) is not int or n < 0
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("Reviewed snapshot file metadata mismatch")
    seen.add(path)
    if (path == "experiment.py" and not 1 <= n <= 131072
            or path == "job.json" and not 1 <= n <= 16384):
        raise ValueError("Reviewed snapshot source/manifest exceeds cap")
    if path.startswith("data/"):
        total += n
if not {"job.json", "experiment.py"} <= seen or total > 16777216:
    raise ValueError("Reviewed snapshot data exceeds cap")
root = Path("/inputs")
for path, remaining, expected in entries:
    target = root/path
    target.parent.mkdir(parents=True, exist_ok=True)
    actual = hashlib.sha256()
    with target.open("xb") as out:
        while remaining:
            chunk = source.read(min(remaining, 65536))
            if not chunk:
                raise ValueError("Reviewed snapshot stream ended early")
            out.write(chunk)
            actual.update(chunk)
            remaining -= len(chunk)
    if actual.hexdigest() != expected:
        raise ValueError("Reviewed snapshot content failed verification")
    target.chmod(0o400)
if source.read(1):
    raise ValueError("Unexpected reviewed snapshot stream bytes")
os.execv(sys.executable, [sys.executable, "-I", "/worker/runner.py", "experiment", "/inputs/job.json"])
""".strip()
POLICY = "manual-reviewed-binary-snapshot-v1:" + sha(BOOTSTRAP.encode("utf8"))


@dataclass(frozen=True)
class Snapshot:
    files: tuple[tuple[str, bytes], ...]
    records: tuple[tuple[str, int, str], ...]
    header: bytes
    header_sha256: str

    def file_hashes(self):
        return {name: digest for name, n, digest in self.records}

    def write_to(self, stream):
        stream.write(self.header)
        for _, blob in self.files:
            stream.write(blob)


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def _read_plain_file(root: Path, relative: str, cap: int) -> bytes:
    path = unlinked(root, relative)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > cap:
        raise ValueError("Invalid ordinary experiment snapshot file or size")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(before):
            raise PermissionError("Experiment snapshot changed during read")
        content = stream.read(cap+1)
        if _identity(os.fstat(stream.fileno())) != _identity(opened):
            raise PermissionError("Experiment snapshot changed during read")
    if len(content) != opened.st_size or len(content) > cap:
        raise PermissionError("Experiment snapshot byte count changed during read")
    return content


def capture(job: dict, paths: list[Path]) -> Snapshot:
    """Read one exact, bounded in-memory copy before comparing the review receipt."""
    root = Path(job["input_stage"])
    relative = sorted(p.relative_to(root).as_posix() for p in paths)
    if (not 2 <= len(relative) <= 10 or len(set(relative)) != len(relative)
            or not {"job.json", "experiment.py"} <= set(relative)
            or any(len(r) > 512 or not PATH.fullmatch(r) for r in relative)):
        raise ValueError("Invalid reviewed experiment file set")
    files = []
    total = 0
    for name in relative:
        cap = SOURCE_CAP if name == "experiment.py" else JOB_CAP if name == "job.json" else DATA_CAP-total
        content = _read_plain_file(root,name,cap)
        if name.startswith("data/"):
            total += len(content)
        files.append((name,content))
    fields = dict(files)
    if not fields["experiment.py"].decode("utf8").strip():
        raise ValueError("Source is empty")
    records = tuple((name,len(blob),sha(blob)) for name,blob in files)
    job_record = json.loads(fields["job.json"])
    required = {"schema":1,"files":{k:v for k,_,v in records if k!="job.json"},
                "timeout_seconds":job["timeout_seconds"],"max_artifact_bytes":512*1024,
                "max_output_bytes":job["max_output_bytes"],"max_log_bytes":job["max_log_bytes"]}
    if not isinstance(job_record,dict) or job_record != required:
        raise PermissionError("Experiment snapshot manifest no longer matches its files or approved limits")
    header = json.dumps(records,separators=(",",":")).encode("ascii")+b"\n"
    if len(header) > HEADER_CAP:
        raise ValueError("Experiment snapshot header exceeds cap")
    return Snapshot(tuple(files), records, header, sha(header))
