"""Read-only retry and budget preflight from run_lab; no credentials or backend probes."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core import budget as B, crew_graph as G, crew_metadata, crew_protocol as P
from core import crew_state as CS, workspace as WS


def _verified_predecessors(saved: dict) -> bool:
    """Use the saved graph, not just a requested writer/reviewer retry, for the lower cap."""
    if saved.get("schema") != CS.SCHEMA or saved.get("workflow_version") != P.WORKFLOW_VERSION:
        return False
    options = saved["options"]
    nodes = G.nodes_for_kind(options["task_kind"], allow_code=options["run_experiments"],
                             research_mode=(saved.get("research_project") or {}).get("mode"),
                             autonomous=bool(saved.get("autonomous_web")))
    progress = saved["progress"]
    if progress["graph_signature"] != P.digest([(node.name, node.deps) for node in nodes]):
        return False
    required = {node.name for node in nodes} - {"writer", "reviewer"}
    if not required or not required <= set(progress["completed_nodes"]):
        return False
    receipts = saved["context"]["node_receipts"]
    for name in required:
        receipt = receipts[name]
        if (receipt["state"] != "complete" or receipt["workflow_version"] != P.WORKFLOW_VERSION
                or not isinstance(receipt["output"], dict)
                or receipt["output_sha256"] != P.digest(receipt["output"])):
            return False
    return True


def report_only_resume(args) -> bool:
    if not args.resume_run or args.retry_from not in (None, "writer", "reviewer"):
        return False
    try:
        saved = CS.read_json(Path(args.resume_run), "context/checkpoint.json")
        return _verified_predecessors(saved)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        # Missing or malformed state must never lower the minimum request count.
        return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--question-file", required=True,
                        help="Workspace-relative UTF-8 question")
    parser.add_argument("--seed-paper", required=True,
                        help="Workspace-relative paper metadata JSON")
    parser.add_argument("--input", action="append", default=[],
                        help="Workspace-relative frozen text/data input; repeat, up to 8")
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--minutes", type=int, default=25)
    parser.add_argument("--step-seconds", type=int, default=240)
    parser.add_argument("--words", type=int, default=3000)
    parser.add_argument("--experiment-seconds", type=int, default=120)
    parser.add_argument("--max-papers", type=int, default=4)
    parser.add_argument("--budget-mode", choices=["eco", "balanced", "premium"], default="balanced")
    parser.add_argument("--revision-rounds", type=int, choices=range(4),
                        help="Explicit total report-revision cap (0..3), including completed rounds")
    parser.add_argument("--resume-run", type=Path)
    parser.add_argument("--retry-from", choices=["design", "experiment", "writer", "reviewer"],
                        help="Check a retry boundary without running it; requires --resume-run")
    parser.add_argument("--preflight", action="store_true")
    return parser


def _validate_args(args: argparse.Namespace, parser: argparse.ArgumentParser) -> bool:
    if args.retry_from and not args.resume_run:
        parser.error("--retry-from requires --resume-run")
    if args.resume_run and not args.resume_run.resolve().is_relative_to(args.workspace.resolve()):
        parser.error("Run directory must stay in the prepared study workspace")
    report_only = report_only_resume(args)
    minimum_requests = 1 if report_only else 20
    if not minimum_requests <= args.requests <= 100 or not 1 <= args.minutes <= 60:
        parser.error(f"Use {minimum_requests}..100 requests and 1..60 minutes")
    if not 3000 <= args.words <= 12000 or not 30 <= args.step_seconds <= 900 or not 1 <= args.experiment_seconds <= 300:
        parser.error("Invalid article, model-step or experiment bound")
    if not 1 <= args.max_papers <= 8:
        parser.error("Use 1..8 source papers")
    if not args.workspace.is_dir():
        parser.error("Prepared study workspace does not exist")
    if not 1 <= len(args.input) <= 8:
        parser.error("Attach 1..8 prepared source/protocol/data files")
    if not args.preflight:
        parser.error("Offline retry checks require --preflight")
    return report_only


def _check_inputs(args: argparse.Namespace) -> dict:
    base = args.workspace.resolve()
    question = WS.read_text(args.question_file, base=base).strip()
    seed = json.loads(WS.read_text(args.seed_paper, base=base))
    seeds = seed if isinstance(seed, list) else [seed]
    if not question or not seeds:
        raise ValueError("Question or source metadata is incomplete")
    for paper in seeds:
        normalized = crew_metadata.normalize(paper, required=True)
        if not all(normalized.get(k) for k in ("id", "title", "url")):
            raise ValueError("Question or source metadata is incomplete")
    inputs = []
    for relative in args.input:
        text = WS.read_text(relative, base=base)
        digest = hashlib.sha256(WS._jail(relative, base=base).read_bytes()).hexdigest()
        inputs.append({"path": relative, "sha256": digest, "bytes": len(text.encode("utf-8"))})
    return {"workspace": str(base), "inputs": inputs, "seed_count": len(seeds)}


def main(argv: list[str] | None = None, *, key_configured: bool = False) -> int:
    """Only take a simulated presence flag. Never fetch a key or probe a backend."""
    parser = build_parser()
    args = parser.parse_args(argv)
    report_only = _validate_args(args, parser)
    try:
        inputs = _check_inputs(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    models_free = all(mid.endswith(":free") for models in B.ROLE_MODELS.values() for mid in models)
    probe = {"backends": [], "isolation_available": False}
    if report_only:
        probe["not_required"] = "report-only resume"
    else:
        probe["not_available"] = "offline contract only"
    print(json.dumps({"event": "PREFLIGHT", **inputs, "key_configured": key_configured,
                      "all_role_models_free": models_free, "backend_probe": probe}))
    return 0 if key_configured and models_free and report_only else 2


if __name__ == "__main__":
    raise SystemExit(main())
