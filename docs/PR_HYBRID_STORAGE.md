# Pull Request: Hybrid Supabase Database + Windows Local Media Storage

**Branch:** `feature/hybrid-supabase-windows-storage` -> `main`  
**Merge Policy:** Do **not** merge automatically; owner review & credential provisioning required before production activation.

## Summary of Changes

1. **Phase 1 – Supabase PostgreSQL Schema & Row Level Security (`supabase/migrations/`)**
   - `001_hybrid_storage_schema.sql`: Created 8 core tables (`sites`, `user_profiles`, `customers`, `media_files`, `media_sync_jobs`, `upload_logs`, `user_permissions`, `audit_logs`) plus operational monitoring tables (`sync_agent_heartbeats`, `backup_runs`) with UUID PKs, foreign keys, SHA-256 uniqueness per site, composite indexes, and `created_at`/`updated_at` triggers.
   - `002_rls_and_storage_policies.sql`: Enabled & forced Row Level Security enforcing `site_id` website isolation, consumer own-record isolation, MFA (`aal2`) + permission gating for sensitive medical/PHI records, and private storage buckets (`media-staging`, `media-delivery`).
   - `003_retention_and_backup_controls.sql`: Added `prevent_automatic_media_delete` trigger preventing automatic deletion of cloud or local media records.

2. **Phase 2–4 & 6 – Hybrid Storage Core & Web Client (`hybrid_storage/`, `web_clients/`)**
   - `hybrid_storage/database.py`: Dual Supabase PostgreSQL + SQLite parity layer, migration runner, atomic job claiming, exponential-backoff retry scheduling, audit/upload logging, and storage dashboard aggregations.
   - `hybrid_storage/validation.py` & `hybrid_storage/local_storage.py`: Magic-byte verification, size/MIME limits, SHA-256 checksums, unique non-overwrite filenames under `C:\desi hood cars\<site_slug>\`, and strict Windows path traversal / reserved-name guards.
   - `hybrid_storage/supabase_storage.py`, `upload_service.py`, `media_display.py`: Private staging + delivery upload workflow, outbound HTTPS Supabase client with short-lived signed URLs, and dual display modes (`LOCAL MODE` via `/api/media/<id>/content` without raw filesystem path exposure; `CLOUD MODE` via short-lived signed URLs + responsive `srcset`).
   - `hybrid_storage/security.py`: `AccessContext`, `AuthorizationService`, `SlidingWindowRateLimiter`, `LocalSessionTokenManager` (HMAC-SHA256 Bearer auth), and `SecretRedactingFilter`.
   - `hybrid_storage/backup.py`: Local media ZIP+SHA-256 manifest backups, DB snapshot/`pg_dump` export, retention rotation, and isolated SHA-256 recovery verification.
   - `web_clients/supabase_media_client.js`: Browser-safe helper using public URL/Anon Key + user JWT only.

3. **Phase 5 – Windows Synchronization Agent (`windows_sync_agent/`)**
   - Outbound-HTTPS-only agent (`agent.py`, `run_agent.py`) with Windows Credential Manager integration (`credentials.py`), offline resilience, pending job resumption, SHA-256 verification, duplicate-download avoidance, graceful shutdown, and Task Scheduler / backup PowerShell scripts.

4. **Phase 7 – Storage Monitoring Dashboard (`dashboard/`)**
   - Added `/api/storage/dashboard` (website & date filters), authenticated `/api/media/<id>/content` proxy, and the 10-metric **Hybrid Storage & Windows Media Sync Monitoring** UI section.

5. **Phase 8 & 9 – Automated Tests, Env Template & Docs**
   - `tests/test_hybrid_storage.py`: Covers all 11 test categories using synthetic test data in temporary directories.
   - `.env.example`, `docs/HYBRID_STORAGE_ARCHITECTURE.md`, `docs/HYBRID_STORAGE_SETUP.md`, `docs/HYBRID_STORAGE_DEPLOYMENT.md`, `docs/SECURITY_AUDIT.md`.

## Preservation Guarantee

Verified zero changes to `main.py`, `.github/workflows/daily-run.yml`, `.github/workflows/business-daily-operations.yml`, `.github/workflows/business-weekly-report.yml`, `agents/money_hunter.py`, `free_listings.py`, and `config/websites.json`.

## Automated Test Results

- `python -m unittest discover -s tests -v`: **Ran 38 tests — OK (skipped=1)** (`test_live_postgres_persistence_when_configured` skipped locally because `TEST_DATABASE_URL` is unset; CI exercises live PostgreSQL 16).
- All 10 test suites in `tests/test_hybrid_storage.py` (covering all 11 required categories) and all 27 existing regression/business tests passed.
