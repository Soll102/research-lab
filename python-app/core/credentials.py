"""Small native OS credential-store adapter.

The desktop distribution is Windows-first, so its supported persistent backend is
Windows Credential Manager. Other platforms fail closed instead of writing a
credential to application JSON or another unprotected fallback.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


class CredentialStoreError(RuntimeError):
    """The operating-system credential store could not safely serve a request."""


class WindowsCredentialStore:
    """Store UTF-8 values as generic credentials in the current Windows account."""

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    _PREFIX = "AI_labs/"
    _CRED_TYPE_GENERIC = 1
    _CRED_PERSIST_LOCAL_MACHINE = 2
    _ERROR_NOT_FOUND = 1168

    def __init__(self):
        if os.name != "nt":
            raise CredentialStoreError(
                "The native credential store is unavailable on this platform."
            )
        self._advapi = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        self._advapi.CredWriteW.argtypes = [ctypes.POINTER(self._CREDENTIALW), wintypes.DWORD]
        self._advapi.CredWriteW.restype = wintypes.BOOL
        self._advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                           ctypes.POINTER(ctypes.POINTER(self._CREDENTIALW))]
        self._advapi.CredReadW.restype = wintypes.BOOL
        self._advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._advapi.CredDeleteW.restype = wintypes.BOOL
        self._advapi.CredFree.argtypes = [ctypes.c_void_p]
        self._advapi.CredFree.restype = None

    @classmethod
    def _target(cls, name: str) -> str:
        return cls._PREFIX + str(name)

    def get(self, name: str) -> str:
        result = ctypes.POINTER(self._CREDENTIALW)()
        if not self._advapi.CredReadW(self._target(name), self._CRED_TYPE_GENERIC, 0,
                                      ctypes.byref(result)):
            error = ctypes.get_last_error()
            if error == self._ERROR_NOT_FOUND:
                return ""
            raise CredentialStoreError("Windows Credential Manager could not read a credential.")
        try:
            item = result.contents
            blob = ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize)
            try:
                return blob.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise CredentialStoreError("A saved credential has an invalid encoding.") from exc
        finally:
            self._advapi.CredFree(result)

    def set(self, name: str, value: str) -> None:
        raw = str(value).encode("utf-8")
        buffer = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw) if raw else None
        item = self._CREDENTIALW(
            0, self._CRED_TYPE_GENERIC, self._target(name), None, wintypes.FILETIME(),
            len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)) if buffer else None,
            self._CRED_PERSIST_LOCAL_MACHINE, 0, None, None, "AI_labs",
        )
        if not self._advapi.CredWriteW(ctypes.byref(item), 0):
            raise CredentialStoreError("Windows Credential Manager could not save a credential.")

    def delete(self, name: str) -> None:
        if self._advapi.CredDeleteW(self._target(name), self._CRED_TYPE_GENERIC, 0):
            return
        if ctypes.get_last_error() != self._ERROR_NOT_FOUND:
            raise CredentialStoreError("Windows Credential Manager could not delete a credential.")


def system_store() -> WindowsCredentialStore:
    """Return the supported native store; never substitute a plaintext backend."""
    try:
        return WindowsCredentialStore()
    except CredentialStoreError:
        raise
    except Exception as exc:  # pragma: no cover - unexpected OS API setup failure
        raise CredentialStoreError("The operating-system credential store is unavailable.") from exc
