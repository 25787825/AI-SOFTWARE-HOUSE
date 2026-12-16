"""Comprehensive automated tests for Hybrid Supabase Database + Windows Local Media Storage.

Covers all 11 required test areas using synthetic test data in isolated temporary directories.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from core.config_loader import REPO_ROOT, load_business_config
from dashboard.server import create_server
from database.db import BusinessDatabase
from hybrid_storage.backup import BackupManager
from hybrid_storage.database import HybridStorageDatabase
from hybrid_storage.local_storage import LocalMediaStore
from hybrid_storage.media_display import MediaDisplayService
from hybrid_storage.security import (
    AccessContext,
    AuthorizationError,
    DuplicateMediaError,
    LocalSessionTokenManager,
    MedicalAccessDeniedError,
    PathSecurityError,
    RateLimitExceededError,
    RetentionProtectedError,
    SecretRedactingFilter,
    SiteIsolationError,
    SlidingWindowRateLimiter,
    ValidationError,
    redact_secrets,
)
from hybrid_storage.supabase_storage import InMemorySupabaseStorage
from hybrid_storage.upload_service import HybridMediaService
from hybrid_storage.validation import safe_resolve_under_root
from windows_sync_agent.agent import WindowsSyncAgent


# Synthetic valid image binaries (strictly non-production test fixtures)
TEST_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
TEST_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x00IEND\xaeB`\x82"
TEST_WEBP_BYTES = b"RIFF\x18\x00\x00\x00WEBP" + b"\x00" * 16


class TestHybridStorageSystem(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.local_root = self.tmp_path / "desi_hood_cars_test_root"
        self.backup_root = self.tmp_path / "backups"
        self.db_path = self.tmp_path / "hybrid_storage.db"

        self.db = HybridStorageDatabase(db_path=self.db_path, database_url="")
        self.db.apply_migrations()
        self.local_store = LocalMediaStore(root_dir=self.local_root)
        self.cloud = InMemorySupabaseStorage()
        self.service = HybridMediaService(self.db, self.local_store, self.cloud)
        self.display = MediaDisplayService(self.db, self.local_store, self.cloud)
        self.backups = BackupManager(self.db, self.local_store, backup_root=self.backup_root)

        self.cars_site = self.db.get_site_by_slug("desi-hood-cars")
        self.school_site = self.db.get_site_by_slug("shining-stars-pre-school")
        self.assertIsNotNone(self.cars_site)
        self.assertIsNotNone(self.school_site)

        self.cars_consumer_profile = self.db.create_user_profile(
            site_id=self.cars_site["id"],
            email="dealer1@example.test",
            full_name="Test Car Dealer",
            role="consumer",
        )
        self.cars_other_consumer_profile = self.db.create_user_profile(
            site_id=self.cars_site["id"],
            email="dealer2@example.test",
            full_name="Other Car Dealer",
            role="consumer",
        )
        self.school_consumer_profile = self.db.create_user_profile(
            site_id=self.school_site["id"],
            email="parent1@example.test",
            full_name="Test Parent",
            role="consumer",
        )
        self.cars_admin_profile = self.db.create_user_profile(
            site_id=self.cars_site["id"],
            email="admin@cars.example.test",
            full_name="Cars Admin",
            role="admin",
        )

        self.cars_ctx = AccessContext(
            profile_id=self.cars_consumer_profile["id"],
            site_id=self.cars_site["id"],
            role="consumer",
        )
        self.cars_other_ctx = AccessContext(
            profile_id=self.cars_other_consumer_profile["id"],
            site_id=self.cars_site["id"],
            role="consumer",
        )
        self.school_ctx = AccessContext(
            profile_id=self.school_consumer_profile["id"],
            site_id=self.school_site["id"],
            role="consumer",
        )
        self.cars_admin_ctx = AccessContext(
            profile_id=self.cars_admin_profile["id"],
            site_id=self.cars_site["id"],
            role="admin",
        )

    def tearDown(self) -> None:
        self.db.close()
        self.tmp_dir.cleanup()

    # 1. Consumer registration & database storage
    def test_01_consumer_registration_and_database_storage(self) -> None:
        status = self.db.get_connection_status()
        self.assertTrue(status["all_tables_present"])
        self.assertEqual(len(status["tables_present"]), 10)

        customer = self.service.register_consumer(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            full_name="Synthetic Dealer Ltd",
            email="dealer1@example.test",
            phone="+92-300-0000001",
            user_profile_id=self.cars_consumer_profile["id"],
        )
        self.assertEqual(customer["site_id"], self.cars_site["id"])
        self.assertTrue(customer["created_at"])
        self.assertTrue(customer["updated_at"])

        fetched = self.db.get_customer(self.cars_ctx, customer["id"])
        self.assertEqual(fetched["full_name"], "Synthetic Dealer Ltd")

    # 2. Local photo uploads
    def test_02_local_photo_upload_metadata_checksum_and_no_overwrite(self) -> None:
        customer = self.service.register_consumer(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            full_name="Local Uploader",
            user_profile_id=self.cars_consumer_profile["id"],
        )
        res = self.service.upload_local_photo(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            original_filename=r"C:\fakepath\My Car Photo!.jpg",
            content_bytes=TEST_JPEG_BYTES,
            declared_mime="image/jpeg",
            customer_id=customer["id"],
        )
        media = res["media_file"]
        self.assertEqual(media["original_filename"], "My Car Photo!.jpg")
        self.assertNotEqual(media["stored_filename"], media["original_filename"])
        self.assertEqual(len(media["sha256_checksum"]), 64)
        self.assertTrue(media["local_relative_path"].startswith("desi-hood-cars/"))
        self.assertTrue(self.local_store.file_exists("desi-hood-cars", media["stored_filename"]))
        self.assertEqual(media["storage_status"], "synced")

        # Direct LocalMediaStore non-overwrite guarantee
        with self.assertRaises(FileExistsError):
            self.local_store.save_bytes("desi-hood-cars", media["stored_filename"], TEST_JPEG_BYTES)

    # 3 & 4. Online photo upload + Cloud-to-local synchronization + checksum verification
    def test_03_04_online_upload_and_cloud_to_local_sync(self) -> None:
        customer = self.service.register_consumer(
            ctx=self.school_ctx,
            site_slug="shining-stars-pre-school",
            full_name="Online Parent",
            user_profile_id=self.school_consumer_profile["id"],
        )
        uploaded = self.service.upload_online_photo(
            ctx=self.school_ctx,
            site_slug="shining-stars-pre-school",
            original_filename="classroom_event.png",
            content_bytes=TEST_PNG_BYTES,
            declared_mime="image/png",
            customer_id=customer["id"],
        )
        media = uploaded["media_file"]
        job = uploaded["sync_job"]
        self.assertEqual(media["storage_status"], "staged")
        self.assertEqual(job["status"], "pending")
        self.assertTrue(self.cloud.object_exists("media-staging", media["cloud_staging_path"]))
        self.assertTrue(self.cloud.object_exists("media-delivery", media["cloud_delivery_path"]))

        agent = WindowsSyncAgent(
            db=self.db,
            local_store=self.local_store,
            cloud_storage=self.cloud,
            agent_id="test-win-agent",
            poll_interval_seconds=5,
            retry_delay_seconds=1,
        )
        poll_res = agent.poll_once()
        self.assertEqual(poll_res["status"], "online")
        self.assertEqual(poll_res["succeeded"], 1)

        synced_media = self.db.get_media_record(self.school_ctx, media["id"])
        self.assertEqual(synced_media["storage_status"], "synced")
        self.assertTrue(self.local_store.file_exists("shining-stars-pre-school", synced_media["stored_filename"]))
        # Cloud delivery copy must remain intact
        self.assertTrue(self.cloud.object_exists("media-delivery", synced_media["cloud_delivery_path"]))

        # Verify corrupted download fails checksum check and triggers retry scheduling
        self.cloud.corrupt_next_download = True
        uploaded2 = self.service.upload_online_photo(
            ctx=self.school_ctx,
            site_slug="shining-stars-pre-school",
            original_filename="corrupt_test.webp",
            content_bytes=TEST_WEBP_BYTES,
            declared_mime="image/webp",
        )
        fail_res = agent.poll_once()
        self.assertEqual(fail_res["failed"], 1)
        still_staged = self.db.get_media_record(self.school_ctx, uploaded2["media_file"]["id"])
        self.assertEqual(still_staged["storage_status"], "staged")

    # 5. PC offline and reconnect scenarios
    def test_05_pc_offline_and_reconnect_resumes_pending_jobs(self) -> None:
        uploaded = self.service.upload_online_photo(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            original_filename="offline_car.jpg",
            content_bytes=TEST_JPEG_BYTES,
            declared_mime="image/jpeg",
        )
        agent = WindowsSyncAgent(
            db=self.db,
            local_store=self.local_store,
            cloud_storage=self.cloud,
            agent_id="offline-test-agent",
            retry_delay_seconds=1,
        )

        # Simulate offline PC
        self.cloud.offline = True
        offline_res = agent.poll_once()
        self.assertEqual(offline_res["status"], "offline")
        self.assertEqual(offline_res["failed"], 1)
        self.assertFalse(
            self.local_store.file_exists("desi-hood-cars", uploaded["media_file"]["stored_filename"])
        )

        # Wait past retry backoff (1s) and reconnect
        time.sleep(1.2)
        self.cloud.offline = False
        reconnect_res = agent.poll_once()
        self.assertEqual(reconnect_res["status"], "online")
        self.assertEqual(reconnect_res["succeeded"], 1)
        self.assertTrue(
            self.local_store.file_exists("desi-hood-cars", uploaded["media_file"]["stored_filename"])
        )

    # 6. Duplicate file detection
    def test_06_duplicate_file_detection_and_sync_dedup(self) -> None:
        self.service.upload_online_photo(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            original_filename="car_front.jpg",
            content_bytes=TEST_JPEG_BYTES,
            declared_mime="image/jpeg",
        )
        with self.assertRaises(DuplicateMediaError):
            self.service.upload_online_photo(
                ctx=self.cars_ctx,
                site_slug="desi-hood-cars",
                original_filename="car_front_copy.jpg",
                content_bytes=TEST_JPEG_BYTES,
                declared_mime="image/jpeg",
            )

        # Same bytes are allowed on a separate website (website isolation)
        school_upload = self.service.upload_online_photo(
            ctx=self.school_ctx,
            site_slug="shining-stars-pre-school",
            original_filename="school_copy.jpg",
            content_bytes=TEST_JPEG_BYTES,
            declared_mime="image/jpeg",
        )
        self.assertEqual(school_upload["media_file"]["site_id"], self.school_site["id"])

        # Avoid duplicate downloads if local file with identical SHA-256 already exists
        self.local_store.save_bytes(
            "shining-stars-pre-school",
            school_upload["media_file"]["stored_filename"],
            TEST_JPEG_BYTES,
        )
        agent = WindowsSyncAgent(self.db, self.local_store, self.cloud, agent_id="dedup-agent")
        before_dl = self.cloud.download_count
        res = agent.poll_once(site_slug="shining-stars-pre-school")
        self.assertEqual(res["duplicates_skipped"], 1)
        self.assertEqual(self.cloud.download_count, before_dl)

    # 7. File validation & path traversal security
    def test_07_file_validation_and_path_traversal_guards(self) -> None:
        # Spoofed PHP/script payload disguised as JPEG
        with self.assertRaises(ValidationError):
            self.service.upload_online_photo(
                ctx=self.cars_ctx,
                site_slug="desi-hood-cars",
                original_filename="evil.jpg",
                content_bytes=b"<?php system($_GET['cmd']); ?>",
                declared_mime="image/jpeg",
            )

        # Disallowed MIME type
        with self.assertRaises(ValidationError):
            self.service.upload_online_photo(
                ctx=self.cars_ctx,
                site_slug="desi-hood-cars",
                original_filename="script.exe",
                content_bytes=b"MZ\x90\x00",
                declared_mime="application/octet-stream",
            )

        # Empty file & oversized file
        with self.assertRaises(ValidationError):
            self.service.upload_online_photo(
                ctx=self.cars_ctx,
                site_slug="desi-hood-cars",
                original_filename="empty.png",
                content_bytes=b"",
                declared_mime="image/png",
            )

        with patch.dict(os.environ, {"MAX_UPLOAD_SIZE_BYTES": "16"}):
            with self.assertRaises(ValidationError):
                self.service.upload_online_photo(
                    ctx=self.cars_ctx,
                    site_slug="desi-hood-cars",
                    original_filename="too_big.png",
                    content_bytes=TEST_PNG_BYTES,
                    declared_mime="image/png",
                )

        # Path traversal, UNC, drive letter, NUL, Windows reserved names
        for bad_path in (
            r"..\..\Windows\System32\cmd.exe",
            "../secret.jpg",
            r"\\server\share\file.jpg",
            "C:\\desi hood cars\\evil.jpg",
            "CON.jpg",
            "NUL",
            "bad\x00name.jpg",
        ):
            with self.assertRaises(PathSecurityError):
                safe_resolve_under_root(self.local_root, "desi-hood-cars", bad_path)

    # 8. RLS, website data isolation, consumer isolation & medical PHI gates
    def test_08_website_isolation_consumer_isolation_and_medical_rls(self) -> None:
        cars_cust = self.service.register_consumer(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            full_name="Isolated Car Consumer",
            user_profile_id=self.cars_consumer_profile["id"],
        )
        cars_media = self.service.upload_local_photo(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            original_filename="private_car.jpg",
            content_bytes=TEST_JPEG_BYTES,
            declared_mime="image/jpeg",
            customer_id=cars_cust["id"],
        )["media_file"]

        # Cross-website consumer & admin blocked
        with self.assertRaises(SiteIsolationError):
            self.db.get_customer(self.school_ctx, cars_cust["id"])
        with self.assertRaises(SiteIsolationError):
            self.db.get_media_record(self.school_ctx, cars_media["id"])

        # Same-website different consumer blocked
        with self.assertRaises(AuthorizationError):
            self.db.get_customer(self.cars_other_ctx, cars_cust["id"])
        with self.assertRaises(AuthorizationError):
            self.db.get_media_record(self.cars_other_ctx, cars_media["id"])

        # Same-website admin allowed
        self.assertEqual(self.db.get_media_record(self.cars_admin_ctx, cars_media["id"])["id"], cars_media["id"])

        # Website list isolation in SQLite
        self.assertEqual(
            [s["slug"] for s in self.db.list_visible_sites(self.cars_ctx)],
            ["desi-hood-cars"],
        )
        self.assertEqual(
            [s["slug"] for s in self.db.list_visible_sites(self.school_ctx)],
            ["shining-stars-pre-school"],
        )

        # Sensitive medical/PHI gate requires MFA + medical permission
        med_site = self.db.register_site(
            slug="clinic-portal",
            name="Clinic Portal",
            site_type="Hospital and Medical Website",
            is_sensitive_medical=True,
        )
        med_staff = self.db.create_user_profile(
            site_id=med_site["id"],
            email="nurse@clinic.example.test",
            full_name="Clinic Staff",
            role="staff",
            mfa_verified=False,
        )
        no_mfa_ctx = AccessContext(
            profile_id=med_staff["id"],
            site_id=med_site["id"],
            role="staff",
            permissions={"medical.read", "medical.write"},
            mfa_verified=False,
        )
        with self.assertRaises(MedicalAccessDeniedError):
            self.service.register_consumer(
                ctx=no_mfa_ctx,
                site_slug="clinic-portal",
                full_name="Patient Zero",
                contains_phi=True,
            )

        mfa_no_perm_ctx = AccessContext(
            profile_id=med_staff["id"],
            site_id=med_site["id"],
            role="staff",
            permissions=set(),
            mfa_verified=True,
        )
        with self.assertRaises(MedicalAccessDeniedError):
            self.service.register_consumer(
                ctx=mfa_no_perm_ctx,
                site_slug="clinic-portal",
                full_name="Patient Zero",
                contains_phi=True,
            )

        authorized_med_ctx = AccessContext(
            profile_id=med_staff["id"],
            site_id=med_site["id"],
            role="staff",
            permissions={"medical.read", "medical.write"},
            mfa_verified=True,
        )
        patient = self.service.register_consumer(
            ctx=authorized_med_ctx,
            site_slug="clinic-portal",
            full_name="Patient Authorized",
            contains_phi=True,
        )
        self.assertTrue(patient["contains_phi"])

        # Optional live PostgreSQL RLS verification when TEST_DATABASE_URL is configured (e.g. CI)
        pg_url = os.environ.get("TEST_DATABASE_URL", "").strip()
        if pg_url:
            import uuid

            pg_db = HybridStorageDatabase(database_url=pg_url, strict_postgres=True)
            try:
                pg_db.apply_migrations()
                self.assertTrue(pg_db.get_connection_status()["all_tables_present"])
                self.assertTrue(pg_db.is_rls_enforced_for_role("hybrid_rls_user"))

                pg_cars = pg_db.get_site_by_slug("desi-hood-cars")
                pg_school = pg_db.get_site_by_slug("shining-stars-pre-school")
                self.assertIsNotNone(pg_cars)
                self.assertIsNotNone(pg_school)

                # Unauthenticated / anonymous RLS session sees zero websites (default-deny)
                with pg_db._connect(set_owner_context=False) as conn:
                    anon_visible = conn.execute("SELECT slug FROM sites").fetchall()
                    self.assertEqual(anon_visible, [])

                    # Consumer scoped to desi-hood-cars sees ONLY desi-hood-cars
                    conn.execute("SELECT set_config('app.current_role', 'consumer', true)")
                    conn.execute("SELECT set_config('app.current_site_id', ?, true)", (pg_cars["id"],))
                    visible = conn.execute("SELECT slug FROM sites ORDER BY slug ASC").fetchall()
                    self.assertEqual([r["slug"] for r in visible], ["desi-hood-cars"])

                # Verify list_visible_sites and customer/medical RLS on live PostgreSQL
                suffix = uuid.uuid4().hex[:8]
                c1_prof = pg_db.create_user_profile(
                    site_id=pg_cars["id"],
                    email=f"pg-car1-{suffix}@example.test",
                    full_name="PG Car Consumer 1",
                    role="consumer",
                )
                c2_prof = pg_db.create_user_profile(
                    site_id=pg_cars["id"],
                    email=f"pg-car2-{suffix}@example.test",
                    full_name="PG Car Consumer 2",
                    role="consumer",
                )
                s1_prof = pg_db.create_user_profile(
                    site_id=pg_school["id"],
                    email=f"pg-school1-{suffix}@example.test",
                    full_name="PG School Consumer 1",
                    role="consumer",
                )
                c1_ctx = AccessContext(profile_id=c1_prof["id"], site_id=pg_cars["id"], role="consumer")
                c2_ctx = AccessContext(profile_id=c2_prof["id"], site_id=pg_cars["id"], role="consumer")
                s1_ctx = AccessContext(profile_id=s1_prof["id"], site_id=pg_school["id"], role="consumer")

                self.assertEqual(
                    [s["slug"] for s in pg_db.list_visible_sites(c1_ctx)],
                    ["desi-hood-cars"],
                )
                self.assertEqual(
                    [s["slug"] for s in pg_db.list_visible_sites(s1_ctx)],
                    ["shining-stars-pre-school"],
                )

                pg_c1 = pg_db.register_customer(
                    ctx=c1_ctx,
                    site_id=pg_cars["id"],
                    full_name="PG Isolated Car Buyer 1",
                    user_profile_id=c1_prof["id"],
                )
                pg_c2 = pg_db.register_customer(
                    ctx=c2_ctx,
                    site_id=pg_cars["id"],
                    full_name="PG Isolated Car Buyer 2",
                    user_profile_id=c2_prof["id"],
                )
                pg_s1 = pg_db.register_customer(
                    ctx=s1_ctx,
                    site_id=pg_school["id"],
                    full_name="PG Isolated School Parent 1",
                    user_profile_id=s1_prof["id"],
                )

                # Under real PostgreSQL RLS, c1 sees only pg_c1 (never pg_c2 or pg_s1)
                with pg_db.rls_session(c1_ctx) as conn:
                    rows = conn.execute(
                        "SELECT id FROM customers WHERE id IN (?, ?, ?)",
                        (pg_c1["id"], pg_c2["id"], pg_s1["id"]),
                    ).fetchall()
                    self.assertEqual([r["id"] for r in rows], [pg_c1["id"]])

                # Medical PHI isolation under live PostgreSQL RLS
                pg_med_site = pg_db.register_site(
                    slug=f"clinic-pg-{suffix}",
                    name="PG Clinic Portal",
                    site_type="Hospital and Medical Website",
                    is_sensitive_medical=True,
                )
                pg_med_staff = pg_db.create_user_profile(
                    site_id=pg_med_site["id"],
                    email=f"pg-nurse-{suffix}@clinic.example.test",
                    full_name="PG Clinic Nurse",
                    role="staff",
                    mfa_verified=True,
                )
                pg_db.grant_permission(pg_med_site["id"], pg_med_staff["id"], "medical.read")
                pg_db.grant_permission(pg_med_site["id"], pg_med_staff["id"], "medical.write")

                med_no_mfa = AccessContext(
                    profile_id=pg_med_staff["id"],
                    site_id=pg_med_site["id"],
                    role="staff",
                    permissions={"medical.read", "medical.write"},
                    mfa_verified=False,
                )
                med_auth = AccessContext(
                    profile_id=pg_med_staff["id"],
                    site_id=pg_med_site["id"],
                    role="staff",
                    permissions={"medical.read", "medical.write"},
                    mfa_verified=True,
                )
                pg_patient = pg_db.register_customer(
                    ctx=med_auth,
                    site_id=pg_med_site["id"],
                    full_name="PG PHI Patient",
                    contains_phi=True,
                )

                with pg_db.rls_session(med_no_mfa) as conn:
                    phi_rows = conn.execute(
                        "SELECT id FROM customers WHERE id = ?",
                        (pg_patient["id"],),
                    ).fetchall()
                    self.assertEqual(phi_rows, [])

                with pg_db.rls_session(med_auth) as conn:
                    phi_rows = conn.execute(
                        "SELECT id FROM customers WHERE id = ?",
                        (pg_patient["id"],),
                    ).fetchall()
                    self.assertEqual([r["id"] for r in phi_rows], [pg_patient["id"]])
            finally:
                pg_db.close()

    # 9. Unauthorized access, rate limiting, retention & credential safety
    def test_09_unauthorized_access_rate_limits_retention_and_secret_safety(self) -> None:
        # Unauthenticated rejected
        anon_ctx = AccessContext(profile_id="", site_id="", role="anonymous", is_authenticated=False)
        with self.assertRaises(AuthorizationError):
            self.service.upload_online_photo(
                ctx=anon_ctx,
                site_slug="desi-hood-cars",
                original_filename="anon.jpg",
                content_bytes=TEST_JPEG_BYTES,
                declared_mime="image/jpeg",
            )

        # Rate limiter enforcement
        tight_limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=60)
        limited_svc = HybridMediaService(self.db, self.local_store, self.cloud, rate_limiter=tight_limiter)
        res = limited_svc.upload_local_photo(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            original_filename="first.jpg",
            content_bytes=TEST_JPEG_BYTES,
            declared_mime="image/jpeg",
        )
        with self.assertRaises(RateLimitExceededError):
            limited_svc.upload_local_photo(
                ctx=self.cars_ctx,
                site_slug="desi-hood-cars",
                original_filename="second.png",
                content_bytes=TEST_PNG_BYTES,
                declared_mime="image/png",
            )

        # Automatic deletion blocked
        with self.assertRaises(RetentionProtectedError):
            self.db.request_retention_soft_delete(self.cars_admin_ctx, res["media_file"]["id"], "auto cleanup")

        # Frontend code must never contain service-role credentials
        for frontend_file in (
            REPO_ROOT / "web_clients" / "supabase_media_client.js",
            REPO_ROOT / "dashboard" / "app.js",
            REPO_ROOT / "dashboard" / "index.html",
        ):
            content = frontend_file.read_text(encoding="utf-8")
            self.assertNotIn("SUPABASE_SERVICE_ROLE_KEY", content)
            self.assertNotIn("service_role", content.lower())

        # Logs and redaction filter must scrub secrets
        leaked = "SUPABASE_SERVICE_ROLE_KEY=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.sig1234567890"
        self.assertNotIn("sig1234567890", redact_secrets(leaked))
        rec = logging.LogRecord("test", logging.INFO, __file__, 1, leaked, (), None)
        SecretRedactingFilter().filter(rec)
        self.assertNotIn("sig1234567890", rec.msg)

    # 10. Backup & recovery
    def test_10_backup_and_verified_recovery(self) -> None:
        uploaded = self.service.upload_local_photo(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            original_filename="backup_target.png",
            content_bytes=TEST_PNG_BYTES,
            declared_mime="image/png",
        )
        media = uploaded["media_file"]

        local_bk = self.backups.create_local_media_backup(site_slug="desi-hood-cars")
        self.assertEqual(local_bk["status"], "succeeded")
        self.assertEqual(local_bk["file_count"], 1)

        db_bk = self.backups.create_database_backup()
        self.assertEqual(db_bk["status"], "succeeded")
        self.assertGreater(db_bk["row_count"], 0)

        # Simulate local file loss and restore from backup archive
        shutil.rmtree(self.local_root / "desi-hood-cars")
        self.assertFalse(self.local_store.file_exists("desi-hood-cars", media["stored_filename"]))

        rec_res = self.backups.verify_recovery(local_bk["backup_zip"], restore_target_dir=self.local_root)
        self.assertTrue(rec_res["recovery_verified"])
        self.assertEqual(rec_res["verified_files"], 1)
        self.assertTrue(
            self.local_store.verify_file_checksum("desi-hood-cars", media["stored_filename"], media["sha256_checksum"])
        )

    # 11. Storage monitoring dashboard, dual-mode display & secure local media HTTP API
    def test_11_dashboard_metrics_filters_and_secure_local_media_api(self) -> None:
        self.service.register_consumer(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            full_name="Dashboard Car Buyer",
            user_profile_id=self.cars_consumer_profile["id"],
        )
        local_res = self.service.upload_local_photo(
            ctx=self.cars_ctx,
            site_slug="desi-hood-cars",
            original_filename="showroom.jpg",
            content_bytes=TEST_JPEG_BYTES,
            declared_mime="image/jpeg",
        )
        self.service.upload_online_photo(
            ctx=self.school_ctx,
            site_slug="shining-stars-pre-school",
            original_filename="school_banner.png",
            content_bytes=TEST_PNG_BYTES,
            declared_mime="image/png",
        )

        # Local display descriptor never exposes raw C:\ or local_root paths
        local_desc = self.display.get_display_descriptor(self.cars_ctx, local_res["media_file"]["id"], mode="local")
        self.assertEqual(local_desc["storage_mode"], "local")
        self.assertEqual(local_desc["url"], f"/api/media/{local_res['media_file']['id']}/content")
        self.assertNotIn(str(self.local_root), str(local_desc))

        # Cloud display descriptor uses short-lived signed URLs + responsive srcset
        cloud_desc = self.display.get_display_descriptor(self.cars_ctx, local_res["media_file"]["id"], mode="cloud")
        self.assertEqual(cloud_desc["storage_mode"], "cloud")
        self.assertTrue(cloud_desc["url"].startswith("https://"))
        self.assertEqual(len(cloud_desc["srcset"]), 4)

        # HTTP server checks: storage dashboard API, filters, and authenticated /api/media/<id>/content
        biz_root = self.tmp_path / "biz"
        (biz_root / "config").mkdir(parents=True, exist_ok=True)
        shutil.copytree(REPO_ROOT / "dashboard", biz_root / "dashboard", dirs_exist_ok=True)
        for cfg_name in ("business_config.json", "services_catalogue.json", "websites.json"):
            shutil.copy2(REPO_ROOT / "config" / cfg_name, biz_root / "config" / cfg_name)

        biz_cfg = load_business_config(biz_root)
        biz_db = BusinessDatabase(db_path=biz_root / "business.db", database_url="")
        biz_db.initialize_schema()
        token_mgr = LocalSessionTokenManager(secret="unit-test-hmac-secret")

        server = create_server(
            biz_db,
            biz_cfg,
            host="127.0.0.1",
            port=0,
            base_dir=biz_root,
            storage_db=self.db,
            media_display=self.display,
            token_manager=token_mgr,
        )
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            all_resp = requests.get(f"http://127.0.0.1:{port}/api/storage/dashboard", timeout=5)
            self.assertEqual(all_resp.status_code, 200)
            kpis = all_resp.json()["kpis"]
            self.assertEqual(kpis["total_consumers"], 1)
            self.assertEqual(kpis["total_uploaded_photos"], 2)
            self.assertEqual(kpis["pending_sync_jobs"], 1)
            self.assertEqual(kpis["synced_photos"], 1)

            cars_only = requests.get(
                f"http://127.0.0.1:{port}/api/storage/dashboard?site_id=desi-hood-cars",
                timeout=5,
            )
            self.assertEqual(cars_only.status_code, 200)
            self.assertEqual(cars_only.json()["kpis"]["total_uploaded_photos"], 1)

            media_url = f"http://127.0.0.1:{port}/api/media/{local_res['media_file']['id']}/content"
            # Unauthenticated & forged tokens rejected with 401
            self.assertEqual(requests.get(media_url, timeout=5).status_code, 401)
            self.assertEqual(
                requests.get(media_url, headers={"Authorization": "Bearer forged.token"}, timeout=5).status_code,
                401,
            )

            # Cross-site consumer token rejected with 403
            school_token = token_mgr.issue_token(self.school_ctx)
            self.assertEqual(
                requests.get(media_url, headers={"Authorization": f"Bearer {school_token}"}, timeout=5).status_code,
                403,
            )

            # Authorized owner/consumer token streams image bytes safely
            cars_token = token_mgr.issue_token(self.cars_ctx)
            ok_img = requests.get(
                media_url,
                headers={"Authorization": f"Bearer {cars_token}"},
                timeout=5,
            )
            self.assertEqual(ok_img.status_code, 200)
            self.assertEqual(ok_img.content, TEST_JPEG_BYTES)
            self.assertEqual(ok_img.headers.get("X-Content-Type-Options"), "nosniff")
        finally:
            server.shutdown()
            server.server_close()
            biz_db.close()


if __name__ == "__main__":
    unittest.main()
