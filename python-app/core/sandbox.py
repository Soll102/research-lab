"""Sandbox chạy code do AI viết: 3 tầng, tự phát hiện theo máy.

Vì sao 3 tầng: máy dev không giống nhau. Windows Sandbox chỉ có ở bản Pro,
Docker không phải ai cũng cài — nhưng code crew phải chạy được ở mọi nơi nên
luôn có tầng cuối (subprocess cô lập) để không bao giờ chết hẳn.

    Tier 1 "wsl"    — WSL2 + user riêng + `unshare -n` (cắt mạng thật) +
                       `setpriv` hạ quyền. ĐÃ KIỂM CHỨNG trên máy dev:
                       ping ra ngoài → "Network is unreachable".
    Tier 2 "docker" — container `--network none --read-only`, giới hạn RAM/CPU.
                       Tự dùng khi phát hiện `docker info` chạy được.
    Tier 3 "subprocess" — tiến trình con cô lập (`-I`, cwd riêng, env tối thiểu,
                       timeout). KHÔNG chặn được mạng/file hệ thống → chỉ dùng
                       khi không còn lựa chọn, và LUÔN kèm AST scan.

Dù tầng nào, code cũng qua `scan_code()` TRƯỚC: chặn import mạng
(socket/urllib/requests/http...), sinh tiến trình (subprocess/os.system/exec*),
truy cập file tuyệt đối hoặc `..`, `__import__`/eval với tên không phải hằng.
Đây là phòng thủ chiều sâu — tầng WSL đã cắt mạng, scan chặn nốt việc đọc file
host qua đường tuyệt đối (`/mnt/c/...`) mà netns không chặn được.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# ============================ AST scan ============================

# Import là mạng hoặc sinh tiến trình → cấm hẳn.
_BLOCKED_IMPORTS = {
    "socket", "urllib", "http", "requests", "httpx", "aiohttp", "trio",
    "ftplib", "smtplib", "telnetlib", "xmlrpc", "paramiko", "fabric",
    "subprocess", "multiprocessing", "concurrent", "ctypes", "cffi",
    "pty", "tty", "termios", "fcntl", "resource",
}
# Hàm gọi nguy hiểm kể cả khi import lọt (vd `from os import system`).
_BLOCKED_CALLS = {
    "system", "popen", "execv", "execve", "execl", "execlp", "execvp", "execvpe",
    "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp",
    "spawnvpe", "fork", "forkpty", "kill", "killpg",
}

# Gói pip cài trong sandbox WSL (wsl_setup_commands). Mọi import bên thứ ba
# NGOÀI danh sách này đều bị chặn — vì sandbox cắt mạng nên pip install lúc chạy
# là không thể, import thứ lạ chắc chắn chết ModuleNotFoundError (đã gặp thật:
# code `import pandas` trong khi setup chưa có pandas).
WSL_PKGS = ("numpy", "scikit-learn", "matplotlib", "pandas")
# Tên import tương ứng (gồm dependency đi kèm các gói trên — fail-closed: thiếu
# tên nào thì model bị chặn oan còn hơn lọt import chạy không được).
THIRD_PARTY_OK = frozenset({
    "numpy", "scipy", "sklearn", "pandas", "matplotlib", "pylab",
    "joblib", "threadpoolctl", "PIL", "pillow", "dateutil", "pytz",
    "cycler", "kiwisolver", "pyparsing", "packaging", "fonttools",
    "contourpy", "six",
})
CODE_IMPORTS_HINT = ("chỉ import: thư viện chuẩn Python + "
                     + ", ".join(sorted({"numpy", "scipy", "sklearn",
                                          "pandas", "matplotlib"})))
def _is_dangerous_path(s: str) -> bool:
    """Đường dẫn tuyệt đối (Windows `C:\\...`, Unix `/...`) hoặc chứa `..`."""
    t = (s or "").replace("\\\\", "/")
    return t.startswith("/") or bool(re.match(r"^[a-zA-Z]:/", t)) or ".." in t.split("/")


def scan_code(code: str, third_party: set[str] | frozenset | None = None) -> list[str]:
    """Quét code, trả về danh sách vi phạm `dòng: mô tả`. Rỗng = sạch.

    Không bao giờ là sandbox thật (mã hoá né được static scan), nhưng nó chặn
    được 100% code "vô tình nguy hiểm" mà model hay viết (urllib tải dataset,
    os.system chạy lệnh shell, open('/mnt/c/...')), và buộc mọi tầng — kể cả
    tầng mạnh nhất — phải qua cùng một cửa.

    `third_party`: tập tên import bên thứ ba đã KIỂM CHỨNG là có trong sandbox
    (từ wsl_verify_command). None → dùng THIRD_PARTY_OK tĩnh (tương đương bộ đã
    cài chuẩn). Truyền tập đã kiểm chứng thì scanner fail-closed đúng thực tế:
    setup thiếu gói nào là code import gói đó bị chặn ngay, khỏi tốn 1 lượt chạy.
    """
    findings: list[str] = []
    try:
        tree = ast.parse(code or "")
    except SyntaxError as e:
        return [f"dòng {e.lineno or '?'}: lỗi cú pháp Python ({e.msg})"]
    allowed_3p = THIRD_PARTY_OK if third_party is None else set(third_party)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                root = (a.name or "").split(".")[0]
                if root in _BLOCKED_IMPORTS:
                    findings.append(f"dòng {node.lineno}: cấm import `{a.name}`")
                elif root and root not in sys.stdlib_module_names \
                        and root not in allowed_3p:
                    findings.append(
                        f"dòng {node.lineno}: `{a.name}` chưa cài trong sandbox "
                        f"— import sẽ chết ModuleNotFoundError")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _BLOCKED_IMPORTS:
                findings.append(f"dòng {node.lineno}: cấm from `{node.module}` import")
            elif root and root not in sys.stdlib_module_names \
                    and root not in allowed_3p:
                findings.append(
                    f"dòng {node.lineno}: `{node.module}` chưa cài trong sandbox")
            for a in node.names:
                if a.name in _BLOCKED_CALLS:
                    findings.append(f"dòng {node.lineno}: cấm `{a.name}` (sinh tiến trình)")
        elif isinstance(node, ast.Call):
            f = node.func
            name = ""
            if isinstance(f, ast.Name):
                name = f.id
            elif isinstance(f, ast.Attribute):
                name = f.attr
            if name in _BLOCKED_CALLS:
                findings.append(f"dòng {node.lineno}: cấm gọi `{name}()`")
            if name == "__import__":
                # import động đánh lừa mọi static scan (__import__('so'+'cket'));
                # code thí nghiệm không bao giờ cần nó nên cấm hẳn cho đơn giản
                findings.append(f"dòng {node.lineno}: cấm `__import__` động")
            if name in ("eval", "exec", "compile"):
                findings.append(f"dòng {node.lineno}: cấm `{name}` (thực thi động)")
            if name in ("open", "Path", "mkdir", "makedirs", "remove", "unlink",
                        "rmdir", "listdir", "scandir", "walk", "glob", "chdir",
                        "loadtxt", "genfromtxt", "load", "save", "savetxt",
                        "read_csv", "to_csv", "read_parquet"):
                for arg in node.args[:2]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) \
                            and _is_dangerous_path(arg.value):
                        findings.append(
                            f"dòng {node.lineno}: cấm đường dẫn tuyệt đối/`..` "
                            f"trong `{name}()` — chỉ được file tương đối trong thư mục chạy")
    # bỏ trùng, giữ thứ tự
    seen, out = set(), []
    for f in findings:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


# ============================ backend ============================

@dataclass
class SandboxResult:
    ok: bool                    # chạy xong, exit 0
    backend: str                # "wsl" | "docker" | "subprocess" | "blocked"
    exit: int = -1
    seconds: float = 0.0
    stdout: str = ""
    timed_out: bool = False
    blocked: list = field(default_factory=list)   # vi phạm scan (nếu bị chặn)
    note: str = ""


def _run_cmd(cmd: list[str], timeout: float, cwd: str | None = None,
             env: dict | None = None) -> tuple[int, str, bool]:
    """Chạy 1 lệnh, trả (exit, output gộp, có timeout không).

    `cwd`: thư mục chạy — script thí nghiệm ghi file tương đối (result.json...)
    phải rơi vào thư mục run riêng, không phải thư mục của app.
    `env`: môi trường tối thiểu (None = kế thừa). Tầng subprocess dùng env rút gọn
    để TEMP/HOME không trỏ lung tung.
    """
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, cwd=cwd, env=env)
        return p.returncode, (p.stdout or "") + (p.stderr or ""), False
    except subprocess.TimeoutExpired as e:
        out = e.stdout if isinstance(e.stdout, str) else ""
        out += f"\n[TIMEOUT sau {timeout:.0f}s — tiến trình đã bị dừng]"
        return -9, out, True
    except Exception as e:  # noqa: BLE001
        return -1, f"[LỖI KHỞI CHẠY] {e}", False


def detect_backends(run=None, which=None) -> list[str]:
    """Các backend dùng được trên máy này, mạnh trước.

    `run`/`which` là điểm chèn fake cho test (mặc định dùng thật). Thứ tự ưu
    tiên: docker (cô lập tốt nhất, có giới hạn tài nguyên) → wsl (cắt mạng +
    hạ quyền) → subprocess (luôn có, yếu nhất).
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
        raise ValueError(f"không đổi được sang đường dẫn WSL: {path!r}")
    return f"/mnt/{m.group(1).lower()}/{m.group(2)}"


WSL_USER = "crewjail"     # user riêng trong WSL, tạo 1 lần bằng "Chuẩn bị sandbox"
WSL_HOME = f"/home/{WSL_USER}"
WSL_VENV = f"{WSL_HOME}/venv"
WSL_PYTHON = f"{WSL_VENV}/bin/python"


def wsl_setup_commands(python_pkgs: tuple[str, ...] = WSL_PKGS) -> list[list[str]]:
    """Các lệnh chuẩn bị sandbox WSL (chạy 1 lần, cần mạng trong WSL).

    1. tạo user riêng `crewjail` (không sudo, khoá mật khẩu, home 700),
    2. tạo venv riêng (`python3 -m venv`) — BẮT BUỘC vì Ubuntu chặn pip install
       vào system Python (PEP 668, lỗi "externally-managed-environment" — đây
       chính là lý do setup cũ "thành công giả": user tạo được nhưng pip fail,
       numpy có sẵn còn sklearn/pandas/matplotlib thì không),
    3. cài đúng các gói trong WSL_PKGS vào venv bằng pip của venv.
    Trả về danh sách lệnh để UI hiện trước khi chạy — không chạy lén.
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
    """Lệnh kiểm chứng: venv python import được từng gói không, in JSON.

    Chạy sau setup (và bất cứ lúc nào muốn kiểm tra). Output là JSON
    {"numpy": "2.3.5", "pandas": null, ...} — null nghĩa là thiếu.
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
    """Đọc JSON từ output của wsl_verify_command. Lỗi → {} (coi như chưa rõ)."""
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
    """Dựng lệnh chạy script trong WSL: cắt mạng (unshare -n) → hạ quyền
    (setpriv) → timeout → python. Thứ tự bắt buộc: unshare cần quyền, nên phải
    đứng TRƯỚC setpriv; setpriv không cần shell nên user nologin vẫn chạy được.
    MPLBACKEND=Agg để matplotlib vẽ được khi không có màn hình.
    Chạy bằng venv python (có đủ gói ML) chứ không phải system python3.
    """
    inner = (f"cd {work_wsl} && MPLBACKEND=Agg exec timeout {int(timeout_s)} "
             f"{WSL_PYTHON} {script_wsl} > stdout.txt 2>&1")
    return ["wsl", "-u", "root", "unshare", "-n", "setpriv",
            f"--reuid={uid}", f"--regid={gid}", "--clear-groups",
            "bash", "-c", inner]


def _wsl_uid(run) -> tuple[int, int] | None:
    """UID/GID của user jail; None nếu chưa chuẩn bị sandbox."""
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
        backend: str = "auto", run=None, third_party=None) -> SandboxResult:
    """Chạy code trong sandbox. `backend`: auto/wsl/docker/subprocess.

    Luồng chung mọi tầng: scan trước (vi phạm → chặn, KHÔNG chạy) → chạy →
    gom output. Tầng WSL/Docker cần chuẩn bị trước (nút "Chuẩn bị sandbox" /
    image docker); chưa chuẩn bị thì trả lỗi rõ ràng thay vì rơi xuống tầng yếu
    hơn một cách im lặng — im lặng downgrade là cách mất an toàn.

    `third_party`: tập import bên thứ ba đã kiểm chứng (từ bước verify setup).
    None → dùng THIRD_PARTY_OK tĩnh.
    """
    t0 = time.time()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    bad = scan_code(code, third_party)
    if bad:
        return SandboxResult(ok=False, backend="blocked", seconds=round(time.time() - t0, 2),
                             blocked=bad, note=f"chặn {len(bad)} mẫu nguy hiểm, không chạy")
    run = run or (lambda cmd, timeout: _run_cmd(cmd, timeout))
    want = (backend or "auto").lower()
    avail = detect_backends(run)
    if want == "auto":
        want = avail[0]
    elif want not in avail:
        if want in ("wsl", "docker"):
            return SandboxResult(
                ok=False, backend=want, seconds=round(time.time() - t0, 2),
                note=f"backend '{want}' chưa sẵn sàng trên máy này "
                     f"(đang có: {', '.join(avail)}). Bấm 'Chuẩn bị sandbox' "
                     f"hoặc chọn backend khác.")
        want = "subprocess"
    if want == "wsl":
        return _run_wsl(code, workdir, timeout_s, run, t0)
    if want == "docker":
        return _run_docker(code, workdir, timeout_s, run, t0)
    return _run_subprocess(code, workdir, timeout_s, t0)


def _run_subprocess(code: str, workdir: Path, timeout_s: int, t0: float) -> SandboxResult:
    """Tầng yếu nhất: tiến trình con cô lập. Không chặn được mạng/file hệ thống —
    chỉ là lưới cuối, và scan ở trên mới là thứ giữ an toàn chính ở tầng này."""
    script = workdir / "experiment.py"
    script.write_text(code, encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
           "PYTHONIOENCODING": "utf-8", "TEMP": str(workdir), "TMP": str(workdir),
           "MPLBACKEND": "Agg", "PYTHONHASHSEED": "0", "HOME": str(workdir)}
    code_exit, out, timed_out = _run_cmd([sys.executable, "-I", str(script)],
                                         timeout_s, cwd=str(workdir), env=env)
    # _run_cmd chạy ở cwd hiện tại của app; script tự lo đường dẫn tương đối.
    # (cwd của app không đổi để khỏi ảnh hưởng UI.)
    return SandboxResult(ok=(code_exit == 0), backend="subprocess", exit=code_exit,
                         seconds=round(time.time() - t0, 2), stdout=out[-20000:],
                         timed_out=timed_out,
                         note="tầng subprocess: không chặn mạng/file hệ thống")


def _run_wsl(code: str, workdir: Path, timeout_s: int, run, t0: float) -> SandboxResult:
    ids = _wsl_uid(run)
    if ids is None:
        return SandboxResult(
            ok=False, backend="wsl", seconds=round(time.time() - t0, 2),
            note=f"chưa chuẩn bị sandbox WSL (không thấy user '{WSL_USER}'). "
                 f"Bấm 'Chuẩn bị sandbox' trên trang Crew để tạo user riêng + "
                 f"cài numpy/sklearn/matplotlib (chạy 1 lần).")
    uid, gid = ids
    try:
        host_script = workdir / "experiment.py"
        host_script.write_text(code, encoding="utf-8")
        stamp = f"{os.getpid()}-{int(time.time())}"
        stage = f"{WSL_HOME}/runs/{stamp}"
        src = win_to_wsl(str(host_script))
        # đưa script vào jail (root copy + chown), chạy, đọc kết quả về
        for cmd in (
            ["wsl", "-u", "root", "mkdir", "-p", stage],
            ["wsl", "-u", "root", "cp", src, f"{stage}/experiment.py"],
            ["wsl", "-u", "root", "chown", "-R", f"{uid}:{gid}", stage],
            ["wsl", "-u", "root", "chmod", "700", stage],
        ):
            c, o, _ = run(cmd, 30)
            if c != 0:
                return SandboxResult(ok=False, backend="wsl",
                                     seconds=round(time.time() - t0, 2),
                                     note=f"không đưa được script vào jail: {o[:200]}")
        cmd = build_wsl_command(f"{stage}/experiment.py", stage, uid, gid, timeout_s)
        c, _, _ = run(cmd, timeout_s + 60)
        # đọc kết quả (root đọc được file của jail user)
        _, out, _ = run(["wsl", "-u", "root", "cat", f"{stage}/stdout.txt"],
                        30)
        # copy figure.png (nếu code vẽ) về workdir host qua base64 — jail sắp bị
        # xoá nên phải lấy trước. File nhị phân không cat thẳng được qua text.
        try:
            _, b64, _ = run(["wsl", "-u", "root", "base64", "-w0",
                             f"{stage}/figure.png"], 30)
            import base64 as _b64
            raw = _b64.b64decode(b64.strip())
            if raw.startswith(b"\x89PNG"):
                (workdir / "figure.png").write_bytes(raw)
        except Exception:
            pass
        run(["wsl", "-u", "root", "rm", "-rf", stage], 30)   # dọn jail sau chạy
        # exit của cả chuỗi = exit của `timeout`: 0 = xong, 124 = hết giờ, còn
        # lại là exit code của chính script python. wsl.exe truyền nguyên số này.
        timed_out = (c == 124)
        return SandboxResult(ok=(c == 0), backend="wsl", exit=c,
                             seconds=round(time.time() - t0, 2), stdout=out[-20000:],
                             timed_out=timed_out,
                             note="WSL: cắt mạng (unshare -n) + hạ quyền (setpriv)")
    except Exception as e:  # noqa: BLE001
        return SandboxResult(ok=False, backend="wsl", seconds=round(time.time() - t0, 2),
                             note=f"lỗi tầng WSL: {e}")


def _run_docker(code: str, workdir: Path, timeout_s: int, run, t0: float) -> SandboxResult:
    (workdir / "experiment.py").write_text(code, encoding="utf-8")
    outdir = workdir / "out"
    outdir.mkdir(exist_ok=True)
    cmd = ["docker", "run", "--rm", "--network", "none", "--read-only",
           "--memory", "1g", "--cpus", "2", "--user", "65534:65534",
           "-v", f"{workdir}:/src:ro", "-v", f"{outdir}:/out:rw",
           "-w", "/out", "python:3.11-slim",
           "python", "/src/experiment.py"]
    c, o, timed = run(cmd, timeout_s + 60)
    return SandboxResult(ok=(c == 0), backend="docker", exit=c,
                         seconds=round(time.time() - t0, 2), stdout=o[-20000:],
                         timed_out=timed,
                         note="Docker: --network none --read-only, RAM 1g, CPU 2")
