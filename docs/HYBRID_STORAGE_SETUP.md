# Hybrid Storage Setup Instructions (Windows PC + Supabase)

## 1. Prerequisites

- Python 3.11+ installed on Windows.
- Dependencies installed:
  ```powershell
  python -m pip install -r requirements.txt
  ```
- A Supabase project with PostgreSQL and Storage enabled.

## 2. Configure Environment & Windows Credential Manager

1. Copy `.env.example` to `.env` (never commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
2. Fill in non-secret settings in `.env`:
   - `SUPABASE_URL=https://<your-project-ref>.supabase.co`
   - `SUPABASE_ANON_KEY=<your-anon-key>`
   - `LOCAL_MEDIA_ROOT=C:\desi hood cars`
   - `LOCAL_BACKUP_ROOT=C:\desi hood cars\_backups`
   - `SYNC_POLL_INTERVAL_SECONDS=30`
   - `STORAGE_DISPLAY_MODE=cloud`
3. Store privileged secrets (`SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_DB_URL`) in Windows Credential Manager (recommended for production PC) so they are not left in plaintext:
   ```powershell
   .\windows_sync_agent\store_credentials.ps1
   ```
   Also set a strong random `LOCAL_MEDIA_SIGNING_SECRET` when running the local media HTTP proxy.

## 3. Apply Supabase Database Migrations

Run the SQL files in `supabase/migrations/` in numeric order using the Supabase SQL Editor, Supabase CLI (`supabase db push`), or Python migration runner:

1. `supabase/migrations/001_hybrid_storage_schema.sql`
2. `supabase/migrations/002_rls_and_storage_policies.sql`
3. `supabase/migrations/003_retention_and_backup_controls.sql`

Verify both private buckets (`media-staging` and `media-delivery`) exist in Supabase Storage with `public = false`.

## 4. Initialize Local Media Folders & Run Sync Agent

1. Check agent health and configuration:
   ```powershell
   python windows_sync_agent\run_agent.py --health
   ```
2. Run a single poll cycle to verify connectivity and create `C:\desi hood cars\desi-hood-cars` and `C:\desi hood cars\shining-stars-pre-school`:
   ```powershell
   python windows_sync_agent\run_agent.py --once
   ```
3. Register the background Windows Task Scheduler job:
   ```powershell
   .\windows_sync_agent\install_task_scheduler.ps1 -PollIntervalSeconds 30
   ```
   To remove the scheduled task later:
   ```powershell
   .\windows_sync_agent\uninstall_task_scheduler.ps1
   ```

## 5. Run Local Backups & Recovery Verification

```powershell
.\windows_sync_agent\run_backup.ps1
```

This creates a ZIP + SHA-256 manifest backup of local media, exports a database snapshot, and verifies restoration parity into an isolated temporary folder.

## 6. View the Storage Monitoring Dashboard

```powershell
python business_main.py --serve-dashboard --port 8080
```

Open `http://127.0.0.1:8080` and scroll to **Hybrid Storage & Windows Media Sync Monitoring**.
