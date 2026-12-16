# Hybrid Supabase Database + Windows Local Media Storage Architecture

## Overview

This architecture adds a secure, multi-website hybrid media storage system across AI Software House websites (`desi-hood-cars`, `shining-stars-pre-school`, and future managed websites) while leaving all existing 9 AM daily automations (`main.py`, `.github/workflows/daily-run.yml`, `MoneyHunter`, `FreeListing`, `config/websites.json`) completely intact.

## System Topology

```text
+-----------------------------------+        HTTPS (JWT + Anon Key ONLY)        +-------------------------------------+
| Managed Websites (Vercel)         | ----------------------------------------> | Supabase Cloud                      |
| - desi-hood-cars                  |                                           | - Auth (JWT + MFA aal2 for PHI)     |
| - shining-stars-pre-school        | <---------------------------------------- | - PostgreSQL + RLS (site_id)        |
| (web_clients/supabase_media_client|   Short-lived Signed Delivery URLs        | - Private Bucket: media-staging     |
|  .js - NO service_role key)       |   + Responsive srcset (320..1600w)        | - Private Bucket: media-delivery    |
+-----------------------------------+                                           +-------------------------------------+
                                                                                           ^
                                                                                           | Outbound HTTPS ONLY
                                                                                           | (Polls media_sync_jobs,
                                                                                           |  downloads via short-lived
                                                                                           |  signed URL, verifies SHA-256)
                                                                                           |
+-----------------------------------+                                           +-------------------------------------+
| Local Dashboard & Media Proxy     |                                           | Windows Sync Agent (Task Scheduler) |
| - dashboard/server.py             | <----- Reads verified originals --------> | - windows_sync_agent/agent.py       |
| - GET /api/storage/dashboard      |                                           | - C:\desi hood cars\                |
| - GET /api/media/<id>/content     |                                           |   |-- desi-hood-cars\               |
|   (HMAC Bearer Auth, no raw paths)|                                           |   |-- shining-stars-pre-school\     |
+-----------------------------------+                                           |   |-- _backups\                   |
                                                                                +-------------------------------------+
```

## Components

1. **Supabase PostgreSQL Migrations (`supabase/migrations/`)**
   - `001_hybrid_storage_schema.sql`: UUID-keyed tables (`sites`, `user_profiles`, `customers`, `media_files`, `media_sync_jobs`, `upload_logs`, `user_permissions`, `audit_logs`, `sync_agent_heartbeats`, `backup_runs`), foreign keys, SHA-256 uniqueness per site, and composite indexes.
   - `002_rls_and_storage_policies.sql`: Row Level Security (`ENABLE` + `FORCE`) enforcing `site_id` isolation, own-record consumer isolation, MFA + permission gating for sensitive medical/PHI records, and private storage buckets (`media-staging`, `media-delivery`).
   - `003_retention_and_backup_controls.sql`: Database trigger blocking automatic or unapproved deletion of `media_files` rows (`auto_delete_blocked = TRUE`).

2. **Hybrid Python Core (`hybrid_storage/`)**
   - `database.py`: Dual PostgreSQL (`SUPABASE_DB_URL` / `DATABASE_URL`) and SQLite parity layer with migration runner, atomic job claiming, exponential backoff retry scheduling, audit/upload logging, and dashboard aggregations.
   - `validation.py`: Binary magic-byte inspection (JPEG, PNG, WebP, GIF), file-size bounds, SHA-256 calculation, unique filename generation, and strict Windows path-traversal / reserved-device-name guards.
   - `local_storage.py`: Atomic non-overwrite file writer under `C:\desi hood cars\<site_slug>\` with JSONL operation logs.
   - `supabase_storage.py`: Outbound-HTTPS Supabase Storage REST client + short-lived signed URL generator + `InMemorySupabaseStorage` deterministic test implementation.
   - `upload_service.py`: Coordinates consumer registration, local uploads, and online uploads (staging + delivery copy + sync job enqueue).
   - `media_display.py`: Implements `LOCAL MODE` (opaque `/api/media/<id>/content` proxy) and `CLOUD MODE` (short-lived signed URLs + responsive `srcset`).
   - `backup.py`: Creates SHA-256-manifested ZIP archives of local media, exports DB snapshots / `pg_dump`, rotates archives without touching originals, and executes automated recovery verification.

3. **Windows Sync Agent (`windows_sync_agent/`)**
   - Strictly outbound HTTPS; opens no inbound ports on the Windows PC.
   - Reads credentials from environment variables or Windows Credential Manager (`CredReadW`).
   - Survives offline intervals, resumes pending jobs upon reconnection, skips duplicate downloads by SHA-256, verifies checksums before atomic write, supports graceful shutdown, and records heartbeats.

4. **Storage Monitoring Dashboard (`dashboard/`)**
   - Displays all 10 storage & sync KPIs alongside existing AI Software House business KPIs, with website (`site_id`) and date filters (`start_date`, `end_date`).
