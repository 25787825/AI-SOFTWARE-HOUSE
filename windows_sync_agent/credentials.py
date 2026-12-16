"""Secure credential loading from environment variables or Windows Credential Manager."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from ctypes import wintypes
from typing import Dict, Optional

from hybrid_storage.security import SecretRedactingFilter


CRED_TYPE_GENERIC = 1
TARGET_PREFIX = "AISoftwareHouse"


def _read_windows_credential(target_name: str) -> Optional[str]:
    """Read a Generic credential secret from Windows Credential Manager via Advapi32 CredReadW."""
    if sys.platform != "win32":
        return None
    try:
        class _CREDENTIAL(ctypes.Structure):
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

        advapi32 = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        cred_read = advapi32.CredReadW
        cred_read.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(_CREDENTIAL)),
        ]
        cred_read.restype = wintypes.BOOL

        cred_free = advapi32.CredFree
        cred_free.argtypes = [ctypes.c_void_p]
        cred_free.restype = None

        pcred = ctypes.POINTER(_CREDENTIAL)()
        ok = cred_read(target_name, CRED_TYPE_GENERIC, 0, ctypes.byref(pcred))
        if not ok:
            return None
        try:
            cred = pcred.contents
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return None
            raw = bytes(cred.CredentialBlob[:size])
            try:
                return raw.decode("utf-16-le").rstrip("\x00")
            except UnicodeDecodeError:
                return raw.decode("utf-8", errors="ignore").rstrip("\x00")
        finally:
            cred_free(pcred)
    except Exception:
        return None


class CredentialStore:
    """Resolves credentials without hardcoding secrets or exposing them in logs."""

    MANAGED_KEYS = (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_DB_URL",
        "DATABASE_URL",
    )

    def __init__(self, target_prefix: str = TARGET_PREFIX) -> None:
        self.target_prefix = target_prefix

    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        val = os.environ.get(key, "").strip()
        if val:
            return val
        win_val = _read_windows_credential(f"{self.target_prefix}/{key}")
        if win_val:
            return win_val.strip()
        return default

    def load_agent_config(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for key in self.MANAGED_KEYS:
            val = self.get(key)
            if val:
                out[key] = val
        return out

    @staticmethod
    def mask_value(value: Optional[str]) -> str:
        if not value:
            return "<unset>"
        if len(value) <= 8:
            return "****"
        return f"{value[:4]}...****"


def configure_agent_logging(log_file: Optional[str] = None, level: int = logging.INFO) -> logging.Logger:
    """Configure agent logger with mandatory secret redaction filter."""
    logger = logging.getLogger("windows_sync_agent")
    logger.setLevel(level)
    redactor = SecretRedactingFilter()

    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(fmt)
        stream_handler.addFilter(redactor)
        logger.addHandler(stream_handler)

        if log_file:
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.setFormatter(fmt)
            file_handler.addFilter(redactor)
            logger.addHandler(file_handler)

    return logger
