"""File validation, SHA-256 checksums, filename generation, and Windows path traversal guards."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Optional, Set

from hybrid_storage.security import PathSecurityError, ValidationError


DEFAULT_MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

MIME_EXTENSION_MAP: Dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}

ALLOWED_IMAGE_MIMES: Set[str] = set(MIME_EXTENSION_MAP.keys())

WINDOWS_RESERVED_NAMES: Set[str] = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

SITE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}[a-z0-9]$")


@dataclass(frozen=True)
class ValidatedMediaPayload:
    """Result of validating an uploaded image payload."""

    original_filename: str
    stored_filename: str
    mime_type: str
    file_size_bytes: int
    sha256_checksum: str


def compute_sha256(data: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest."""
    return hashlib.sha256(data).hexdigest()


def verify_magic_bytes(data: bytes, declared_mime: str) -> None:
    """Verify binary header matches the declared image MIME type."""
    mime = (declared_mime or "").strip().lower()
    if mime == "image/jpeg":
        if not data.startswith(b"\xff\xd8\xff"):
            raise ValidationError("File content does not match JPEG magic bytes.")
    elif mime == "image/png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValidationError("File content does not match PNG magic bytes.")
    elif mime == "image/webp":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise ValidationError("File content does not match WebP magic bytes.")
    elif mime == "image/gif":
        if not (data.startswith(b"GIF87a") or data.startswith(b"GIF89a")):
            raise ValidationError("File content does not match GIF magic bytes.")
    else:
        raise ValidationError(f"Unsupported MIME type: {declared_mime}")


def sanitize_original_filename(filename: str, fallback_ext: str = "bin") -> str:
    """Sanitize a user-supplied filename for safe database metadata storage."""
    if not filename or "\x00" in filename:
        raise ValidationError("Invalid filename.")
    # Strip any Unix or Windows directory components
    base = filename.replace("\\", "/").split("/")[-1].strip()
    base = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "_", base)
    base = base.strip(". ")
    if not base:
        return f"upload.{fallback_ext}"
    stem = Path(base).stem.upper()
    if stem in WINDOWS_RESERVED_NAMES:
        base = f"file_{base}"
    return base[:180]


def generate_stored_filename(mime_type: str, sha256_hex: str) -> str:
    """Generate a globally unique, non-guessable stored filename."""
    ext = MIME_EXTENSION_MAP.get(mime_type.lower())
    if not ext:
        raise ValidationError(f"Unsupported MIME type for stored filename: {mime_type}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rand_id = uuid.uuid4().hex[:12]
    return f"{stamp}_{rand_id}_{sha256_hex[:8]}.{ext}"


def validate_media_bytes(
    original_filename: str,
    data: bytes,
    declared_mime: str,
    max_size_bytes: Optional[int] = None,
    allowed_mimes: Optional[Iterable[str]] = None,
) -> ValidatedMediaPayload:
    """Validate size, MIME type, binary signature, filename, and compute SHA-256."""
    if not isinstance(data, (bytes, bytearray)):
        raise ValidationError("Media payload must be bytes.")
    raw = bytes(data)
    size = len(raw)
    if size <= 0:
        raise ValidationError("Uploaded file is empty (0 bytes).")

    limit = max_size_bytes
    if limit is None:
        env_limit = os.environ.get("MAX_UPLOAD_SIZE_BYTES", "").strip()
        limit = int(env_limit) if env_limit.isdigit() else DEFAULT_MAX_FILE_SIZE_BYTES
    if size > limit:
        raise ValidationError(f"File size {size} bytes exceeds maximum allowed {limit} bytes.")

    mime = (declared_mime or "").strip().lower()
    allowed = {m.lower() for m in allowed_mimes} if allowed_mimes else ALLOWED_IMAGE_MIMES
    if mime not in allowed:
        raise ValidationError(f"MIME type '{declared_mime}' is not allowed.")

    verify_magic_bytes(raw, mime)
    digest = compute_sha256(raw)
    ext = MIME_EXTENSION_MAP[mime]
    safe_original = sanitize_original_filename(original_filename, fallback_ext=ext)
    stored = generate_stored_filename(mime, digest)
    return ValidatedMediaPayload(
        original_filename=safe_original,
        stored_filename=stored,
        mime_type=mime,
        file_size_bytes=size,
        sha256_checksum=digest,
    )


def validate_site_slug(site_slug: str) -> str:
    """Validate a website slug used as a local subdirectory name."""
    cleaned = (site_slug or "").strip()
    if not SITE_SLUG_RE.match(cleaned):
        raise PathSecurityError(f"Invalid site folder slug: '{site_slug}'.")
    if cleaned.upper() in WINDOWS_RESERVED_NAMES:
        raise PathSecurityError(f"Reserved Windows name cannot be used as site folder: '{site_slug}'.")
    return cleaned


def _validate_relative_segment(segment: str) -> str:
    if not segment or "\x00" in segment:
        raise PathSecurityError("Empty or NUL-byte path segment is forbidden.")
    if segment.startswith(("\\\\", "//", "/", "\\")):
        raise PathSecurityError(f"Absolute or UNC path forbidden: '{segment}'.")
    if ":" in segment:
        raise PathSecurityError(f"Drive-letter or alternate data stream path forbidden: '{segment}'.")
    normalized = segment.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p != ""]
    if not parts:
        raise PathSecurityError("Empty relative path.")
    for part in parts:
        if part in (".", ".."):
            raise PathSecurityError(f"Path traversal segment '{part}' is forbidden.")
        if re.search(r"[\x00-\x1f<>:\"|?*]", part):
            raise PathSecurityError(f"Illegal character in path segment: '{part}'.")
        stem = part.split(".")[0].upper()
        if stem in WINDOWS_RESERVED_NAMES:
            raise PathSecurityError(f"Windows reserved filename forbidden: '{part}'.")
    return "/".join(parts)


def safe_resolve_under_root(root_dir: Path | str, *segments: str) -> Path:
    """Resolve relative path segments strictly inside root_dir, blocking traversal and symlink escapes."""
    root_resolved = Path(root_dir).resolve()
    clean_parts = [_validate_relative_segment(seg) for seg in segments]
    candidate = root_resolved.joinpath(*clean_parts)

    # Check existing components for symlinks escaping root
    probe = root_resolved
    for rel in clean_parts:
        for sub in rel.split("/"):
            probe = probe / sub
            if probe.exists() and probe.is_symlink():
                if not probe.resolve().is_relative_to(root_resolved):
                    raise PathSecurityError(f"Symlink escapes root directory: '{probe}'.")

    resolved = candidate.resolve()
    if resolved == root_resolved or not resolved.is_relative_to(root_resolved):
        raise PathSecurityError(f"Resolved path '{resolved}' escapes root '{root_resolved}'.")
    return resolved
