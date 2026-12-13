"""Dual-mode (LOCAL MODE and CLOUD MODE) authorized media display and streaming service."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from hybrid_storage.database import HybridStorageDatabase
from hybrid_storage.local_storage import LocalMediaStore
from hybrid_storage.security import AccessContext, ValidationError


RESPONSIVE_WIDTHS = (320, 640, 1024, 1600)


class MediaDisplayService:
    """Provides secure LOCAL MODE streaming and CLOUD MODE short-lived signed URLs."""

    def __init__(
        self,
        db: HybridStorageDatabase,
        local_store: LocalMediaStore,
        cloud_storage: Any,
        default_mode: Optional[str] = None,
        signed_url_ttl: int = 120,
    ) -> None:
        self.db = db
        self.local_store = local_store
        self.cloud_storage = cloud_storage
        env_mode = os.environ.get("STORAGE_DISPLAY_MODE", "").strip().lower()
        self.default_mode = (default_mode or env_mode or "cloud").lower()
        self.signed_url_ttl = signed_url_ttl

    def get_display_descriptor(
        self,
        ctx: AccessContext,
        media_file_id: str,
        mode: Optional[str] = None,
        expires_in: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Return safe display URLs without ever exposing raw Windows filesystem paths."""
        media = self.db.get_media_record(ctx, media_file_id)
        chosen_mode = (mode or self.default_mode).strip().lower()
        if chosen_mode not in {"local", "cloud"}:
            raise ValidationError(f"Unsupported storage display mode: '{chosen_mode}'.")

        ttl = expires_in or self.signed_url_ttl

        if chosen_mode == "local":
            rel_path = media.get("local_relative_path")
            site_folder = media.get("local_folder_name") or media.get("site_slug")
            if not rel_path or not self.local_store.file_exists(site_folder, rel_path):
                raise FileNotFoundError("Local media original is not yet synchronized on disk.")
            self.db.log_audit_event(
                action="media.display_local",
                resource_type="media_files",
                resource_id=media_file_id,
                outcome="allowed",
                site_id=media["site_id"],
                actor_profile_id=ctx.profile_id,
                actor_role=ctx.role,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            return {
                "media_file_id": media["id"],
                "site_slug": media["site_slug"],
                "storage_mode": "local",
                "original_filename": media["original_filename"],
                "mime_type": media["mime_type"],
                "file_size_bytes": media["file_size_bytes"],
                "sha256_checksum": media["sha256_checksum"],
                "url": f"/api/media/{media['id']}/content",
                "srcset": [
                    {"width": w, "url": f"/api/media/{media['id']}/content?width={w}"}
                    for w in RESPONSIVE_WIDTHS
                ],
            }

        delivery_path = media.get("cloud_delivery_path") or media.get("cloud_staging_path")
        if not delivery_path:
            raise FileNotFoundError("Cloud delivery copy is not available for this media record.")

        site = self.db.get_site(media["site_id"])
        bucket = (
            site["delivery_bucket"]
            if media.get("cloud_delivery_path") and site
            else (site["storage_bucket"] if site else "media-delivery")
        )
        base_signed = self.cloud_storage.create_signed_download_url(
            bucket=bucket,
            object_path=delivery_path,
            expires_in=ttl,
        )
        srcset: List[Dict[str, Any]] = []
        for width in RESPONSIVE_WIDTHS:
            variant = self.cloud_storage.create_signed_download_url(
                bucket=bucket,
                object_path=delivery_path,
                expires_in=ttl,
                transform={"width": width, "quality": 80},
            )
            srcset.append({"width": width, "url": variant.url})

        self.db.log_audit_event(
            action="media.display_cloud",
            resource_type="media_files",
            resource_id=media_file_id,
            outcome="allowed",
            site_id=media["site_id"],
            actor_profile_id=ctx.profile_id,
            actor_role=ctx.role,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        return {
            "media_file_id": media["id"],
            "site_slug": media["site_slug"],
            "storage_mode": "cloud",
            "original_filename": media["original_filename"],
            "mime_type": media["mime_type"],
            "file_size_bytes": media["file_size_bytes"],
            "sha256_checksum": media["sha256_checksum"],
            "url": base_signed.url,
            "expires_in": base_signed.expires_in,
            "srcset": srcset,
        }

    def stream_local_media(
        self,
        ctx: AccessContext,
        media_file_id: str,
    ) -> Tuple[bytes, str, str, str]:
        """Authorize caller and read local original bytes without disclosing raw disk paths."""
        media = self.db.get_media_record(ctx, media_file_id)
        rel_path = media.get("local_relative_path")
        site_folder = media.get("local_folder_name") or media.get("site_slug")
        if not rel_path:
            raise FileNotFoundError("Media file does not have a synchronized local copy.")

        data = self.local_store.read_bytes(
            site_slug=site_folder,
            relative_or_name=rel_path,
            expected_sha256=media["sha256_checksum"],
        )
        self.db.log_audit_event(
            action="media.stream_local",
            resource_type="media_files",
            resource_id=media_file_id,
            outcome="allowed",
            site_id=media["site_id"],
            actor_profile_id=ctx.profile_id,
            actor_role=ctx.role,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        return (
            data,
            str(media["mime_type"]),
            str(media["sha256_checksum"]),
            str(media["original_filename"]),
        )
