"""Outbound-HTTPS Windows Synchronization Agent for Hybrid Supabase + Local Media Storage."""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from hybrid_storage.database import HybridStorageDatabase, utc_now_iso
from hybrid_storage.local_storage import LocalMediaStore
from hybrid_storage.security import redact_secrets
from hybrid_storage.validation import compute_sha256
from windows_sync_agent.credentials import configure_agent_logging


AGENT_VERSION = "1.0.0"


class WindowsSyncAgent:
    """Polls Supabase for pending sync jobs over outbound HTTPS and saves verified originals to C:\\desi hood cars."""

    def __init__(
        self,
        db: HybridStorageDatabase,
        local_store: LocalMediaStore,
        cloud_storage: Any,
        agent_id: Optional[str] = None,
        poll_interval_seconds: Optional[int] = None,
        signed_url_ttl_seconds: Optional[int] = None,
        retry_delay_seconds: int = 30,
        health_file: Path | str | None = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.db = db
        self.local_store = local_store
        self.cloud_storage = cloud_storage
        self.agent_id = agent_id or os.environ.get("WINDOWS_SYNC_AGENT_ID") or f"win-{socket.gethostname()}"
        self.hostname = socket.gethostname()

        env_poll = os.environ.get("SYNC_POLL_INTERVAL_SECONDS", "").strip()
        self.poll_interval_seconds = max(
            1,
            int(poll_interval_seconds if poll_interval_seconds is not None else (env_poll or 30)),
        )
        env_ttl = os.environ.get("SIGNED_URL_TTL_SECONDS", "").strip()
        self.signed_url_ttl_seconds = max(
            15,
            int(signed_url_ttl_seconds if signed_url_ttl_seconds is not None else (env_ttl or 120)),
        )
        self.retry_delay_seconds = max(1, int(retry_delay_seconds))

        default_health = self.local_store.log_dir / "agent_health.json"
        self.health_file = Path(health_file) if health_file else default_health
        self.logger = logger or configure_agent_logging()

        self._stop_event = threading.Event()
        self._last_sync_at: Optional[str] = None
        self._last_error: Optional[str] = None
        self._status: str = "initialized"
        self._transfers_succeeded = 0
        self._transfers_failed = 0
        self._duplicates_skipped = 0

    def request_shutdown(self) -> None:
        """Trigger graceful shutdown after current job finishes."""
        self.logger.info("Shutdown requested for WindowsSyncAgent '%s'.", self.agent_id)
        self._stop_event.set()

    def install_signal_handlers(self) -> None:
        def _handler(signum, _frame) -> None:
            self.logger.info("Received signal %s; initiating graceful shutdown.", signum)
            self.request_shutdown()

        signal.signal(signal.SIGINT, _handler)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _handler)
        if hasattr(signal, "SIGBREAK"):
            signal.signal(signal.SIGBREAK, _handler)

    def _disk_free_bytes(self) -> int:
        try:
            self.local_store.ensure_root()
            return int(shutil.disk_usage(self.local_store.root_dir).free)
        except OSError:
            return 0

    def _write_local_health(self, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        usage = self.local_store.get_storage_usage()
        payload = redact_secrets(
            {
                "agent_id": self.agent_id,
                "hostname": self.hostname,
                "version": AGENT_VERSION,
                "status": self._status,
                "poll_interval_seconds": self.poll_interval_seconds,
                "last_poll_at": utc_now_iso(),
                "last_sync_at": self._last_sync_at,
                "last_error": self._last_error,
                "local_storage_bytes": usage["total_bytes"],
                "local_file_count": usage["file_count"],
                "disk_free_bytes": self._disk_free_bytes(),
                "transfers_succeeded": self._transfers_succeeded,
                "transfers_failed": self._transfers_failed,
                "duplicates_skipped": self._duplicates_skipped,
                **(extra or {}),
            }
        )
        try:
            self.health_file.parent.mkdir(parents=True, exist_ok=True)
            self.health_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            self.logger.warning("Could not write local health file: %s", exc)
        return payload

    def get_health_status(self) -> Dict[str, Any]:
        if self.health_file.is_file():
            try:
                return json.loads(self.health_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
        return self._write_local_health()

    def _find_existing_local_match(self, site_folder: str, stored_filename: str, expected_sha: str) -> Optional[str]:
        """Avoid duplicate downloads when an identical verified file already exists locally."""
        candidate_rel = f"{site_folder}/{stored_filename}"
        if self.local_store.verify_file_checksum(site_folder, stored_filename, expected_sha):
            return candidate_rel
        for existing_path in self.local_store.list_site_files(site_folder):
            if self.local_store.verify_file_checksum(site_folder, existing_path.name, expected_sha):
                return f"{site_folder}/{existing_path.name}"
        return None

    def poll_once(self, batch_size: int = 10, site_slug: Optional[str] = None) -> Dict[str, Any]:
        """Poll for pending jobs, download via short-lived signed URL, verify SHA-256, and save locally."""
        self.local_store.ensure_root()
        processed = 0
        succeeded = 0
        failed = 0
        skipped_duplicates = 0

        try:
            jobs = self.db.claim_pending_sync_jobs(self.agent_id, limit=batch_size, site_slug=site_slug)
        except Exception as exc:
            self._status = "offline"
            self._last_error = redact_secrets(str(exc))
            self.logger.warning("Database unreachable during poll (offline mode): %s", self._last_error)
            health = self._write_local_health({"pending_jobs_seen": 0})
            return {"status": "offline", "processed": 0, "succeeded": 0, "failed": 0, "health": health}

        for job in jobs:
            if self._stop_event.is_set():
                # Re-queue unclaimed work safely if shutting down before processing
                self.db.mark_sync_job_failed(
                    job["id"],
                    job["media_file_id"],
                    "Agent shutdown requested before transfer started.",
                    retry_delay_seconds=1,
                )
                break

            processed += 1
            site_id = job["site_id"]
            site_folder = job["local_folder_name"]
            media_id = job["media_file_id"]
            stored_filename = job["stored_filename"]
            expected_sha = str(job["sha256_checksum"]).lower()

            try:
                existing_rel = self._find_existing_local_match(site_folder, stored_filename, expected_sha)
                if existing_rel:
                    self.db.mark_sync_job_completed(job["id"], media_id, existing_rel, self.agent_id)
                    self.db.log_upload_event(
                        site_id=site_id,
                        media_file_id=media_id,
                        source_mode="sync_agent",
                        event_type="cloud_to_local_sync",
                        status="duplicate",
                        sha256_checksum=expected_sha,
                        details={"note": "Skipped duplicate download; local verified file already exists."},
                    )
                    self._duplicates_skipped += 1
                    skipped_duplicates += 1
                    succeeded += 1
                    self._last_sync_at = utc_now_iso()
                    continue

                site_row = self.db.get_site(site_id)
                staging_bucket = site_row["storage_bucket"] if site_row else "media-staging"
                object_path = job.get("cloud_staging_path") or job.get("cloud_delivery_path")
                if not object_path:
                    raise ValueError(f"Media record '{media_id}' has no cloud staging or delivery path.")

                signed = self.cloud_storage.create_signed_download_url(
                    bucket=staging_bucket,
                    object_path=object_path,
                    expires_in=self.signed_url_ttl_seconds,
                )
                downloaded_bytes = self.cloud_storage.download_from_signed_url(signed.url)
                actual_sha = compute_sha256(downloaded_bytes)
                if actual_sha != expected_sha:
                    raise ValueError(
                        f"Checksum verification failed for media '{media_id}': "
                        f"expected {expected_sha}, got {actual_sha}."
                    )

                saved = self.local_store.save_bytes(
                    site_slug=site_folder,
                    stored_filename=stored_filename,
                    data=downloaded_bytes,
                    expected_sha256=expected_sha,
                )

                self.db.mark_sync_job_completed(
                    job_id=job["id"],
                    media_file_id=media_id,
                    local_relative_path=saved["relative_path"],
                    agent_id=self.agent_id,
                )
                self.db.log_upload_event(
                    site_id=site_id,
                    media_file_id=media_id,
                    source_mode="sync_agent",
                    event_type="cloud_to_local_sync",
                    status="succeeded",
                    file_size_bytes=len(downloaded_bytes),
                    sha256_checksum=actual_sha,
                )
                self.db.log_audit_event(
                    action="sync.cloud_to_local",
                    resource_type="media_sync_jobs",
                    resource_id=job["id"],
                    outcome="allowed",
                    site_id=site_id,
                    actor_role="sync_agent",
                    details={"media_file_id": media_id, "sha256": actual_sha},
                )
                self._transfers_succeeded += 1
                succeeded += 1
                self._last_sync_at = utc_now_iso()
                self._last_error = None
                self.logger.info("Synced media '%s' for site '%s'.", media_id, job["site_slug"])
            except Exception as exc:
                is_offline = isinstance(exc, (ConnectionError, TimeoutError, OSError))
                retry_delay = min(5, self.retry_delay_seconds) if is_offline else self.retry_delay_seconds
                safe_err = redact_secrets(str(exc))
                new_status = self.db.mark_sync_job_failed(
                    job["id"],
                    media_id,
                    safe_err,
                    retry_delay_seconds=retry_delay,
                )
                self.db.log_upload_event(
                    site_id=site_id,
                    media_file_id=media_id,
                    source_mode="sync_agent",
                    event_type="cloud_to_local_sync",
                    status="failed",
                    details={"error": safe_err, "job_status": new_status},
                )
                self._transfers_failed += 1
                failed += 1
                self._last_error = safe_err
                self._status = "offline" if is_offline else "degraded"
                self.logger.error("Sync failed for job '%s': %s", job["id"], safe_err)

        if failed == 0:
            self._status = "online"
            self._last_error = None

        usage = self.local_store.get_storage_usage()
        try:
            self.db.upsert_agent_heartbeat(
                agent_id=self.agent_id,
                hostname=self.hostname,
                status=self._status,
                poll_interval_seconds=self.poll_interval_seconds,
                last_sync_at=self._last_sync_at,
                pending_jobs_seen=len(jobs),
                local_storage_bytes=usage["total_bytes"],
                disk_free_bytes=self._disk_free_bytes(),
                last_error=self._last_error,
                version=AGENT_VERSION,
            )
        except Exception as exc:
            self._status = "offline"
            self._last_error = redact_secrets(str(exc))

        health = self._write_local_health({"pending_jobs_seen": len(jobs)})
        return {
            "status": self._status,
            "processed": processed,
            "succeeded": succeeded,
            "failed": failed,
            "duplicates_skipped": skipped_duplicates,
            "health": health,
        }

    def run_forever(self, max_cycles: Optional[int] = None) -> None:
        """Continuously poll until graceful shutdown or optional max_cycles."""
        self.install_signal_handlers()
        cycles = 0
        self.logger.info(
            "Starting WindowsSyncAgent '%s' (poll=%ss, root=%s).",
            self.agent_id,
            self.poll_interval_seconds,
            self.local_store.root_dir,
        )
        while not self._stop_event.is_set():
            self.poll_once()
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            self._stop_event.wait(timeout=self.poll_interval_seconds)

        self._status = "offline"
        self._write_local_health({"shutdown_at": utc_now_iso()})
        self.logger.info("WindowsSyncAgent '%s' stopped cleanly.", self.agent_id)
