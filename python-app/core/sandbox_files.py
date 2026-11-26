"""Bounded transfer of data artifacts out of an experiment jail.

The same trusted helper runs under isolated Python on WSL and locally for Docker.
It never executes or imports experiment output. Links, executable file types and
paths outside the selected output tree are not transferred.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from . import workspace as WS

# Self-contained because the WSL jail does not contain the desktop app package.
COLLECT_CODE = r'''
import json, os, shutil, stat, sys
from pathlib import Path
src, dst = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
exts = {'.json', '.csv', '.tsv', '.md', '.txt', '.log', '.png', '.jpg', '.jpeg',
        '.svg', '.pdf', '.npy', '.npz', '.joblib', '.tex', '.bib', '.ris',
        '.yaml', '.yml', '.html', '.py'}
files, skipped, total, visited = [], [], 0, 0
for folder, dirs, names in os.walk(src, followlinks=False):
    dirs[:] = sorted(d for d in dirs if d not in {'inputs', '__pycache__', '.cache'}
                     and not (Path(folder) / d).is_symlink())
    for name in sorted(names):
        visited += 1
        if visited > 4000:
            skipped.append('File scan capped at 4000 entries')
            break
        p = Path(folder) / name
        rel = p.relative_to(src).as_posix()
        if rel in {'experiment.py', 'stdout.txt'}:
            continue
        try:
            st = p.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError('links/nonregular files are not exported')
            if not p.resolve().is_relative_to(src) or ':' in rel or '\\' in rel:
                raise ValueError('invalid artifact path')
            if p.suffix.lower() not in exts:
                raise ValueError('unsupported artifact type')
            if st.st_size > 16 * 1024 * 1024 or total + st.st_size > 64 * 1024 * 1024 or len(files) >= 2000:
                raise ValueError('artifact transfer size/count cap')
            target = dst / rel
            if target.exists():
                raise ValueError('destination already exists')
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, target)
            total += st.st_size
            files.append({'path': rel, 'bytes': st.st_size})
        except (OSError, ValueError) as exc:
            if len(skipped) < 100:
                skipped.append(rel + ': ' + str(exc))
    if visited > 4000:
        break
print(json.dumps({'files': files, 'bytes': total, 'skipped': skipped}))
'''


def collect_local(source: Path, destination: Path) -> dict:
    proc = subprocess.run([sys.executable, "-I", "-c", COLLECT_CODE,
                           str(source), str(destination)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    if proc.returncode:
        raise RuntimeError("Could not collect experiment artifacts: " + proc.stderr[-300:])
    return json.loads(proc.stdout)


def persist(collected: Path, workdir: Path, manifest: dict) -> dict:
    """Publish verified regular outputs without clobbering inputs or previous files."""
    kept, skipped = [], list(manifest.get("skipped") or [])
    for item in manifest.get("files") or []:
        rel = item["path"]
        try:
            src = WS._jail(rel, base=collected)
            dst = WS._jail(rel, base=workdir)
            if dst.exists():
                raise FileExistsError("existing file left untouched")
            if src.is_symlink() or not src.is_file() or src.stat().st_size != item["bytes"]:
                raise ValueError("collected artifact identity changed")
            with src.open("rb") as f:
                data = f.read(16 * 1024 * 1024 + 1)
            if len(data) != item["bytes"]:
                raise ValueError("collected artifact size changed")
            WS.atomic_write(dst, data)
            kept.append(item)
        except (OSError, ValueError, PermissionError) as exc:
            skipped.append(f"{rel}: {exc}")
    result = {"files": kept, "skipped": skipped}
    WS.atomic_write(WS._jail("artifact_collection.json", base=workdir),
                    json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"))
    return result
