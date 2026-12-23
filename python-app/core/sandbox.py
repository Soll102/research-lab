"""Experiment preflight and execution routing.

AI-generated jobs (require_isolation=True) require an approved pinned OCI image
and exact per-job user approval. There is no WSL/subprocess fallback in that path.
The legacy tiers below remain ONLY for explicit trusted developer use; a WSL
network namespace and an AST scan are not a host-filesystem security boundary.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

# ============================ AST scan ============================

# Imports that are network or process-spawning → banned outright.
_BLOCKED_IMPORTS = {
    "socket", "urllib", "http", "requests", "httpx", "aiohttp", "trio",
    "ftplib", "smtplib", "telnetlib", "xmlrpc", "paramiko", "fabric",
    "subprocess", "multiprocessing", "concurrent", "ctypes", "cffi",
    "pty", "tty", "termios", "fcntl", "resource",
}
# Dangerous calls even when the import slipped through (e.g. `from os import system`).
_BLOCKED_CALLS = {
    "system", "popen", "execv", "execve", "execl", "execlp", "execvp", "execvpe",
    "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp",
    "spawnvpe", "fork", "forkpty", "kill", "killpg",
}

# Pip packages installed in the WSL sandbox (wsl_setup_commands). Every third-party
# import OUTSIDE this list is blocked — because the sandbox cuts the network, pip install
# at runtime is impossible, and a strange import certainly dies with ModuleNotFoundError (seen for real:
# code `import pandas` while setup has not installed pandas yet).
WSL_PKGS = ("numpy", "scikit-learn", "matplotlib", "pandas")
# Corresponding import names (including the dependencies of the packages above — fail-closed: better
# to wrongly block a name than to let an import through that cannot run).
THIRD_PARTY_OK = frozenset({
    "numpy", "scipy", "sklearn", "pandas", "matplotlib", "pylab",
    "joblib", "threadpoolctl", "PIL", "pillow", "dateutil", "pytz",
    "cycler", "kiwisolver", "pyparsing", "packaging", "fonttools",
    "contourpy", "six",
})
CODE_IMPORTS_HINT = ("import only: the Python standard library + "
                     + ", ".join(sorted({"numpy", "scipy", "sklearn",
                                          "pandas", "matplotlib"})))
CODE_SOURCE_REUSE_HINT = (
    "Attached Python files are reference source text, not installed modules. "
    "When reference reuse is authorized, copy the needed functions and constants "
    "into this single standalone program, preserving their computation and attribution. "
    "If a complete compatible reference program is supplied, preserve its implementation "
    "rather than redesigning its algorithm or changing validated control behavior. "
    "Do not import attached modules such as reference_experiment, modify sys.path, "
    "or load/execute their source with importlib, runpy, exec or compile. "
    "Read the original frozen datasets at runtime and compute all measurements; "
    "reference code or expected targets never substitute for measured outputs."
)
def _is_dangerous_path(s: str) -> bool:
    """Absolute path (Windows `C:\\...`, Unix `/...`) or containing `..`."""
    t = (s or "").replace("\\\\", "/")
    return t.startswith("/") or bool(re.match(r"^[a-zA-Z]:/", t)) or ".." in t.split("/")


def scan_code(code: str, third_party: set[str] | frozenset | None = None) -> list[str]:
    """Scan code, return a list of violations `line: description`. Empty = clean.

    It is not a security boundary. It flags common unsafe patterns (urllib downloading
    datasets, os.system running shell commands, open('/mnt/c/...')), and forces every tier — even
    the strongest — through the same gate.

    `third_party`: the set of third-party import names VERIFIED present in the sandbox
    (from wsl_verify_command). None → use the static THIRD_PARTY_OK (equivalent to the
    standard installed set). Passing a verified set makes the scanner fail-closed to reality:
    if setup is missing a package, code importing it is blocked immediately instead of
    burning one run to find out.
    """
    findings: list[str] = []
    try:
        tree = ast.parse(code or "")
    except SyntaxError as e:
        return [f"line {e.lineno or '?'}: Python syntax error ({e.msg})"]
    allowed_3p = THIRD_PARTY_OK if third_party is None else set(third_party)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                root = (a.name or "").split(".")[0]
                if root in _BLOCKED_IMPORTS:
                    findings.append(f"line {node.lineno}: import `{a.name}` is forbidden")
                elif root and root not in sys.stdlib_module_names \
                        and root not in allowed_3p:
                    findings.append(
                        f"line {node.lineno}: `{a.name}` is not installed in the sandbox "
                        f"— the import will die with ModuleNotFoundError")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _BLOCKED_IMPORTS:
                findings.append(f"line {node.lineno}: from `{node.module}` import is forbidden")
            elif root and root not in sys.stdlib_module_names \
                    and root not in allowed_3p:
                findings.append(
                    f"line {node.lineno}: `{node.module}` is not installed in the sandbox")
            for a in node.names:
                if a.name in _BLOCKED_CALLS:
                    findings.append(f"line {node.lineno}: `{a.name}` is forbidden (spawns processes)")
        elif isinstance(node, ast.Call):
            f = node.func
            name = ""
            if isinstance(f, ast.Name):
                name = f.id
            elif isinstance(f, ast.Attribute):
                name = f.attr
            if name in _BLOCKED_CALLS:
                findings.append(f"line {node.lineno}: calling `{name}()` is forbidden")
            if name == "__import__":
                # dynamic import dodges every static scan (__import__('so'+'cket'));
                # experiment code never needs it, so ban it outright for simplicity
                findings.append(f"line {node.lineno}: dynamic `__import__` is forbidden")
            if name in ("eval", "exec", "compile"):
                findings.append(f"line {node.lineno}: `{name}` is forbidden (dynamic execution)")
            if name in ("open", "Path", "mkdir", "makedirs", "remove", "unlink",
                        "rmdir", "listdir", "scandir", "walk", "glob", "chdir",
                        "loadtxt", "genfromtxt", "load", "save", "savetxt",
                        "read_csv", "to_csv", "read_parquet"):
                for arg in node.args[:2]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) \
                            and _is_dangerous_path(arg.value):
                        findings.append(
                            f"line {node.lineno}: absolute path/`..` forbidden "
                            f"in `{name}()` — only relative files inside the run directory are allowed")
    # drop duplicates, keep order
    seen, out = set(), []
    for f in findings:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


# ============================ backend ============================

@dataclass
class SandboxResult:
    ok: bool                    # finished running, exit 0
    backend: str                # "wsl" | "docker" | "subprocess" | "blocked"
    exit: int = -1
    seconds: float = 0.0
    stdout: str = ""
    timed_out: bool = False
    blocked: list = field(default_factory=list)   # scan violations (if blocked)
    note: str = ""


def _run_cmd(cmd: list[str], timeout: float, cwd: str | None = None,
             env: dict | None = None) -> tuple[int, str, bool]:
    """Run 1 command, return (exit, merged output, whether it timed out).

    `cwd`: the working directory — experiment scripts write relative files (result.json...)
    that must land in the dedicated run directory, not the app's directory.
    `env`: minimal environment (None = inherit). The subprocess tier uses a trimmed env
    so TEMP/HOME do not point somewhere random.
    """
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, cwd=cwd, env=env)
        return p.returncode, (p.stdout or "") + (p.stderr or ""), False
    except subprocess.TimeoutExpired as e:
        out = e.stdout if isinstance(e.stdout, str) else ""
        out += f"\n[TIMEOUT after {timeout:.0f}s — the process has been stopped]"
        return -9, out, True
    except Exception as e:  # noqa: BLE001
        return -1, f"[LAUNCH ERROR] {e}", False


def detect_backends(run=None, which=None) -> list[str]:
    """The backends usable on this machine, strongest first.

    `run`/`which` are injection points for tests (real ones by default). Priority
    order: docker (best isolation, has resource limits) → wsl (cuts network +
    drops privileges) → subprocess (always available, weakest).
    """
    run = run or (lambda cmd, timeout: _run_cmd(cmd, timeout))
    which = which or shutil.which
    out: list[str] = []
    if which("docker"):
        try:
            code, _, _ = run(["docker", "info"], 15)
            if code == 0:
                out.append("docker")
        except Exception:
            pass
    if which("wsl"):
        try:
            code, txt, _ = run(["wsl", "--list", "--quiet"], 20)
            if code == 0 and txt.strip():
                out.append("wsl")
        except Exception:
            pass
    out.append("subprocess")
    return out


def win_to_wsl(path: str) -> str:
    """`C:\\Users\\x\\f.py` -> `/mnt/c/Users/x/f.py`."""
    m = re.match(r"^([a-zA-Z]):[\\/](.*)$", (path or "").replace("\\", "/"))
    if not m:
        raise ValueError(f"cannot convert to a WSL path: {path!r}")
    return f"/mnt/{m.group(1).lower()}/{m.group(2)}"


WSL_USER = "crewjail"     # dedicated user in WSL, created once via "Prepare sandbox"
WSL_HOME = f"/home/{WSL_USER}"
WSL_VENV = f"{WSL_HOME}/venv"
WSL_PYTHON = f"{WSL_VENV}/bin/python"


def wsl_setup_commands(python_pkgs: tuple[str, ...] = WSL_PKGS) -> list[list[str]]:
    """Commands to prepare the WSL sandbox (run once, needs network inside WSL).

    1. create the dedicated user `crewjail` (no sudo, locked password, home 700),
    2. create a dedicated venv (`python3 -m venv`) — MANDATORY because Ubuntu blocks pip install
       into the system Python (PEP 668, the "externally-managed-environment" error — this
       is exactly why the old setup "succeeded falsely": the user was created but pip failed;
       numpy was present but sklearn/pandas/matplotlib were not),
    3. install exactly the packages in WSL_PKGS into the venv using the venv's pip.
    Returns the command list for the UI to show before running — not run behind the scenes.
    """
    pkgs = " ".join(python_pkgs)
    return [
        ["wsl", "-u", "root", "useradd", "-m", "-s", "/bin/bash", WSL_USER],
        ["wsl", "-u", "root", "passwd", "-l", WSL_USER],
        ["wsl", "-u", "root", "chmod", "700", WSL_HOME],
        ["wsl", "-u", "root", "python3", "-m", "venv", WSL_VENV],
        ["wsl", "-u", "root", f"{WSL_VENV}/bin/pip", "install", "--quiet",
         *pkgs.split()],
        ["wsl", "-u", "root", "chown", "-R",
         f"{WSL_USER}:{WSL_USER}", WSL_HOME],
        ["wsl", "-u", "root", "chmod", "700", WSL_HOME],
    ]


VERIFY_PKGS = ("numpy", "scipy", "sklearn", "pandas", "matplotlib")


def wsl_verify_command() -> list[str]:
    """Verification command: whether the venv python can import each package, printing JSON.

    Run after setup (and any time you want to check). The output is JSON
    {"numpy": "2.3.5", "pandas": null, ...} — null means missing.
    """
    lines = ["import json, importlib",
             "wanted = %s" % list(VERIFY_PKGS),
             "out = {}",
             "for m in wanted:",
             "    try:",
             "        mod = importlib.import_module(m)",
             "        out[m] = str(getattr(mod, '__version__', '?'))",
             "    except Exception:",
             "        out[m] = None",
             "print(json.dumps(out))"]
    return ["wsl", "-u", "root", WSL_PYTHON, "-c", "\n".join(lines)]


def parse_verify_output(text: str) -> dict:
    """Read JSON from the output of wsl_verify_command. Error → {} (treat as unknown)."""
    try:
        for line in (text or "").splitlines():
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                d = json.loads(line)
                if isinstance(d, dict):
                    return {str(k): v for k, v in d.items()}
    except Exception:
        pass
    return {}


def build_wsl_command(script_wsl: str, work_wsl: str, uid: int, gid: int,
                      timeout_s: int) -> list[str]:
    """Build the command to run a script inside WSL: cut network (unshare -n) → drop
    privileges (setpriv) → timeout → python. Mandatory order: unshare needs privileges so it
    must come BEFORE setpriv; setpriv does not need a shell so a nologin user still works.
    MPLBACKEND=Agg lets matplotlib draw without a display.
    Runs the venv python (which has the ML packages) not the system python3.

    MPLCONFIGDIR/HOME are set explicitly: the chain starts as root, so without them
    matplotlib inherits HOME=/root and, after setpriv drops to crewjail, it cannot
    write its font cache — it then prints a warning on EVERY run and rebuilds the
    cache in /tmp each time (slower import). Pointing the cache at a stable,
    jail-writable dir removes both.
    """
    inner = (f"cd {work_wsl} && HOME={WSL_HOME} "
             f"MPLCONFIGDIR=/tmp/mplcache-{uid} MPLBACKEND=Agg "
             f"exec timeout {int(timeout_s)} "
             f"{WSL_PYTHON} {script_wsl} > stdout.txt 2>&1")
    return ["wsl", "-u", "root", "unshare", "-n", "setpriv",
            f"--reuid={uid}", f"--regid={gid}", "--clear-groups",
            "bash", "-c", inner]


def _wsl_uid(run) -> tuple[int, int] | None:
    """UID/GID of the jail user; None if the sandbox is not prepared yet."""
    code, out, _ = run(["wsl", "-u", "root", "id", "-u", WSL_USER], 20)
    if code != 0:
        return None
    try:
        uid = int(out.strip().split()[0])
    except Exception:
        return None
    code2, out2, _ = run(["wsl", "-u", "root", "id", "-g", WSL_USER], 20)
    try:
        gid = int(out2.strip().split()[0]) if code2 == 0 else uid
    except Exception:
        gid = uid
    return uid, gid


def run(code: str, workdir: str | Path, timeout_s: int = 120,
        backend: str = "auto", run=None, third_party=None, require_isolation: bool = False,
        isolated_job_root: str | Path | None = None, approval_sha256: str | None = None) -> SandboxResult:
    """Run code in the sandbox. `backend`: auto/wsl/docker/subprocess.

    Common flow for every tier: scan first (violation → blocked, do NOT run) → run →
    collect output. The WSL/Docker tiers need preparation first (the "Prepare sandbox" button /
    docker image); if not prepared, return a clear error instead of silently falling
    back to a weaker tier — a silent downgrade is how safety is lost.

    `third_party`: the set of verified third-party imports (from the setup verify step).
    None → use the static THIRD_PARTY_OK.
    """
    t0 = time.time()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    bad = scan_code(code, third_party)
    if bad:
        return SandboxResult(ok=False, backend="blocked", seconds=round(time.time() - t0, 2),
                             blocked=bad, note=f"blocked {len(bad)} dangerous patterns, not run")
    if require_isolation:
        # Approval is supplied by a trusted UI after showing this exact code/data.
        # The existing workflow does not auto-approve generated repairs.
        if isolated_job_root is None or not approval_sha256:
            return SandboxResult(ok=False,backend="blocked",note=
                "Isolated experiment not prepared/approved. Prepare a pinned container job and approve its exact fingerprint; WSL network-only isolation is insufficient.")
        try:
            from .sandbox_experiments import run_prepared
            from .research_project import unlinked
            root=Path(isolated_job_root).absolute()
            if unlinked(root,'inputs/experiment.py').read_bytes()!=code.encode('utf8'):
                raise ValueError('Approved code differs from the requested experiment')
            result=run_prepared(root,approval_sha256=approval_sha256)
            output=unlinked(root,'outputs/stdout.txt')
            stdout=output.read_text(encoding='utf8',errors='replace')[-20000:] if output.is_file() else ''
            return SandboxResult(ok=result['status']=='completed',backend='container',
                exit=result.get('returncode') if type(result.get('returncode')) is int else -1,
                seconds=round(time.time()-t0,2),stdout=stdout,timed_out=result['status']=='timeout',
                note=(result.get('error') or result.get('runtime',{}).get('error') or '')+
                     ' Verified artifacts: '+str(root/'outputs'))
        except (OSError,ValueError,TypeError,PermissionError) as exc:
            return SandboxResult(ok=False,backend='blocked',note='Isolated experiment refused: '+str(exc))
    run = run or (lambda cmd, timeout: _run_cmd(cmd, timeout))
    want = (backend or "auto").lower()
    avail = detect_backends(run)
    if want == "auto":
        want = avail[0]
    elif want not in avail:
        if want in ("wsl", "docker"):
            return SandboxResult(
                ok=False, backend=want, seconds=round(time.time() - t0, 2),
                note=f"backend '{want}' is not ready on this machine "
                     f"(available: {', '.join(avail)}). Click 'Prepare sandbox' "
                     f"or choose another backend.")
        want = "subprocess"
    if want == "wsl":
        return _run_wsl(code, workdir, timeout_s, run, t0)
    if want == "docker":
        return _run_docker(code, workdir, timeout_s, run, t0)
    if require_isolation:
        return SandboxResult(ok=False, backend="blocked", note="Generated research code requires a prepared WSL/Docker backend; subprocess cannot isolate host files or network.")
    return _run_subprocess(code, workdir, timeout_s, t0)


def _run_subprocess(code: str, workdir: Path, timeout_s: int, t0: float) -> SandboxResult:
    """The weakest tier: an isolated child process. Cannot block network/system files —
    it is only the final net; the scan above is what really keeps this tier safe."""
    script = workdir / "experiment.py"
    script.write_text(code, encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
           "PYTHONIOENCODING": "utf-8", "TEMP": str(workdir), "TMP": str(workdir),
           "MPLBACKEND": "Agg", "PYTHONHASHSEED": "0", "HOME": str(workdir)}
    code_exit, out, timed_out = _run_cmd([sys.executable, "-I", str(script)],
                                         timeout_s, cwd=str(workdir), env=env)
    # _run_cmd runs in the app's current cwd; the script handles relative paths itself.
    # (the app's cwd is left unchanged so the UI is unaffected.)
    return SandboxResult(ok=(code_exit == 0), backend="subprocess", exit=code_exit,
                         seconds=round(time.time() - t0, 2), stdout=out[-20000:],
                         timed_out=timed_out,
                         note="subprocess tier: does not block network/system files")


def _run_wsl(code: str, workdir: Path, timeout_s: int, run, t0: float) -> SandboxResult:
    ids = _wsl_uid(run)
    if ids is None:
        return SandboxResult(
            ok=False, backend="wsl", seconds=round(time.time() - t0, 2),
            note=f"WSL sandbox not prepared (user '{WSL_USER}' not found). "
                 f"Click 'Prepare sandbox' on the Crew page to create the dedicated user + "
                 f"install numpy/sklearn/matplotlib (runs once).")
    uid, gid = ids
    try:
        host_script = workdir / "experiment.py"
        host_script.write_text(code, encoding="utf-8")
        stage = f"{WSL_HOME}/runs/{os.getpid()}-{uuid.uuid4().hex}"
        src = win_to_wsl(str(host_script))
        # Only frozen inputs, never the whole user's workspace, enter the jail.
        commands = [
            ["wsl", "-u", "root", "mkdir", "-p", stage],
            ["wsl", "-u", "root", "cp", src, f"{stage}/experiment.py"],
        ]
        if (workdir / "inputs").is_dir():
            commands.append(["wsl", "-u", "root", "cp", "-r",
                             win_to_wsl(str(workdir / "inputs")), f"{stage}/inputs"])
        commands += [
            ["wsl", "-u", "root", "chown", "-R", f"{uid}:{gid}", stage],
            ["wsl", "-u", "root", "chmod", "700", stage],
        ]
        for cmd in commands:
            c, o, _ = run(cmd, 30)
            if c != 0:
                return SandboxResult(ok=False, backend="wsl",
                                     seconds=round(time.time() - t0, 2),
                             note=f"could not move the script into the jail: {o[:200]}")
        cmd = build_wsl_command(f"{stage}/experiment.py", stage, uid, gid, timeout_s)
        c, _, _ = run(cmd, timeout_s + 60)
        # read results (root can read the jail user's files)
        _, out, _ = run(["wsl", "-u", "root", "cat", f"{stage}/stdout.txt"],
                        30)
        # Collect bounded regular files, not just figure.png, before removing the jail.
        from . import sandbox_files as SF
        collection_note = ""
        collected_ok = False
        try:
            with tempfile.TemporaryDirectory(prefix=".collect-", dir=workdir) as temp:
                helper = Path(temp) / "collect.py"
                helper.write_text(SF.COLLECT_CODE, encoding="utf-8")
                destination = Path(temp) / "outputs"
                destination.mkdir()
                # A script path avoids wsl.exe/shell rewriting quotes/backslashes
                # in an inline -c program. -I prevents importing local output code.
                rc, metadata, _ = run([
                    "wsl", "-u", "root", "python3", "-I", win_to_wsl(str(helper)),
                    stage, win_to_wsl(str(destination))], 90)
                if rc:
                    raise RuntimeError(metadata[-300:])
                manifest = SF.persist(destination, workdir, json.loads(metadata))
                collection_note = f"; {len(manifest['files'])} artifacts saved"
                if manifest["skipped"]:
                    collection_note += "; some artifacts skipped (see artifact_collection.json)"
                collected_ok = True
        except Exception as exc:
            collection_note = f"; artifact transfer failed ({exc}); jail retained at {stage}"
        if collected_ok:
            clean, _, _ = run(["wsl", "-u", "root", "rm", "-rf", stage], 30)
            if clean:
                collection_note += f"; cleanup failed, jail retained at {stage}"
        # the exit of the whole chain = the exit of `timeout`: 0 = done, 124 = out of time, the
        # rest are the exit codes of the python script itself. wsl.exe passes this number through unchanged.
        timed_out = (c == 124)
        return SandboxResult(ok=(c == 0), backend="wsl", exit=c,
                             seconds=round(time.time() - t0, 2), stdout=out[-20000:],
                             timed_out=timed_out,
                             note="WSL: network cut (unshare -n) + privileges dropped (setpriv)"
                                  + collection_note)
    except Exception as e:  # noqa: BLE001
        return SandboxResult(ok=False, backend="wsl", seconds=round(time.time() - t0, 2),
                             note=f"WSL tier error: {e}")


def _run_docker(code: str, workdir: Path, timeout_s: int, run, t0: float) -> SandboxResult:
    (workdir / "experiment.py").write_text(code, encoding="utf-8")
    outdir = workdir / "out"
    outdir.mkdir(exist_ok=True)
    if (workdir / "inputs").is_dir():
        # /out is the experiment cwd; input snapshots use the same relative paths
        # as WSL/subprocess, rather than requiring backend-specific /src paths.
        shutil.copytree(workdir / "inputs", outdir / "inputs", dirs_exist_ok=True)
    cmd = ["docker", "run", "--rm", "--network", "none", "--read-only",
           "--memory", "1g", "--cpus", "2", "--pids-limit", "128", "--cap-drop", "ALL",
           "--security-opt", "no-new-privileges", "--user", "65534:65534",
           "-v", f"{workdir}:/src:ro", "-v", f"{outdir}:/out:rw",
           "-w", "/out", "python:3.11-slim",
           "python", "/src/experiment.py"]
    c, o, timed = run(cmd, timeout_s + 60)
    from . import sandbox_files as SF
    collection_note = ""
    try:
        with tempfile.TemporaryDirectory(prefix=".collect-", dir=workdir) as temp:
            manifest = SF.collect_local(outdir, Path(temp))
            manifest = SF.persist(Path(temp), workdir, manifest)
            collection_note = f"; {len(manifest['files'])} artifacts saved"
            if manifest["skipped"]:
                collection_note += "; some artifacts skipped (see artifact_collection.json)"
    except Exception as exc:
        collection_note = f"; artifact transfer failed ({exc}); originals remain in out/"
    return SandboxResult(ok=(c == 0), backend="docker", exit=c,
                         seconds=round(time.time() - t0, 2), stdout=o[-20000:],
                         timed_out=timed,
                         note="Docker: --network none --read-only, RAM 1g, CPU 2" + collection_note)
