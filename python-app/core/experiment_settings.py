"""User-owned Labs settings, not an approval or a container availability claim."""
from dataclasses import asdict, dataclass, replace
import re
import shutil
import sys
from uuid import uuid4

from . import storage
from .experiment_profiles import EXPERIMENT_PROFILES, ExperimentProfile

SETTING = "labs_sandbox_v1"
PROFILES = {profile.key: profile for profile in EXPERIMENT_PROFILES}
RUNTIME_LABELS = {"wsl-docker": "Docker in WSL (Ubuntu)", "docker": "Local Docker"}


@dataclass(frozen=True)
class Preferences:
    enabled: bool
    profile: str
    runtime: str
    revision: str = ""

    @property
    def dependency_profile(self) -> ExperimentProfile:
        return PROFILES[self.profile]


def defaults() -> Preferences:
    return Preferences(True, "stdlib", "wsl-docker" if sys.platform == "win32" else "docker")


def read() -> Preferences:
    raw = storage.get_setting(SETTING, asdict(defaults()), strict=True)
    if not isinstance(raw, dict) or set(raw) - {"enabled", "profile", "runtime", "revision"}:
        raise ValueError("Invalid sandbox settings. Review and save Settings > Sandbox.")
    enabled, profile, runtime = (raw.get(key) for key in ("enabled", "profile", "runtime"))
    revision = raw.get("revision", "")
    if (type(enabled) is not bool or not isinstance(profile, str) or profile not in PROFILES
            or not isinstance(runtime, str) or runtime not in RUNTIME_LABELS
            or (runtime == "wsl-docker" and sys.platform != "win32")
            or not isinstance(revision, str) or re.fullmatch(r"(?:[a-f0-9]{32})?", revision) is None):
        raise ValueError("Invalid sandbox settings. Review and save Settings > Sandbox.")
    return Preferences(enabled, profile, runtime, revision)


def runtime_choices(current: Preferences) -> tuple[tuple[str, str], ...]:
    pairs = []
    if sys.platform == "win32":
        pairs.append(("wsl-docker", RUNTIME_LABELS["wsl-docker"]))
    native_cli = bool(shutil.which("docker"))
    if sys.platform != "win32" or native_cli or current.runtime == "docker":
        unavailable = " (CLI not found)" if not native_cli else ""
        pairs.append(("docker", RUNTIME_LABELS["docker"] + unavailable))
    return tuple(pairs)


def save(enabled: bool, profile: str, runtime: str) -> Preferences:
    if (type(enabled) is not bool or profile not in PROFILES or runtime not in RUNTIME_LABELS
            or (runtime == "wsl-docker" and sys.platform != "win32")):
        raise ValueError("Choose a supported sandbox profile and runtime.")
    try:
        old = read()
    except (OSError, ValueError):
        old = None
    candidate = Preferences(enabled, profile, runtime)
    if old is not None and replace(old, revision="") == candidate:
        # A user save must still reach the store (e.g. an untouched first-run default).
        saved = old
    else:
        saved = replace(candidate, revision=uuid4().hex)
    storage.set_setting(SETTING, asdict(saved))
    return saved


def require_enabled(expected: Preferences | None = None) -> Preferences:
    current = read()
    if not current.enabled:
        raise PermissionError("Sandbox is off in Settings. Labs will not execute experiments.")
    if expected is not None and current != expected:
        raise PermissionError("Sandbox settings changed. Reopen the dialog and review a fresh job.")
    return current
