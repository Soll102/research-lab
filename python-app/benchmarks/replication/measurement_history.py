"""Opt-in offline replay of an approved measurement archive. Never run archived code."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.replication.measurements import article_cases, check_text, matches, reconstruct


def load_archive(root, manifest_sha256):
    """Only use locally pinned bytes, never the machine paths recorded by the run."""
    if str(root).startswith(("\\\\", "//")):
        raise ValueError("Local archive required")
    root = root.resolve(strict=True)

    def read(name, digest):
        relative = Path(name)
        if relative.anchor or ".." in relative.parts:
            raise ValueError("Invalid archive path")
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("Expected a local file inside the archive")
        data = path.read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"SHA-256 mismatch: {name}")
        return data

    manifest = json.loads(read("measurement_manifest.json", manifest_sha256.lower()))
    if manifest["schema"] != 1 or not isinstance(manifest["files"], dict):
        raise ValueError("Invalid measurement manifest")
    hashes = manifest["files"]
    files = {name: read(name, digest) for name, digest in hashes.items()}
    sources = json.loads(files["source_manifest.json"])["files"]
    source_hashes = {item["path"].replace("\\", "/"): item["sha256"] for item in sources}
    if len(sources) != len(source_hashes) or any(hashes[p] != h for p, h in source_hashes.items()):
        raise ValueError("Invalid source manifest")
    frozen = json.loads(files["run/00_workspace_inputs.json"])
    if not frozen:
        raise ValueError("Missing frozen inputs")
    for item in frozen:
        name = item["path"].replace("\\", "/")
        snapshot = item["snapshot"].replace("\\", "/")
        paths = (name, f"run/{snapshot}", f"workdir/{snapshot}")
        if any(hashes[p] != item["sha256"] for p in paths) or item["bytes"] != len(files[name]):
            raise ValueError("Frozen input mismatch")

    results = json.loads(files["run/05_results.json"])
    report = files["run/08_report.md"].decode("utf8")
    approval = json.loads(files["run/04c_code_conformance.json"])
    expected = json.loads(files["run/lab_independent_verification.json"])
    inputs = [{key: item[key] for key in ("snapshot", "sha256", "bytes")} for item in frozen]
    bindings = {"code_sha256": hashes["run/04_experiment.py"],
                "results_sha256": hashes["run/05_results.json"],
                "input_manifest_sha256": sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()}
    if (expected["all_checks_pass"] is not True or expected["bindings"] != bindings
            or approval["approved"] is not True or approval["code_sha256"] != bindings["code_sha256"]
            or results["ran"] is not True or results["backend"] != "wsl" or results.get("execution_errors")):
        raise ValueError("Unverified run or mismatched bindings")

    def votes(name):
        if name not in source_hashes:
            raise ValueError("Missing judgment source")
        return map(json.loads, files[name].splitlines())

    measured = reconstruct(votes("data/human_judgments.jsonl"), votes("data/gpt4_pair_judgments.jsonl"))
    cells = [dict(c["fresh_measurements"], group=c["group"], turn=c["turn"], setup=c["setup"])
             for c in expected["cells"]]
    if not matches(cells, measured):
        raise ValueError("Archived expectations differ from fresh reconstruction")
    return results, report, measured


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        results, report, measured = load_archive(args.root, args.manifest_sha256)
        rows = results["metrics"]["rows"]
        if not matches(rows, measured) or check_text(report, measured):
            print("failed: results or report disagree with reconstructed cells", file=sys.stderr)
            return 1
        from core.crew_results import render

        cases = article_cases("## 5. Results\n\n" + render(results), rows[0])
        for case, text in cases.items():
            if bool(check_text(text, measured)) != (case != "none"):
                print(f"failed: {case}", file=sys.stderr)
                return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError) as exc:
        print(f"blocked: {exc}", file=sys.stderr)
        return 2
    print(f"passed: archived report and {len(cases)} rendering cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
