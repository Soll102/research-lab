"""Offline credential migration and OS-store reference regressions."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import credentials, storage, ui_main


class FakeCredentialStore:
    def __init__(self):
        self.values = {}
        self.fail_get = False
        self.fail_set = False
        self.fail_delete = False

    def get(self, name):
        if self.fail_get:
            raise credentials.CredentialStoreError("synthetic store locked")
        return self.values.get(name, "")

    def set(self, name, value):
        if self.fail_set:
            raise credentials.CredentialStoreError("synthetic store locked")
        self.values[name] = value

    def delete(self, name):
        if self.fail_delete:
            raise credentials.CredentialStoreError("synthetic store locked")
        self.values.pop(name, None)


@pytest.fixture
def isolated_store(tmp_path, monkeypatch):
    path = tmp_path / "store.json"
    backend = FakeCredentialStore()
    monkeypatch.setattr(storage, "_db_path", lambda: path)
    monkeypatch.setattr(storage, "_CREDENTIAL_BACKEND", backend)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("AI_LABS_API_KEY", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("AA_API_KEY", raising=False)
    storage._READ_CACHE_PATH = None
    storage._READ_CACHE_SIGNATURE = None
    storage._READ_CACHE_DATA = {}
    return path, backend


def _saved_settings(path):
    return json.loads(path.read_text(encoding="utf-8")).get("settings", {})


def test_save_load_update_and_delete_keep_only_nonsecret_json_refs(isolated_store):
    path, backend = isolated_store
    storage.set_settings({
        "openrouter_key": "synthetic-openrouter-token",
        "custom_api_key": "synthetic-custom-token",
        "github_token": "synthetic-github-token",
        "aa_key": "synthetic-aa-token",
        "openrouter_model": "offline/model",
    })

    raw = path.read_text(encoding="utf-8")
    for secret in ("synthetic-openrouter-token", "synthetic-custom-token",
                   "synthetic-github-token", "synthetic-aa-token"):
        assert secret not in raw
    assert _saved_settings(path)["openrouter_credential_ref"] == "openrouter"
    assert _saved_settings(path)["custom_api_credential_ref"] == "custom:legacy"
    assert storage.get_setting("openrouter_key", "redacted") == "redacted"
    assert storage.get_openrouter_api_key() == "synthetic-openrouter-token"
    assert storage.get_custom_api_key() == "synthetic-custom-token"
    assert storage.get_github_token() == "synthetic-github-token"
    assert storage.get_aa_key() == "synthetic-aa-token"

    storage.set_setting("openrouter_key", "synthetic-updated-token")
    assert storage.get_openrouter_api_key() == "synthetic-updated-token"
    assert backend.values["openrouter"] == "synthetic-updated-token"
    storage.set_setting("openrouter_key", "")
    assert storage.get_openrouter_api_key() == ""
    assert "openrouter" not in backend.values
    assert "openrouter_credential_ref" not in _saved_settings(path)


def test_legacy_plaintext_is_removed_only_after_os_store_accepts_migration(isolated_store):
    path, backend = isolated_store
    path.write_text(json.dumps({"settings": {
        "openrouter_key": "synthetic-legacy-openrouter",
        "openrouter_model": "offline/model",
    }}), encoding="utf-8")
    storage._READ_CACHE_PATH = None

    assert storage.get_openrouter_api_key() == "synthetic-legacy-openrouter"
    settings = _saved_settings(path)
    assert "openrouter_key" not in settings
    assert settings["openrouter_credential_ref"] == "openrouter"
    assert "synthetic-legacy-openrouter" not in path.read_text(encoding="utf-8")
    assert backend.values == {"openrouter": "synthetic-legacy-openrouter"}


def test_failed_legacy_migration_retains_recoverable_json_without_store_write(isolated_store, monkeypatch):
    path, backend = isolated_store
    secret = "synthetic-recoverable-legacy-value"
    legacy = {"settings": {"openrouter_key": secret, "other_setting": "retained"}}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    original = path.read_bytes()
    storage._READ_CACHE_PATH = None
    backend.fail_set = True

    def no_json_write(*_args, **_kwargs):
        pytest.fail("A failed credential migration must not rewrite legacy JSON")

    monkeypatch.setattr(storage, "atomic_write", no_json_write)

    with pytest.raises(credentials.CredentialStoreError, match="synthetic store locked"):
        storage.get_openrouter_api_key()

    assert json.loads(path.read_text(encoding="utf-8")) == legacy
    assert path.read_bytes() == original
    assert backend.values == {}
    assert secret not in repr(backend.values)


def test_failed_new_save_does_not_persist_secret_to_json(isolated_store):
    path, backend = isolated_store
    backend.fail_set = True

    with pytest.raises(credentials.CredentialStoreError, match="synthetic store locked"):
        storage.set_settings({"openrouter_key": "synthetic-never-write-this"})

    assert not path.exists()
    assert backend.values == {}


@pytest.mark.parametrize("field,getter", [
    ("openrouter_key", storage.get_openrouter_api_key),
    ("custom_api_key", storage.get_custom_api_key),
    ("github_token", storage.get_github_token),
    ("aa_key", storage.get_aa_key),
])
@pytest.mark.parametrize("replacement", ["synthetic-replacement-value", ""])
def test_explicit_legacy_update_or_delete_removes_obsolete_plaintext(
        isolated_store, field, getter, replacement):
    path, backend = isolated_store
    old = "synthetic-obsolete-legacy-value"
    path.write_text(json.dumps({"settings": {field: old, "other_setting": "retained"}}),
                    encoding="utf-8")

    storage.set_setting(field, replacement)

    assert field not in _saved_settings(path)
    assert old not in path.read_text(encoding="utf-8")
    assert replacement == getter()
    assert _saved_settings(path)["other_setting"] == "retained"
    if replacement:
        assert list(backend.values.values()) == [replacement]
    else:
        assert backend.values == {}


@pytest.mark.parametrize("failure", ["get", "set", "delete"])
def test_locked_store_cannot_partially_update_or_delete_saved_credentials(isolated_store, failure):
    path, backend = isolated_store
    storage.set_setting("openrouter_key", "synthetic-original-value")
    original = path.read_bytes()
    setattr(backend, "fail_" + failure, True)

    with pytest.raises(credentials.CredentialStoreError):
        storage.set_setting("openrouter_key", "" if failure == "delete" else "synthetic-new-value")

    assert path.read_bytes() == original
    assert backend.values == {"openrouter": "synthetic-original-value"}


@pytest.mark.parametrize("failure", ["missing", "locked"])
def test_missing_or_locked_saved_reference_does_not_fall_back_to_environment(
        isolated_store, monkeypatch, failure):
    path, backend = isolated_store
    storage.set_setting("openrouter_key", "synthetic-original-value")
    original = path.read_bytes()
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-unrelated-env-value")
    if failure == "missing":
        backend.values.clear()
    else:
        backend.fail_get = True

    with pytest.raises(credentials.CredentialStoreError) as error:
        storage.get_openrouter_api_key()

    assert "synthetic-" not in str(error.value)
    assert path.read_bytes() == original


def test_locked_legacy_profile_allows_nonsecret_metadata_without_migrating_or_losing_key(
        isolated_store):
    path, backend = isolated_store
    path.write_text(json.dumps({"settings": {"custom_api_profiles": [{
        "id": "offline-profile", "base_url": "https://invalid.example/v1",
        "api_key": "synthetic-recoverable-profile-value", "model": "offline/model",
        "context": 64000, "max_output": 4000,
    }]}}), encoding="utf-8")
    original = path.read_bytes()
    backend.fail_set = True

    assert storage.get_custom_api_base_url() == "https://invalid.example/v1"
    assert storage.get_model_context() == 64000
    assert storage.get_model_max_output() == 4000
    assert path.read_bytes() == original
    assert backend.values == {}
    with pytest.raises(credentials.CredentialStoreError):
        storage.get_custom_api_key()
    # A metadata update must not discard a still-unmigrated profile secret.
    with pytest.raises(credentials.CredentialStoreError):
        storage.set_custom_model("offline/new-model")
    assert path.read_bytes() == original
    assert backend.values == {}


def test_model_update_migrates_legacy_profile_before_writing_metadata(isolated_store):
    path, backend = isolated_store
    path.write_text(json.dumps({"settings": {"custom_api_profiles": [{
        "id": "offline-profile", "base_url": "https://invalid.example/v1",
        "api_key": "synthetic-legacy-profile-value", "model": "offline/original-model",
    }]}}), encoding="utf-8")

    storage.set_custom_model("offline/updated-model")

    assert backend.values == {"custom:offline-profile": "synthetic-legacy-profile-value"}
    assert storage.get_custom_api_key() == "synthetic-legacy-profile-value"
    assert storage._get_custom_api_profile_settings()["model"] == "offline/updated-model"
    assert "synthetic-legacy-profile-value" not in path.read_text(encoding="utf-8")


def test_settings_page_survives_locked_profile_and_prevents_blank_overwrite(
        isolated_store, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication.instance() or QApplication([])
    assert app.platformName() == "offscreen"
    path, backend = isolated_store
    path.write_text(json.dumps({"settings": {"custom_api_profiles": [{
        "id": "offline-profile", "base_url": "https://invalid.example/v1",
        "api_key": "synthetic-locked-settings-profile", "model": "offline/model",
    }]}}), encoding="utf-8")
    original = path.read_bytes()
    backend.fail_set = True
    window = ui_main.MainWindow.__new__(ui_main.MainWindow)
    QMainWindow.__init__(window)
    page = window._build_settings_page()
    try:
        assert not page.isVisible()
        assert window.txt_custom_base.text() == "https://invalid.example/v1"
        assert window._credential_load_errors == {"custom_api_key"}
        assert window.txt_custom_key.text() == ""
        assert "OS credential store" in window.lbl_saved.text()
        assert path.read_bytes() == original
        window._save_settings()
        assert "Credential store is unavailable" in window.lbl_saved.text()
        assert "synthetic-" not in window.lbl_saved.text()
        assert path.read_bytes() == original
        assert backend.values == {}
    finally:
        page.deleteLater()
        window.deleteLater()


def test_failed_json_save_after_legacy_migration_keeps_original_recoverable_data(
        isolated_store, monkeypatch):
    path, backend = isolated_store
    secret = "synthetic-recoverable-after-disk-error"
    path.write_text(json.dumps({"settings": {"openrouter_key": secret}}), encoding="utf-8")
    original = path.read_bytes()

    def no_space(*_args, **_kwargs):
        raise OSError("synthetic local storage unavailable")

    monkeypatch.setattr(storage, "atomic_write", no_space)
    with pytest.raises(OSError, match="synthetic local storage unavailable"):
        storage.get_openrouter_api_key()

    assert path.read_bytes() == original
    assert backend.values == {"openrouter": secret}


def test_custom_profile_secret_migrates_to_profile_reference(isolated_store):
    path, backend = isolated_store
    storage.set_settings({"custom_api_profiles": [{
        "id": "research", "name": "Offline", "base_url": "https://invalid.example/v1",
        "api_key": "synthetic-profile-token", "model": "offline/model",
    }]})

    raw = path.read_text(encoding="utf-8")
    assert "synthetic-profile-token" not in raw
    assert "api_key" not in _saved_settings(path)["custom_api_profiles"][0]
    assert _saved_settings(path)["custom_api_profiles"][0]["credential_ref"] == "custom:research"
    assert storage.get_custom_api_profile()["api_key"] == "synthetic-profile-token"
    assert backend.values == {"custom:research": "synthetic-profile-token"}
    storage.set_custom_model("offline/updated-model")
    assert storage.get_custom_api_key() == "synthetic-profile-token"
    assert storage._get_custom_api_profile_settings()["model"] == "offline/updated-model"
    assert "synthetic-profile-token" not in path.read_text(encoding="utf-8")


def test_settings_ui_reports_locked_store_without_echoing_key(isolated_store):
    path, backend = isolated_store
    backend.fail_set = True

    class Input:
        def __init__(self, value):
            self.value = value

        def text(self):
            return self.value

    class Label:
        value = ""

        def setText(self, value):
            self.value = value

    message = SimpleNamespace(text="")
    window = SimpleNamespace(
        txt_key=Input("synthetic-ui-token"), txt_custom_key=Input(""),
        txt_gh=Input(""), txt_aa=Input(""), txt_model=Input("offline/model"),
        txt_custom_base=Input(""), txt_custom_model=Input(""),
        txt_custom_context=Input("128000"), txt_custom_output=Input("8192"),
        cbo_provider=SimpleNamespace(currentData=lambda: "openrouter"),
        lbl_saved=Label(), _credential_load_errors=set(),
        statusBar=lambda: SimpleNamespace(showMessage=lambda text, *_: setattr(message, "text", text)),
    )

    ui_main.MainWindow._save_settings(window)

    assert "Could not save credentials" in window.lbl_saved.value
    assert "synthetic-ui-token" not in window.lbl_saved.value + message.text
    assert not path.exists()
    assert backend.values == {}
