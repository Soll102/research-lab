"""Writing-quality benchmark: official materials, actual Crew writing, human review.

Offline commands never access model credentials. Live generation is explicit;
writing quality is not inferred from successful generation or mechanical checks.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")

from core.research_project import canonical, sha, unlinked, read_record, identifier
from benchmarks.paper_writing import dataset as D

APP = Path(__file__).resolve().parents[2]
VARIANTS = ("labs", "single-pass")
QUESTION = ("Write an English research manuscript from the supplied idea and experimental log. "
            "Develop a clear argument, explain methods and findings, critically synthesize the "
            "supplied literature, and preserve limitations. Do not reconstruct a remembered "
            "published paper or invent missing experiments, measurements, significance or novelty.")
SOURCE_FIELDS = {"id", "title", "authors", "url", "published", "abstract", "extended",
                 "snapshot_scope", "source", "venue", "doi", "arxiv_id", "license"}
LIMITS = {"tokens": (1, 1000000), "requests": (1, 80), "seconds": (1, 900),
          "step_seconds": (1, 90), "words": (3000, 8000)}


def default_config() -> dict:
    return {"model": "nvidia/nemotron-3.5-super-vl:free", "tokens": 100000,
            "requests": 80, "seconds": 900, "step_seconds": 90, "words": 3000,
            "temperature": 0.7}


def validate_config(config: dict) -> dict:
    if not isinstance(config, dict) or set(config) != {*LIMITS, "model", "temperature"}:
        raise ValueError("Explicit allowlisted production configuration required")
    for key, (lo, hi) in LIMITS.items():
        if type(config[key]) is not int or not lo <= config[key] <= hi:
            raise ValueError("Invalid production limit: " + key)
    if type(config["temperature"]) not in (int, float) or not 0 <= config["temperature"] <= 2:
        raise ValueError("Finite temperature in 0..2 required")
    from core.model_policy import require_free_model
    require_free_model(config["model"])
    return copy.deepcopy(config)


def validate_sources(sources: list, sid: str) -> list:
    if not isinstance(sources, list) or not 1 <= len(sources) <= 64:
        raise ValueError("Live writing requires an explicit nonempty frozen source bank per case")
    from core import crew_metadata as META
    seen, out = set(), []
    for source in sources:
        if not isinstance(source, dict) or set(source) - SOURCE_FIELDS:
            raise ValueError("Unknown source fields; evaluator judgments cannot be writing sources")
        key = source.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key) or key in seen:
            raise ValueError("Invalid/duplicate frozen source ID")
        if key.replace("_", "-") == sid:
            raise ValueError("The original target paper cannot be a writer source")
        if source.get("snapshot_scope") not in ("official_abstract", "licensed_fulltext_excerpt", "licensed_fulltext"):
            raise ValueError("Source text scope must be explicitly declared")
        text = source.get("extended") or source.get("abstract")
        if not isinstance(text, str) or not text.strip() or len(text.encode("utf8")) > D.MAX_TEXT:
            raise ValueError("Bounded frozen source text required")
        if source["snapshot_scope"] != "official_abstract" and (not source.get("extended") or not source.get("license")):
            raise ValueError("Full-text scope requires frozen text and a declared license")
        META.normalize(source, required=True)
        seen.add(key)
        out.append(copy.deepcopy(source))
    if len(canonical(out)) > 8 * 1024 * 1024:
        raise ValueError("Frozen source bank exceeds 8 MiB")
    return out


def generation_identity(config: dict) -> dict:
    from benchmarks.labs.provenance import generation_identity as identity
    production = {"model": config["model"], "words": config["words"], "requests": config["requests"],
                  "max_tokens": config["tokens"], "step_seconds": config["step_seconds"],
                  "minutes": config["seconds"] / 60, "budget_mode": "eco"}
    base = identity(APP, Path(__file__), production)
    base["writing_harness"] = {p.name: D.file_hash(p) for p in sorted(Path(__file__).parent.glob("*.py"))}
    base["host"] = sys.platform
    return base


def write_json(path: Path, value: dict) -> None:
    from core.workspace import atomic_write
    atomic_write(path, canonical(value))


def diagnostics(document: str) -> dict:
    from core import crew_article as A
    heading_patterns = {"abstract": r"abstract", "introduction": r"introduction",
                        "related_work": r"related work|literature", "methods": r"method",
                        "results": r"results", "limitations": r"limitations",
                        "conclusion": r"conclusion", "references": r"references"}
    headings = [m[1] for m in re.finditer(r"(?m)^#{2,4}\s+([^\n]+)", document)]
    missing = [key for key, pattern in heading_patterns.items()
               if not any(re.search(pattern, h, re.I) for h in headings)]
    return {"words": A.word_count(document), "missing_sections": missing,
            "has_title": bool(re.search(r"(?m)^#\s+\S", document)),
            "duplicate_paragraphs": len(A.duplicate_paragraphs(document)),
            "language_issues": A.language_issues(document), "quality_score": None,
            "grounding": "unassessed", "measurement_fidelity": "unassessed_prose_log",
            "layout": "unassessed_markdown_only", "publication_ready": False,
            "scope": "Mechanical diagnostics only; neither length nor section presence establishes writing quality."}


def run_study(study_root: Path, output: Path, *, sources: dict, variant: str, config: dict,
              live: bool = False, cases: list | None = None, density: str = "sparse",
              repeat_id: int = 1, should_stop=None) -> dict:
    # Before credential imports, file access, output creation or job setup.
    if not live:
        raise PermissionError("Generation requires explicit --live authorization")
    if variant not in VARIANTS or density not in ("sparse", "dense"):
        raise ValueError("Unknown writing variant/density")
    if type(repeat_id) is not int or not 1 <= repeat_id <= 1000:
        raise ValueError("Explicit repeat ID in 1..1000 required")
    config = validate_config(config)
    study = D.load_study(study_root)
    known = {c["id"]: c for c in study["cases"]}
    selected = cases if cases is not None else list(known)
    if not selected or len(set(selected)) != len(selected) or set(selected) - known.keys():
        raise ValueError("Unknown/duplicate/empty case selection")
    if not isinstance(sources, dict) or set(sources) != set(selected):
        raise ValueError("Source-bank case IDs must exactly match the selected cases")
    banks = {sid: validate_sources(sources[sid], sid) for sid in selected}
    projections = {sid: D.writer_inputs(study_root, study, sid, density) for sid in selected}
    input_bindings = {sid: {"idea.md": sha(projections[sid]["idea"].encode("utf8")),
                            "experimental_log.md": sha(projections[sid]["experimental_log"].encode("utf8")),
                            "sources.json": sha(canonical({"sources": banks[sid]}))} for sid in selected}
    generation = generation_identity(config)
    output = Path(output).absolute()
    unlinked(output.parent, output.name)
    if output.exists():
        raise ValueError("New attempts require a fresh output directory; no overwrite/resume")
    from core import storage, budget as B
    from core.crew import Crew
    from core.run_budget import RunBudget
    key = storage.get_api_key()
    if not key:
        raise ValueError("Explicit live generation requires the configured OpenRouter key")
    stop = should_stop or (lambda: False)
    manifest = {"schema": 1, "study_sha256": study["sha256"], "split": study["split"],
                "upstream": study["upstream"], "case_ids": selected, "cases": {sid: {
                    "paper_id": known[sid]["paper_id"], "venue": known[sid]["venue"],
                    "inputs": input_bindings[sid]} for sid in selected},
                "variant": variant, "density": density, "repeat_id": repeat_id, "config": config,
                "generation": generation, "generation_sha256": sha(generation), "representation": "markdown",
                "source_policy": "fixed_supplied", "created_utc": datetime.now(timezone.utc).isoformat(),
                "adapter": "native_crew_legacy_attachments_v1",
                "scope": "Actual native writer; prose logs do not acquire approved-measurement status."}
    manifest["sha256"] = sha(manifest)
    output.mkdir(parents=True)
    write_json(output / "manifest.json", manifest)
    for sid in selected:
        base = unlinked(output, f"cases/{sid}")
        workspace = base / "workspace"
        workspace.mkdir(parents=True)
        files = {"idea.md": projections[sid]["idea"], "experimental_log.md": projections[sid]["experimental_log"]}
        for name, text in files.items():
            (workspace / name).write_bytes(text.encode("utf8"))
        write_json(base / "sources.json", {"sources": banks[sid]})
        inputs = copy.deepcopy(input_bindings[sid])
        deadline = time.monotonic() + config["seconds"]
        ledger = RunBudget(config["tokens"], config["requests"], deadline)
        started = time.monotonic()
        row = {"schema": 1, "case_id": sid, "manifest_sha256": manifest["sha256"],
               "inputs": inputs, "status": "running", "document": None,
               "production_usage": ledger.snapshot(), "elapsed_seconds": None,
               "human_quality": None, "independent_model_quality": None}
        row["sha256"] = sha(row)
        write_json(base / "receipt.json", row)
        # Every role used by the real writer has the same explicit model, per instance.
        roles = {role: [config["model"]] for role in B.ROLE_MODELS}
        crew = Crew(QUESTION, key, out_dir=base / "engine-run", workspace_base=workspace,
                    workspace_files=list(files), task_kind="research", run_experiments=False, allow_run=False,
                    article_quality=True, long_run=True, deep_report=variant == "labs", budget_mode="eco",
                    article_words=config["words"], max_requests=config["requests"],
                    power_step_timeout=config["step_seconds"], max_run_seconds=config["seconds"],
                    production_budget=ledger, role_models=roles, should_stop=stop)
        crew.generation_options = {"temperature": config["temperature"]}
        # Crew enables deep_report when long_run/article_quality is set. The
        # single-pass ablation must explicitly turn it back off after construction.
        crew.deep_report = variant == "labs"
        crew._run_deadline = deadline
        crew.paper_search = lambda *a, **k: ([], [])
        crew.paper_fulltext = lambda *a, **k: ""
        crew.frozen_corpus = True
        prior_save = crew._save_production_budget

        def persist():
            prior_save()
            pending = {**row, "production_usage": ledger.snapshot()}
            pending["sha256"] = sha({k: v for k, v in pending.items() if k != "sha256"})
            write_json(base / "receipt.json", pending)

        crew._save_production_budget = persist
        try:
            crew._prepare_workspace_inputs()
            crew.papers = copy.deepcopy(banks[sid])
            crew._write("01_papers.json", json.dumps(crew.papers, ensure_ascii=False))
            crew.proposal = projections[sid]["idea"]
            # No fake ran=True, numeric parser or proxy author is substituted.
            crew.results = {"ran": False, "metrics": {}}
            crew.stage8_report()
            row["status"] = "draft_written" if crew.report.strip() else "failed"
        except Exception as exc:
            row.update(status="interrupted" if stop() else "failed",
                       error=(type(exc).__name__ + ": " + str(exc)).replace(key, "[redacted]")[:500])
        document = crew.report or ""
        if document:
            raw = document.encode("utf8")
            (base / "manuscript.md").write_bytes(raw)
            row["document"] = {"path": "manuscript.md", "sha256": sha(raw), "format": "markdown"}
            row["diagnostics"] = diagnostics(document)
        row.update(production_usage=ledger.snapshot(), elapsed_seconds=round(time.monotonic() - started, 3),
                   actual_models=sorted(crew.models_used))
        row["sha256"] = sha({k: v for k, v in row.items() if k != "sha256"})
        write_json(base / "receipt.json", row)
        print(json.dumps({"case": sid, "status": row["status"]}), flush=True)
    return load_run(output)


def load_run(root: Path) -> dict:
    root = Path(root).absolute()
    manifest = json.loads(read_record(unlinked(root, "manifest.json")))
    if manifest.get("schema") != 1 or manifest.get("sha256") != sha({k: v for k, v in manifest.items() if k != "sha256"}):
        raise ValueError("Run manifest changed")
    validate_config(manifest["config"])
    if manifest["variant"] not in VARIANTS or manifest["density"] not in ("sparse", "dense"):
        raise ValueError("Unknown saved writing configuration")
    if manifest["generation_sha256"] != sha(manifest["generation"]):
        raise ValueError("Generation identity changed")
    ids = manifest["case_ids"]
    if not ids or len(set(ids)) != len(ids) or set(ids) != set(manifest["cases"]):
        raise ValueError("Saved selected cases changed")
    rows = {}
    for sid in ids:
        identifier(sid, "Case ID")
        case = manifest["cases"][sid]
        if (set(case) != {"paper_id", "venue", "inputs"} or D.case_id(case["paper_id"]) != sid
                or case["venue"] not in D.VENUES or not case["paper_id"].startswith(case["venue"] + "_")):
            raise ValueError("Saved paper identity changed")
        base = unlinked(root, "cases/" + sid)
        receipt = unlinked(base, "receipt.json")
        if not receipt.is_file():
            rows[sid] = None  # A selected but not started case stays in coverage.
            continue
        row = json.loads(read_record(receipt))
        if (row.get("sha256") != sha({k: v for k, v in row.items() if k != "sha256"})
                or row.get("manifest_sha256") != manifest["sha256"] or row.get("case_id") != sid
                or row.get("status") not in ("running", "draft_written", "failed", "interrupted")):
            raise ValueError("Attempt receipt changed")
        if set(row["inputs"]) != {"idea.md", "experimental_log.md", "sources.json"}:
            raise ValueError("Unexpected production input inventory")
        if row["inputs"] != case["inputs"]:
            raise ValueError("Attempt input projection changed from its frozen manifest")
        for name, h in row["inputs"].items():
            path = unlinked(base, "sources.json" if name == "sources.json" else "workspace/" + name)
            if sha(read_record(path)) != h:
                raise ValueError("Frozen production input/source bank changed")
        sources = json.loads(read_record(unlinked(base, "sources.json")))["sources"]
        validate_sources(sources, sid)
        from core.run_budget import RunBudget
        usage = row["production_usage"]
        RunBudget.restore(usage, deadline=None)
        if (usage["max_tokens"], usage["max_requests"]) != (manifest["config"]["tokens"], manifest["config"]["requests"]):
            raise ValueError("Saved budget caps changed")
        doc = row.get("document")
        if doc:
            if doc.get("path") != "manuscript.md" or doc.get("format") != "markdown":
                raise ValueError("Unexpected manuscript representation/path")
            raw = read_record(unlinked(base, doc["path"]))
            if sha(raw) != doc["sha256"]:
                raise ValueError("Assessed manuscript changed")
            if row.get("diagnostics") != diagnostics(raw.decode("utf8")):
                raise ValueError("Saved mechanical diagnostics changed")
        if row["status"] == "draft_written" and not doc:
            raise ValueError("A written draft requires its immutable document")
        rows[sid] = row
    return {"root": root, "manifest": manifest, "rows": rows}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="Explicitly download and verify the ~1.14 GB official archive")
    fetch.add_argument("--cache", type=Path, required=True)
    prepare = commands.add_parser("prepare", help="Offline allowlisted import; no models or human scores")
    prepare.add_argument("--cache", type=Path, required=True)
    prepare.add_argument("--output", type=Path, required=True)
    prepare.add_argument("--split", choices=("pilot", "heldout", "all"), default="pilot")
    prepare.add_argument("--seed", default="ailabs-writing-v1")
    prepare.add_argument("--pilot-per-venue", type=int, default=10)
    validate = commands.add_parser("validate")
    validate.add_argument("study", type=Path)
    run = commands.add_parser("run", help="Real native generation; requires explicit live authorization")
    run.add_argument("--study", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--sources", type=Path, required=True)
    run.add_argument("--variant", choices=VARIANTS, default="labs")
    run.add_argument("--density", choices=("sparse", "dense"), default="sparse")
    run.add_argument("--case", action="append")
    run.add_argument("--repeat-id", type=int, default=1)
    run.add_argument("--live", action="store_true")
    for name, default in default_config().items():
        run.add_argument("--" + name.replace("_", "-"), default=default, type=type(default))
    packet = commands.add_parser("packet", help="Freeze blinded, hash-bound paired manuscripts")
    packet.add_argument("left", type=Path)
    packet.add_argument("right", type=Path)
    packet.add_argument("--output", type=Path, required=True)
    packet.add_argument("--seed", default="ailabs-blind-v1")
    packet.add_argument("--case", action="append", help="Select a bounded review batch from the paired runs")
    review = commands.add_parser("review", help="Explicit named human review; never a model score")
    review.add_argument("packet", type=Path)
    review.add_argument("--pair", required=True)
    review.add_argument("--assessment", type=Path, required=True)
    review.add_argument("--journal", type=Path, required=True)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--decided-at", required=True)
    report = commands.add_parser("report", help="Offline human coverage and paper-cluster uncertainty")
    report.add_argument("packet", type=Path)
    report.add_argument("--journal", type=Path, required=True)
    report.add_argument("--output", type=Path, required=True)
    report.add_argument("--additional-packet", type=Path, action="append", help="Aggregate compatible batches/repeats with paper-level clustering")
    args = parser.parse_args(argv)
    exit_status = 0
    try:
        if args.command == "fetch":
            result = D.fetch_dataset(args.cache)
        elif args.command == "prepare":
            result = D.import_materials(args.cache, args.output, split=args.split, seed=args.seed,
                                        pilot_per_venue=args.pilot_per_venue)
            result = {"cases": len(result["cases"]), "split": result["split"], "study_sha256": result["sha256"], "human_quality": None}
        elif args.command == "validate":
            study = D.load_study(args.study)
            result = {"cases": len(study["cases"]), "study_sha256": study["sha256"], "quality_assessed": False}
        elif args.command == "run":
            if not args.live:
                raise PermissionError("Generation requires explicit --live authorization")
            config = {name: getattr(args, name) for name in default_config()}
            sources = json.loads(read_record(unlinked(args.sources.absolute().parent, args.sources.name)))
            state = run_study(args.study, args.output, sources=sources, variant=args.variant,
                              config=config, live=args.live, cases=args.case, density=args.density, repeat_id=args.repeat_id)
            result = {"selected": len(state["rows"]), "drafts_written": sum(bool(r and r["status"] == "draft_written") for r in state["rows"].values()), "human_quality": None}
            result["generation_failures_or_pending"] = result["selected"] - result["drafts_written"]
            exit_status = 1 if result["generation_failures_or_pending"] else 0
        else:
            from benchmarks.paper_writing import review as R
            if args.command == "packet":
                result = R.create_packet(args.left, args.right, args.output, seed=args.seed, cases=args.case)
            elif args.command == "review":
                assessment = json.loads(read_record(unlinked(args.assessment.absolute().parent, args.assessment.name)))
                result = R.submit_review(args.packet, args.journal, args.pair, assessment,
                                         reviewer=args.reviewer, decided_at=args.decided_at)
            else:
                result = R.write_report(args.packet, args.journal, args.output, additional_packets=args.additional_packet)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return exit_status
    except (ValueError, PermissionError, OSError, KeyError, TypeError) as exc:
        print(type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    from core.profile_lock import run_cli_with_lock
    _read_only = not (len(sys.argv) > 1 and sys.argv[1] == "run")
    raise SystemExit(run_cli_with_lock(main, read_only=_read_only))
