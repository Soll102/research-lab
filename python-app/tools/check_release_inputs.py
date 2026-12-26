"""Fail closed when a clean checkout cannot package the required application."""
import sys

# sys is builtin. Refuse ordinary script startup before importing any module
# that a tools/cwd neighbor could shadow, including __future__ or argparse.
if not sys.flags.isolated or not sys.flags.safe_path:
    print("Release helper requires isolated startup: python -I -B tools/check_release_inputs.py", file=sys.stderr)
    raise SystemExit(2)

import argparse
import ast
from importlib import machinery
import os
from pathlib import Path


# Maintained release roster, not a glob of files that happen to remain on disk.
# Includes the entry import closure, every startup page and their first-party
# dependencies. New core source is inventoried too; removals need contract review.
REQUIRED_CORE_MODULES = tuple("""
__init__ _reviewed_experiment_inputs _sealed_experiment_inputs agent_pilot agent_pilot_ui atomic_io bench_data bench_ui bookmark_library bounded_agent budget chat config content_safety credentials crew
crew_analysis crew_article crew_article_review crew_autonomous crew_bench
crew_citation_validation crew_citations crew_claim_batch crew_claims crew_code_review crew_context
crew_deep crew_editorial crew_ensemble crew_entailment crew_evidence crew_gap crew_graph crew_imported_citations
crew_inventory crew_latex crew_lessons crew_literature crew_manuscript crew_metadata
crew_polish crew_protocol crew_qc crew_reasoning crew_refinement crew_repair
crew_report_contract crew_research crew_rerank crew_results crew_revision crew_search
crew_state crew_stats crew_task_validation crew_taxonomy crew_tools crew_usage
crew_verifier crew_web crew_web_tools discovery_ui draft_formats experiment_batch experiment_batch_ui
backup experiment_profiles experiment_settings experiment_ui feed_http fixed_regression_handoff free_model_pool_ui
draft_science idea_search idea_search_ui isolated_jobs labs_presenter labs_ui study_ui study_statistics loading_skeleton local_cache
manuscript_contract manuscript_reviewer material_review md model_catalog model_gateway model_health model_policy
news_feeds news_social news_social_ui orchestra_broker
orchestra_jobs orchestra_ui passage_assistance pilot_evidence profile_lock project_results project_signoff providers research_authoring_ui run_spec
research_documents research_engines research_export research_figures research_import
privacy_retention privacy_retention_ui send_preview send_preview_ui sharing_store
research_materials_ui research_project research_projects_ui research_quality_data research_quality_ui
research_resources research_results research_reviews research_sharing research_studio_ui research_workspace run_budget run_coordinator run_finalize run_history
review_checks run_presentation run_record run_summary runs_presenter
sandbox sandbox_experiments sandbox_files selective_rerun
services skills stats_engine storage studio_requests studio_tasks_ui token_hud ui_design ui_icons ui_main venue_profiles version_exports workers
llm_router workflow_engine workflow_import workflow_runtime workflow_search workflow_store workflow_v1 workflow_v1_ui workspace workspace_branch workspace_ui writing_assistant
""".split())
# Exact OCI maintenance resources; never copy the worker tree wholesale.
EXPERIMENT_WORKER_FILES = (
    "tools/experiment_worker/Dockerfile",
    "tools/experiment_worker/runner.py",
    "tools/experiment_worker/ml_cpu/.dockerignore",
    "tools/experiment_worker/ml_cpu/Dockerfile",
    "tools/experiment_worker/ml_cpu/prepare.py",
    "tools/experiment_worker/ml_cpu/requirements.lock",
    "tools/experiment_worker/ml_cpu/wheel-manifest.json",
)
EXPERIMENT_RECIPE = "assets/experiments/csv_regression_v1.py"
EXACT_EXPERIMENT_DATA = (*EXPERIMENT_WORKER_FILES, EXPERIMENT_RECIPE)

REQUIRED_RELEASE_INPUTS = (
    "app.py",
    "app.ico",
    "build_exe.ps1",
    *(f"core/{name}.py" for name in REQUIRED_CORE_MODULES),
    "core/theme.qss",
    "assets/sources.json",
    "assets/fonts/Inter.ttf", "assets/fonts/Inter-OFL.txt",
    "assets/fonts/Montserrat.ttf", "assets/fonts/Montserrat-OFL.txt",
    "assets/fonts/OpenSans.ttf", "assets/fonts/OpenSans-OFL.txt",
    "assets/fonts/IBMPlexMono-Regular.ttf", "assets/fonts/IBM-Plex-OFL.txt",
    "assets/icons/check.svg", "assets/icons/check-inverse.svg", "assets/icons/flask-conical.svg",
    "tools/orchestra_worker/runner.py",
    "tools/orchestra_worker/adapter.py",
    "tools/research_worker/runner.py",
    *EXACT_EXPERIMENT_DATA,
    "requirements.txt",
    "requirements-win-build.in",
    "requirements-win.lock.txt",
    "requirements-win-test.in",
    "requirements-win-test.lock.txt",
    "tools/check_release_inputs.py",
    "tools/write_build_manifest.py",
)

# These trees are not searched recursively for imports or contents. A fixed
# initializer metadata probe rejects turning one into a regular Python package.
EXCLUDED_ROOT_TREES = {
    "data", "storage", "dist", "build", "output", "venv", "tests", "benchmarks",
    "experiments", "skills", "__pycache__",
}


def import_suffixes() -> tuple[str, ...]:
    # Consult this interpreter's ABI suffixes rather than hard-code cp311/x64.
    return tuple(dict.fromkeys(suffix.lower() for suffix in (
        *machinery.SOURCE_SUFFIXES, *machinery.BYTECODE_SUFFIXES,
        *machinery.EXTENSION_SUFFIXES, ".pyw", ".pyo", ".pyd", ".so",
    )))


def native_or_bytecode(name: str) -> bool:
    return name.lower().endswith(tuple(suffix.lower() for suffix in (
        *machinery.BYTECODE_SUFFIXES, *machinery.EXTENSION_SUFFIXES,
        ".pyo", ".pyd", ".so",
    )))


def _no_link(path: Path):
    if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
        raise RuntimeError("Linked release import input: " + str(path))


def validate_import_surface(root: Path) -> None:
    """Reject import shadows using names/metadata only, before source reads.

    Only app.py is a root source module. Core, reviewed resources and the
    declared tools/worker namespaces have separately bounded inventories. Other
    root directories are either known nonrelease trees or explicit blockers,
    including unexpected namespace packages. Never read their contents.
    """
    root = Path(root)
    _no_link(root)
    scopes = (
        (root, {"app.py"}, {"core", "assets", "tools"}, EXCLUDED_ROOT_TREES),
        (root / "tools", {"check_release_inputs.py", "write_build_manifest.py"},
         {"orchestra_worker", "research_worker", "experiment_worker"}, {"__pycache__"}),
    )
    for directory, modules, namespaces, excluded in scopes:
        _no_link(directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name.lower()
                path = directory / entry.name
                # Dotenv/hidden environment trees cannot be top-level module
                # names. Do not probe or descend into them.
                if name.startswith(".") and not name.endswith(import_suffixes()):
                    continue
                _no_link(path)
                if entry.is_dir(follow_symlinks=False):
                    if name in namespaces:
                        continue
                    if name in excluded:
                        for suffix in import_suffixes():
                            candidate = path / ("__init__" + suffix)
                            if candidate.is_symlink() or candidate.exists():
                                raise RuntimeError("Excluded tree contains an importable package: "
                                                   + candidate.relative_to(root).as_posix())
                        continue
                    raise RuntimeError("Unexpected release import directory: " + path.relative_to(root).as_posix())
                if name.endswith(import_suffixes()) and name not in modules:
                    raise RuntimeError("Unexpected importable release input: " + path.relative_to(root).as_posix())


def validate_exact_experiment_surface(root: Path) -> None:
    """Do not walk cache, wheelhouse, examples, user files, or unknown namespaces."""
    known = {
        "tools/experiment_worker": ({"Dockerfile", "runner.py"}, {"ml_cpu", "examples", "__pycache__"}),
        "tools/experiment_worker/ml_cpu": (
            {Path(name).name for name in EXPERIMENT_WORKER_FILES if "/ml_cpu/" in name} | {"README.md"},
            {"__pycache__"}),
        "assets/experiments": ({Path(EXPERIMENT_RECIPE).name}, {"__pycache__"}),
    }
    for scope, (files, directories) in known.items():
        directory = root / scope
        for component in (*reversed(directory.parents), directory):
            if component.is_relative_to(root):
                _no_link(component)
        with os.scandir(directory) as entries:
            for entry in entries:
                path = directory / entry.name
                _no_link(path)
                if entry.is_file(follow_symlinks=False) and entry.name in files:
                    continue
                if entry.is_dir(follow_symlinks=False) and entry.name in directories:
                    if entry.name != "ml_cpu":
                        for suffix in import_suffixes():
                            initializer = path / ("__init__" + suffix)
                            if initializer.exists() or initializer.is_symlink():
                                raise RuntimeError("Excluded experiment tree contains an importable package: "
                                                   + initializer.relative_to(root).as_posix())
                    continue
                raise RuntimeError("Unexpected experiment release input: " + path.relative_to(root).as_posix())


def _absolute_import(name: str, package: str, level: int = 0) -> str:
    if not level:
        return name
    parts = package.split(".") if package else []
    if level > len(parts):
        raise RuntimeError("Release source has an unresolved relative import")
    return ".".join(parts[:len(parts) - level + 1] + ([name] if name else []))


def validate_dependency_source(root: Path, path: Path, data: bytes) -> None:
    """Validate code syntax, never look up/read dependencies in excluded trees.

    Static imports and literal import_module/__import__ calls cannot name a
    nonrelease prefix. Computed import targets and arbitrary file loaders need
    an explicit future dependency contract and currently fail closed.
    """
    relative = path.relative_to(root)
    package = ".".join(relative.parts[:-1])
    try:
        tree = ast.parse(data, filename=str(relative))
        # Parsing alone accepts invalid module scopes/future declarations. Check
        # compilation too, without executing code or inheriting helper futures.
        compile(tree, str(relative), "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as exc:
        raise RuntimeError("Invalid release Python source: " + relative.as_posix()) from exc
    # Keep module, callable and loader identities in one monotone binding map.
    # Rebinding/branches retain possible identities instead of clearing a
    # dangerous one. This is simple-name alias analysis, not Python execution.
    bindings = {"importlib": {"importlib_module"}, "builtins": {"builtins_module"},
                "__import__": {"builtin"}}
    loader_names = {"spec_from_file_location", "spec_from_loader", "SourceFileLoader",
                    "SourcelessFileLoader", "ExtensionFileLoader"}

    def bind(name, identities):
        prior = bindings.setdefault(name, set())
        changed = bool(identities - prior)
        prior.update(identities)
        return changed

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in {"importlib", "importlib.util", "importlib.machinery"}:
                    identity = (alias.name.rsplit(".", 1)[-1] + "_module"
                                if "." in alias.name and alias.asname else "importlib_module")
                    bind(alias.asname or "importlib", {identity})
                if alias.name == "builtins":
                    bind(alias.asname or alias.name, {"builtins_module"})
        elif isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                if node.module == "importlib" and alias.name == "import_module":
                    bind(alias.asname or alias.name, {"module"})
                if node.module == "importlib" and alias.name in {"util", "machinery"}:
                    bind(alias.asname or alias.name, {alias.name + "_module"})
                if node.module == "builtins" and alias.name == "__import__":
                    bind(alias.asname or alias.name, {"builtin"})
                if node.module in {"importlib.util", "importlib.machinery"} and alias.name in loader_names:
                    bind(alias.asname or alias.name, {"file_loader"})

    def reject_dependency(name, node):
        prefix = name.split(".", 1)[0].lower()
        if prefix in EXCLUDED_ROOT_TREES or prefix.startswith(".env"):
            raise RuntimeError(f"Excluded release dependency {name!r} in {relative.as_posix()}:{node.lineno}")

    def literal(node, label):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            raise RuntimeError(f"Unbound dynamic {label} in {relative.as_posix()}:{node.lineno}; "
                               "an explicit dependency contract is required")
        return node.value

    def attribute_kinds(owners, attribute):
        result = set()
        if "importlib_module" in owners:
            if attribute == "import_module":
                result.add("module")
            elif attribute in {"util", "machinery"}:
                result.add(attribute + "_module")
        if "builtins_module" in owners and attribute == "__import__":
            result.add("builtin")
        if owners & {"util_module", "machinery_module"} and attribute in loader_names:
            result.add("file_loader")
        return result

    def binding_kinds(value):
        if isinstance(value, ast.Name):
            return bindings.get(value.id, set())
        if isinstance(value, ast.Attribute):
            return attribute_kinds(binding_kinds(value.value), value.attr)
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.func.id == "getattr" and value.args):
            owners = binding_kinds(value.args[0])
            if owners & {"importlib_module", "builtins_module", "util_module", "machinery_module"}:
                attribute = literal(value.args[1], "import attribute") if len(value.args) > 1 else ""
                return attribute_kinds(owners, attribute)
        return set()

    # A simple alias must not hide a dependency just because the function name
    # changed. Resolve chains without importing or executing source.
    assignments = [node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))]
    changed = True
    while changed:
        changed = False
        for node in assignments:
            identities = binding_kinds(node.value)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if identities:
                for target in targets:
                    if isinstance(target, ast.Name):
                        changed = bind(target.id, identities) or changed
                    else:
                        raise RuntimeError(f"Unbound import alias in {relative.as_posix()}:{node.lineno}; "
                                           "an explicit dependency contract is required")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                reject_dependency(alias.name, node)
        elif isinstance(node, ast.ImportFrom):
            absolute = _absolute_import(node.module or "", package, node.level)
            reject_dependency(absolute, node)
            for alias in node.names:
                reject_dependency(absolute + "." + alias.name, node)
        elif isinstance(node, ast.Call):
            function = node.func
            identities = binding_kinds(function)
            if ("file_loader" in identities
                    or isinstance(function, ast.Attribute) and function.attr in loader_names):
                raise RuntimeError(f"Unbound file import in {relative.as_posix()}:{node.lineno}; "
                                   "an explicit dependency contract is required")
            for kind in identities & {"module", "builtin"}:
                target = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "name"), node)
                name = literal(target, "import")
                if kind == "module" and name.startswith("."):
                    parent = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "package"), node)
                    level = len(name) - len(name.lstrip("."))
                    name = _absolute_import(name.lstrip("."), literal(parent, "import package"), level)
                elif kind == "builtin":
                    level_node = node.args[4] if len(node.args) > 4 else next((k.value for k in node.keywords if k.arg == "level"), None)
                    if level_node is not None:
                        if not isinstance(level_node, ast.Constant) or type(level_node.value) is not int:
                            raise RuntimeError("Unbound dynamic import level in " + relative.as_posix())
                        name = _absolute_import(name, package, level_node.value)
                reject_dependency(name, node)


def validate_release_dependencies(root: Path) -> None:
    """Pre-install source check, limited to the declared Python code trees."""
    sources = [root / "app.py", root / "tools/check_release_inputs.py", root / "tools/write_build_manifest.py",
               *(root / path for path in EXACT_EXPERIMENT_DATA if path.endswith(".py"))]

    def visit(directory):
        _no_link(directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name.lower()
                if name == "__pycache__":
                    # The packager now receives exact source files, never cache trees.
                    cache = directory / entry.name
                    _no_link(cache)
                    if entry.is_dir(follow_symlinks=False):
                        continue
                if (name in EXCLUDED_ROOT_TREES or name.startswith((".env", ".venv"))
                        or name == "store.json"):
                    raise RuntimeError("Forbidden entry in release source tree: " + str(directory / entry.name))
                path = directory / entry.name
                _no_link(path)
                if entry.is_dir(follow_symlinks=False):
                    visit(path)
                elif path.suffix.lower() == ".py":
                    sources.append(path)
                elif native_or_bytecode(path.name):
                    raise RuntimeError("Unsupported executable release input: " + str(path))

    for tree in ("core", "tools/orchestra_worker", "tools/research_worker"):
        visit(root / tree)
    for path in sources:
        validate_dependency_source(root, path, path.read_bytes())


def require_release_inputs(root: Path) -> None:
    missing = missing_release_inputs(root)
    if missing:
        raise RuntimeError("required inputs are absent from this checkout: " + ", ".join(missing))
    validate_import_surface(root)
    validate_exact_experiment_surface(root)


def missing_release_inputs(root: Path) -> list[str]:
    base = Path(root)
    return [relative for relative in REQUIRED_RELEASE_INPUTS
            if not (base / relative).is_file()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    try:
        require_release_inputs(args.root)
        validate_release_dependencies(args.root.absolute())
    except (OSError, RuntimeError) as exc:
        print("Release packaging blocked: " + str(exc), file=sys.stderr)
        return 2
    print("Release packaging inputs are present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
