"""Windows local photo storage manager under C:\\desi hood cars (or configured root)."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from hybrid_storage.security import PathSecurityError, ValidationError, redact_secrets
from hybrid_storage.validation import compute_sha256, safe_resolve_under_root, validate_site_slug


DEFAULT_LOCAL_MEDIA_ROOT = r"C:\desi hood cars"


class LocalMediaStore:
    """Manages per-website local photo folders with non-overwrite writes and SHA-256 verification."""

    def __init__(
        self,
        root_dir: Path | str | None = None,
        log_dir: Path | str | None = None,
    ) -> None:
        env_root = os.environ.get("LOCAL_MEDIA_ROOT", "").strip()
        self.root_dir = Path(root_dir or env_root or DEFAULT_LOCAL_MEDIA_ROOT)
        self.log_dir = Path(log_dir) if log_dir else (self.root_dir / "_logs")

    def ensure_root(self) -> Path:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        return self.root_dir

    def ensure_site_folder(self, site_slug: str) -> Path:
        slug = validate_site_slug(site_slug)
        self.ensure_root()
        site_dir = safe_resolve_under_root(self.root_dir, slug)
        site_dir.mkdir(parents=True, exist_ok=True)
        return site_dir

    def _append_log(self, event: Dict[str, Any]) -> None:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log_file = self.log_dir / "local_media_operations.jsonl"
            payload = redact_secrets(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    **event,
                }
            )
            with log_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, default=str) + "\n")
        except OSError:
            # Never crash caller because of local log append failure, though log_dir should be writable
            pass

    def save_bytes(
        self,
        site_slug: str,
        stored_filename: str,
        data: bytes,
        expected_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Atomically save media bytes under <root>/<site_slug>/<stored_filename> without overwriting."""
        slug = validate_site_slug(site_slug)
        self.ensure_site_folder(slug)
        target = safe_resolve_under_root(self.root_dir, slug, stored_filename)
        relative_path = f"{slug}/{target.name}"

        actual_sha = compute_sha256(data)
        if expected_sha256 and actual_sha != expected_sha256.lower():
            self._append_log(
                {
                    "event": "save_rejected_checksum_mismatch",
                    "site_slug": slug,
                    "relative_path": relative_path,
                    "expected_sha256": expected_sha256,
                    "actual_sha256": actual_sha,
                }
            )
            raise ValidationError(
                f"SHA-256 mismatch saving '{relative_path}': expected {expected_sha256}, got {actual_sha}."
            )

        if target.exists():
            self._append_log(
                {
                    "event": "save_blocked_existing_file",
                    "site_slug": slug,
                    "relative_path": relative_path,
                }
            )
            raise FileExistsError(f"Refusing to overwrite existing local file: '{relative_path}'.")

        # Write to an exclusive temp file in the same directory, then link/rename without overwrite
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(target.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())

            # Re-verify written file checksum before finalizing
            written_sha = compute_sha256(tmp_path.read_bytes())
            if written_sha != actual_sha:
                raise ValidationError("Disk write verification failed SHA-256 check.")

            if target.exists():
                raise FileExistsError(f"Refusing to overwrite existing local file: '{relative_path}'.")
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

        self._append_log(
            {
                "event": "local_file_saved",
                "site_slug": slug,
                "relative_path": relative_path,
                "size_bytes": len(data),
                "sha256_checksum": actual_sha,
            }
        )
        return {
            "site_slug": slug,
            "relative_path": relative_path,
            "file_size_bytes": len(data),
            "sha256_checksum": actual_sha,
        }

    def file_exists(self, site_slug: str, relative_or_name: str) -> bool:
        slug = validate_site_slug(site_slug)
        name = relative_or_name[len(slug) + 1 :] if relative_or_name.startswith(f"{slug}/") else relative_or_name
        target = safe_resolve_under_root(self.root_dir, slug, name)
        return target.is_file()

    def read_bytes(
        self,
        site_slug: str,
        relative_or_name: str,
        expected_sha256: Optional[str] = None,
    ) -> bytes:
        slug = validate_site_slug(site_slug)
        name = relative_or_name[len(slug) + 1 :] if relative_or_name.startswith(f"{slug}/") else relative_or_name
        target = safe_resolve_under_root(self.root_dir, slug, name)
        if not target.is_file():
            raise FileNotFoundError(f"Local media file not found for site '{slug}'.")
        data = target.read_bytes()
        if expected_sha256:
            actual = compute_sha256(data)
            if actual != expected_sha256.lower():
                raise ValidationError(
                    f"Local file integrity check failed: expected {expected_sha256}, got {actual}."
                )
        return data

    def verify_file_checksum(self, site_slug: str, relative_or_name: str, expected_sha256: str) -> bool:
        try:
            self.read_bytes(site_slug, relative_or_name, expected_sha256=expected_sha256)
            return True
        except (FileNotFoundError, ValidationError, PathSecurityError):
            return False

    def list_site_files(self, site_slug: str) -> list[Path]:
        slug = validate_site_slug(site_slug)
        site_dir = safe_resolve_under_root(self.root_dir, slug)
        if not site_dir.is_dir():
            return []
        root_resolved = self.root_dir.resolve()
        files: list[Path] = []
        for entry in sorted(site_dir.rglob("*")):
            if entry.is_file() and not entry.name.startswith(".tmp_"):
                if entry.resolve().is_relative_to(root_resolved):
                    files.append(entry)
        return files

    def get_storage_usage(self, site_slug: Optional[str] = None) -> Dict[str, int]:
        if not self.root_dir.exists():
            return {"file_count": 0, "total_bytes": 0}
        total_files = 0
        total_bytes = 0
        if site_slug:
            for p in self.list_site_files(site_slug):
                total_files += 1
                total_bytes += p.stat().st_size
            return {"file_count": total_files, "total_bytes": total_bytes}

        for child in self.root_dir.iterdir():
            if not child.is_dir() or child.name.startswith("_") or child.name.startswith("."):
                continue
            try:
                slug = validate_site_slug(child.name)
            except PathSecurityError:
                continue
            for p in self.list_site_files(slug):
                total_files += 1
                total_bytes += p.stat().st_size
        return {"file_count": total_files, "total_bytes": total_bytes}
