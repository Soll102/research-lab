"""The build guards must work in a fresh venv without exposing a profile."""
import os
import sys
import sysconfig

import pytest

from run_arch_review_chat_offline import OfflineBoundary


def test_venv_imports_only_read_the_installed_libraries(tmp_path, monkeypatch):
    venv = tmp_path / "test environment"
    packages = venv / "Lib" / "site-packages"
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(sysconfig, "get_path", lambda name: str(packages))
    guard = OfflineBoundary(tmp_path / "isolated")
    module = packages / "requests" / "__init__.py"
    guard.opened(module, "r", os.O_RDONLY)
    with pytest.raises(PermissionError, match="outside_write"):
        guard.opened(module, "w", os.O_WRONLY)
    for path in (venv / "notes.txt", venv / "Lib" / "other.py", packages / ".env",
                 packages / "store.json", packages.parent / "site-packages-other" / "other.py"):
        with pytest.raises(PermissionError):
            guard.opened(path, "r", os.O_RDONLY)
    assert guard.counts == {"outside_write": 1, "outside_read": 3, "dotenv_read": 1, "user_data": 1}
