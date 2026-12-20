"""Private controller-to-worker input transport for fixed reviewed batches.

No writable or readable host mount is passed to the batch container. The trusted
bootstrap lives in this controller, not in selected data or model output.
"""
from __future__ import annotations

import base64
import hashlib
import json

DATA_CAP = 1024 * 1024
WIRE_CAP = 2 * 1024 * 1024
INPUT_TMPFS_MB = 2
CSV_RECIPE_SHA256 = "db51ba9aee264d01785b5bb01b309a7e08f0412a7fc8482c6b8e3503c3e06596"
SIZES = {"job.json": 4096, "experiment.py": 16384,
         "data/dataset.csv": DATA_CAP, "data/parameters.json": 4096}

# Constant controller code only. It starts the existing pinned image's worker
# after checking exact streamed bytes. Nothing from the CSV is evaluated.
BOOTSTRAP = """
import base64, hashlib, json, os, sys
from pathlib import Path
if os.getuid() != 65534 or os.getgid() != 65534:
    raise ValueError("Fixed batch bootstrap must be unprivileged")
cap = 2 * 1024 * 1024
wire = sys.stdin.buffer.readline(cap + 1)
if not wire.endswith(b"\\n") or len(wire) > cap or hashlib.sha256(wire).hexdigest() != sys.argv[1]:
    raise ValueError("Fixed batch transport identity mismatch")
record = json.loads(wire)
limits = {"job.json": 4096, "experiment.py": 16384,
          "data/dataset.csv": 1024*1024, "data/parameters.json": 4096}
if not isinstance(record, dict) or set(record) != set(limits):
    raise ValueError("Fixed batch file list mismatch")
decoded = {}
for name, maximum in limits.items():
    content = base64.b64decode(record[name], validate=True)
    if not 1 <= len(content) <= maximum:
        raise ValueError("Fixed batch input size mismatch")
    decoded[name] = content
root = Path("/inputs")
(root/"data").mkdir(mode=0o700)
for name, content in decoded.items():
    target = root/name
    with target.open("xb") as stream:
        stream.write(content)
    target.chmod(0o400)
os.execv(sys.executable, [sys.executable, "-I", "/worker/runner.py", "experiment", "/inputs/job.json"])
""".strip()


def wire_bundle(entries: tuple[tuple[str, bytes], ...]) -> bytes:
    if not isinstance(entries, tuple) or len(entries) != len(SIZES):
        raise ValueError("Fixed batch file list mismatch")
    record = dict(entries)
    if set(record) != set(SIZES):
        raise ValueError("Fixed batch file list mismatch")
    for name, content in record.items():
        if type(content) is not bytes or not 1 <= len(content) <= SIZES[name]:
            raise ValueError("Fixed batch input size mismatch")
    if hashlib.sha256(record["experiment.py"]).hexdigest() != CSV_RECIPE_SHA256:
        raise PermissionError("Fixed batch transport supports only the reviewed CSV regression recipe")
    raw = json.dumps({k: base64.b64encode(v).decode("ascii") for k, v in record.items()},
                     sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"
    if len(raw) > WIRE_CAP:
        raise ValueError("Fixed batch transport exceeds budget")
    return raw


def transport_sha256() -> str:
    return hashlib.sha256(BOOTSTRAP.encode("utf-8")).hexdigest()
