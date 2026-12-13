"""Online and local photo upload orchestration with validation, dedup, rate limiting, and audit logs."""

from __future__ import annotations

from typing import Any, Dict, Optional

from hybrid_storage.database import HybridStorageDatabase
from hybrid_storage.local_storage import LocalMediaStore
from hybrid_storage.security import (
    AccessContext,
    AuthorizationError,
    AuthorizationService,
    DuplicateMediaError,
    RateLimitExceededError,
    SlidingWindowRateLimiter,
    ValidationError,
)
from hybrid_storage.validation import validate_media_bytes


class HybridMediaService:
    """Coordinates consumer registration, local uploads, and cloud-staged online uploads."""

    def __init__(
        self,
        db: HybridStorageDatabase,
        local_store: LocalMediaStore,
        cloud_storage: Any,
        rate_limiter: Optional[SlidingWindowRateLimiter] = None,
    ) -> None:
        self.db = db
        self.local_store = local_store
        self.cloud_storage = cloud_storage
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter(max_requests=60, window_seconds=60)

    def _consume_rate_limit(self, ctx: AccessContext, action: str, site_id: str) -> None:
        key = f"{action}:{site_id}:{ctx.profile_id}:{ctx.ip_address}"
        try:
            self.rate_limiter.check_and_consume(key)
        except RateLimitExceededError as exc:
            self.db.log_audit_event(
                action=action,
                resource_type="rate_limit",
                outcome="denied",
                site_id=site_id,
                actor_profile_id=ctx.profile_id,
                actor_role=ctx.role,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                details={"reason": str(exc)},
            )
            raise

    def register_consumer(
        self,
        ctx: AccessContext,
        site_slug: str,
        full_name: str,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        user_profile_id: Optional[str] = None,
        customer_type: str = "consumer",
        contains_phi: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        AuthorizationService.require_authenticated(ctx)
        site = self.db.get_site_by_slug(site_slug)
        if not site:
            raise ValidationError(f"Unknown website slug: '{site_slug}'.")
        return self.db.register_customer(
            ctx=ctx,
            site_id=site["id"],
            full_name=full_name,
            email=email,
            phone=phone,
            user_profile_id=user_profile_id,
            customer_type=customer_type,
            contains_phi=contains_phi,
            metadata=metadata,
        )

    def _resolve_customer_for_upload(
        self,
        ctx: AccessContext,
        site_id: str,
        customer_id: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        if not customer_id:
            return None
        customer = self.db.get_customer(ctx, customer_id)
        if customer["site_id"] != site_id:
            raise AuthorizationError("Customer belongs to a different website.")
        return customer

    def upload_local_photo(
        self,
        ctx: AccessContext,
        site_slug: str,
        original_filename: str,
        content_bytes: bytes,
        declared_mime: str,
        customer_id: Optional[str] = None,
        is_sensitive_medical: bool = False,
        sync_cloud_copy: bool = True,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        actor = AuthorizationService.require_authenticated(ctx)
        site = self.db.get_site_by_slug(site_slug)
        if not site:
            raise ValidationError(f"Unknown website slug: '{site_slug}'.")
        site_id = site["id"]

        customer = self._resolve_customer_for_upload(actor, site_id, customer_id)
        AuthorizationService.assert_media_upload(
            actor,
            site_id,
            customer_row=customer,
            is_sensitive_medical=is_sensitive_medical,
        )
        self._consume_rate_limit(actor, "media.upload_local", site_id)

        try:
            validated = validate_media_bytes(original_filename, content_bytes, declared_mime)
        except ValidationError as exc:
            self.db.log_upload_event(
                site_id=site_id,
                source_mode="local",
                event_type="local_upload",
                status="rejected",
                actor_profile_id=actor.profile_id,
                client_ip=actor.ip_address,
                file_size_bytes=len(content_bytes) if isinstance(content_bytes, (bytes, bytearray)) else None,
                details={"reason": str(exc)},
            )
            raise

        existing = self.db.find_media_by_checksum(site_id, validated.sha256_checksum)
        if existing:
            self.db.log_upload_event(
                site_id=site_id,
                media_file_id=existing["id"],
                source_mode="local",
                event_type="local_upload",
                status="duplicate",
                actor_profile_id=actor.profile_id,
                client_ip=actor.ip_address,
                file_size_bytes=validated.file_size_bytes,
                sha256_checksum=validated.sha256_checksum,
            )
            raise DuplicateMediaError(
                f"Duplicate photo for site '{site_slug}' (existing media_id={existing['id']})."
            )

        saved = self.local_store.save_bytes(
            site_slug=site["local_folder_name"],
            stored_filename=validated.stored_filename,
            data=content_bytes,
            expected_sha256=validated.sha256_checksum,
        )

        delivery_path: Optional[str] = None
        storage_status = "local_only"
        if sync_cloud_copy and self.cloud_storage and self.cloud_storage.is_configured():
            obj_path = f"{site_slug}/{validated.stored_filename}"
            try:
                self.cloud_storage.upload_object(
                    bucket=site["delivery_bucket"],
                    object_path=obj_path,
                    data=content_bytes,
                    content_type=validated.mime_type,
                    upsert=False,
                )
                delivery_path = obj_path
                storage_status = "synced"
            except Exception:
                storage_status = "local_only"

        media = self.db.create_media_record(
            site_id=site_id,
            customer_id=customer_id,
            uploaded_by=actor.profile_id,
            original_filename=validated.original_filename,
            stored_filename=validated.stored_filename,
            mime_type=validated.mime_type,
            file_size_bytes=validated.file_size_bytes,
            sha256_checksum=validated.sha256_checksum,
            source_mode="local",
            storage_status=storage_status,
            cloud_delivery_path=delivery_path,
            local_relative_path=saved["relative_path"],
            is_sensitive_medical=is_sensitive_medical or bool(site.get("is_sensitive_medical")),
            metadata=metadata,
        )
        self.db.log_upload_event(
            site_id=site_id,
            media_file_id=media["id"],
            source_mode="local",
            event_type="local_upload",
            status="succeeded",
            actor_profile_id=actor.profile_id,
            client_ip=actor.ip_address,
            file_size_bytes=validated.file_size_bytes,
            sha256_checksum=validated.sha256_checksum,
        )
        self.db.log_audit_event(
            action="media.upload_local",
            resource_type="media_files",
            resource_id=media["id"],
            outcome="allowed",
            site_id=site_id,
            actor_profile_id=actor.profile_id,
            actor_role=actor.role,
            ip_address=actor.ip_address,
            user_agent=actor.user_agent,
            details={"storage_status": storage_status},
        )
        return {"media_file": media, "local_relative_path": saved["relative_path"]}

    def upload_online_photo(
        self,
        ctx: AccessContext,
        site_slug: str,
        original_filename: str,
        content_bytes: bytes,
        declared_mime: str,
        customer_id: Optional[str] = None,
        is_sensitive_medical: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Stage online upload in private Supabase Storage and enqueue a Windows sync job."""
        actor = AuthorizationService.require_authenticated(ctx)
        site = self.db.get_site_by_slug(site_slug)
        if not site:
            raise ValidationError(f"Unknown website slug: '{site_slug}'.")
        site_id = site["id"]

        customer = self._resolve_customer_for_upload(actor, site_id, customer_id)
        AuthorizationService.assert_media_upload(
            actor,
            site_id,
            customer_row=customer,
            is_sensitive_medical=is_sensitive_medical,
        )
        self._consume_rate_limit(actor, "media.upload_online", site_id)

        try:
            validated = validate_media_bytes(original_filename, content_bytes, declared_mime)
        except ValidationError as exc:
            self.db.log_upload_event(
                site_id=site_id,
                source_mode="online",
                event_type="online_upload",
                status="rejected",
                actor_profile_id=actor.profile_id,
                client_ip=actor.ip_address,
                file_size_bytes=len(content_bytes) if isinstance(content_bytes, (bytes, bytearray)) else None,
                details={"reason": str(exc)},
            )
            raise

        existing = self.db.find_media_by_checksum(site_id, validated.sha256_checksum)
        if existing:
            self.db.log_upload_event(
                site_id=site_id,
                media_file_id=existing["id"],
                source_mode="online",
                event_type="online_upload",
                status="duplicate",
                actor_profile_id=actor.profile_id,
                client_ip=actor.ip_address,
                file_size_bytes=validated.file_size_bytes,
                sha256_checksum=validated.sha256_checksum,
            )
            raise DuplicateMediaError(
                f"Duplicate photo for site '{site_slug}' (existing media_id={existing['id']})."
            )

        object_path = f"{site_slug}/{validated.stored_filename}"
        staging_bucket = site["storage_bucket"]
        delivery_bucket = site["delivery_bucket"]

        try:
            self.cloud_storage.upload_object(
                bucket=staging_bucket,
                object_path=object_path,
                data=content_bytes,
                content_type=validated.mime_type,
                upsert=False,
            )
            self.cloud_storage.upload_object(
                bucket=delivery_bucket,
                object_path=object_path,
                data=content_bytes,
                content_type=validated.mime_type,
                upsert=False,
            )
        except Exception as exc:
            self.db.log_upload_event(
                site_id=site_id,
                source_mode="online",
                event_type="online_upload",
                status="failed",
                actor_profile_id=actor.profile_id,
                client_ip=actor.ip_address,
                file_size_bytes=validated.file_size_bytes,
                sha256_checksum=validated.sha256_checksum,
                details={"reason": str(exc)},
            )
            raise

        media = self.db.create_media_record(
            site_id=site_id,
            customer_id=customer_id,
            uploaded_by=actor.profile_id,
            original_filename=validated.original_filename,
            stored_filename=validated.stored_filename,
            mime_type=validated.mime_type,
            file_size_bytes=validated.file_size_bytes,
            sha256_checksum=validated.sha256_checksum,
            source_mode="online",
            storage_status="staged",
            cloud_staging_path=object_path,
            cloud_delivery_path=object_path,
            local_relative_path=None,
            is_sensitive_medical=is_sensitive_medical or bool(site.get("is_sensitive_medical")),
            metadata=metadata,
        )
        sync_job = self.db.create_sync_job(
            site_id=site_id,
            media_file_id=media["id"],
            direction="cloud_to_local",
        )
        self.db.log_upload_event(
            site_id=site_id,
            media_file_id=media["id"],
            source_mode="online",
            event_type="online_upload",
            status="succeeded",
            actor_profile_id=actor.profile_id,
            client_ip=actor.ip_address,
            file_size_bytes=validated.file_size_bytes,
            sha256_checksum=validated.sha256_checksum,
        )
        self.db.log_audit_event(
            action="media.upload_online",
            resource_type="media_files",
            resource_id=media["id"],
            outcome="allowed",
            site_id=site_id,
            actor_profile_id=actor.profile_id,
            actor_role=actor.role,
            ip_address=actor.ip_address,
            user_agent=actor.user_agent,
            details={"sync_job_id": sync_job["id"]},
        )
        return {"media_file": media, "sync_job": sync_job}
