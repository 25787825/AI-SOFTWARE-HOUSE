# Hybrid Storage Deployment Guide

## 1. Pre-Deployment Checklist

- [ ] Feature branch PR (`feature/hybrid-supabase-windows-storage` -> `main`) reviewed and approved by the owner.
- [ ] All automated tests in `tests/` pass (including live PostgreSQL + RLS tests in GitHub Actions).
- [ ] Supabase migrations `001`, `002`, `003` applied to the target Supabase project.
- [ ] Private buckets `media-staging` and `media-delivery` confirmed `public = false`.
- [ ] Windows PC credentials stored in Windows Credential Manager (`store_credentials.ps1`).
- [ ] Vercel / cloud hosting environment variables configured (browser gets ONLY `SUPABASE_URL` and `SUPABASE_ANON_KEY`; server API routes get `SUPABASE_SERVICE_ROLE_KEY`).

## 2. Vercel Website Integration (`desi-hood-cars` & `shining-stars-pre-school`)

1. Set environment variables in Vercel Project Settings:
   - `NEXT_PUBLIC_SUPABASE_URL` / `SUPABASE_URL`
   - `NEXT_PUBLIC_SUPABASE_ANON_KEY` / `SUPABASE_ANON_KEY`
   - Server-side only (never `NEXT_PUBLIC_*`): `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_DB_URL`
2. Include `web_clients/supabase_media_client.js` in website upload/gallery flows with the site's exact `siteSlug` (`desi-hood-cars` or `shining-stars-pre-school`).
3. Ensure online uploads authenticate the user with Supabase Auth first, then upload to `media-staging/<site_slug>/<stored_filename>` and `media-delivery/<site_slug>/<stored_filename>` and insert `media_files` + `media_sync_jobs`.

## 3. Windows PC Background Service Activation

1. Run `.\windows_sync_agent\store_credentials.ps1` on the target Windows PC.
2. Run `python windows_sync_agent\run_agent.py --once` and confirm `status: "online"` and zero errors.
3. Run `.\windows_sync_agent\install_task_scheduler.ps1` to enable automatic startup at logon/boot.
4. Schedule `.\windows_sync_agent\run_backup.ps1` daily in Windows Task Scheduler for automated local media + DB backup and recovery verification.

## 4. Existing Automations Preservation Verification

This feature does **not** alter:
- `main.py`
- `.github/workflows/daily-run.yml` (9 AM scheduled run)
- `.github/workflows/business-daily-operations.yml`
- `.github/workflows/business-weekly-report.yml`
- `agents/money_hunter.py`
- `free_listings.py`
- `config/websites.json`

## 5. Production Activation Gate

Only activate live consumer traffic after:
1. All automated unit, security, RLS, offline/reconnect, and recovery tests pass.
2. Missing Supabase URL, Anon Key, Service Role Key, and DB URL are provisioned in target environments.
3. For any future medical/healthcare website (`is_sensitive_medical = TRUE`), verify MFA (`aal2`) enforcement, `medical.read`/`medical.write` permission grants, BAA/compliance review, and encrypted disk volume (BitLocker) on the Windows storage PC before ingesting real PHI.
