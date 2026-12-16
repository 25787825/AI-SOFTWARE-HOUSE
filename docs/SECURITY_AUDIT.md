# Security Audit & Missing Configuration Report

## 1. Implemented Security Controls

| Control Area | Implementation | Verification |
|---|---|---|
| **Website-Level Isolation** | `site_id` foreign key on all tenant tables + PostgreSQL RLS policies + `AuthorizationService.require_site_access()` | Cross-site reads/writes between `desi-hood-cars` and `shining-stars-pre-school` raise `SiteIsolationError` / blocked by RLS |
| **Consumer Isolation** | Consumers restricted to own `user_profile_id` / `uploaded_by` records in SQL RLS and Python `AuthorizationService` | Cross-consumer reads raise `AuthorizationError` |
| **Role-Based Access Control** | Roles `owner`, `admin`, `staff`, `consumer`, `sync_agent` + `user_permissions` table | Unprivileged actions rejected and logged to `audit_logs` |
| **Medical / PHI Controls** | `is_sensitive_medical` & `contains_phi` flags require BOTH `medical.read`/`medical.write` permission AND `mfa_verified = TRUE` (`aal2`) | Denied without MFA or explicit medical permission (`MedicalAccessDeniedError`) |
| **Private Storage & Signed URLs** | `media-staging` & `media-delivery` buckets configured `public = false`; short-lived signed URLs (`120s` default) over HTTPS | Verified via `SupabaseStorageClient` and `InMemorySupabaseStorage` |
| **Local Media API Auth** | `/api/media/<id>/content` requires HMAC-SHA256 signed Bearer token (`LocalSessionTokenManager`), sets `X-Content-Type-Options: nosniff` | Unauthenticated / forged / expired tokens return `401`; unauthorized site/user returns `403`; raw disk paths never exposed |
| **File & Path Validation** | Magic-byte header verification (JPEG/PNG/WebP/GIF), size limit, MIME allowlist, SHA-256 checksum, traversal/UNC/reserved-name rejection, non-overwrite atomic writes | Spoofed scripts, 0-byte, oversized, `..\`, UNC, `CON`/`NUL` rejected |
| **Rate Limiting** | `SlidingWindowRateLimiter` keyed by action + site + actor + IP; denials recorded in `audit_logs` | Burst uploads beyond limit raise `RateLimitExceededError` |
| **Credential & Log Safety** | `SUPABASE_SERVICE_ROLE_KEY` never referenced in `web_clients/` or `dashboard/*.js|html`; `SecretRedactingFilter` + `redact_secrets()` scrub JWTs, DB passwords, and tokens | Static scan & log-filter assertions pass |
| **Inbound Network Surface** | Windows sync agent opens zero listening sockets; uses outbound HTTPS only | Verified by design in `windows_sync_agent/agent.py` |
| **Retention & Anti-Deletion** | `prevent_automatic_media_delete` PostgreSQL trigger + `auto_delete_blocked = TRUE` + `RetentionProtectedError` | Automatic/unapproved deletion blocked |

## 2. Sensitive Medical Records Pre-Production Gate

Before onboarding any medical or healthcare client (`is_sensitive_medical = TRUE` / `contains_phi = TRUE`):
1. Enable mandatory Supabase MFA (`aal2`) for all clinical staff and administrators.
2. Grant `medical.read` / `medical.write` explicitly in `user_permissions` on a least-privilege basis.
3. Enable Windows BitLocker full-disk encryption on the drive hosting `C:\desi hood cars` and backup media.
4. Execute a signed Business Associate Agreement (BAA) / local healthcare privacy review with your Supabase & Vercel plans.
5. Configure periodic review and alerting on `audit_logs` (`action = 'customer.read_phi'` and `outcome = 'denied'`).

## 3. Missing Configuration & API Credentials

The following external credentials and environment values are **not** stored in the repository (by design) and must be provisioned by the owner before production activation:

| Variable / Secret | Where Needed | Current Status |
|---|---|---|
| `SUPABASE_URL` | `.env` / Vercel / Windows Credential Manager | **Missing (blank template in `.env.example`)** |
| `SUPABASE_ANON_KEY` | `.env` / Vercel frontend (`NEXT_PUBLIC_*`) | **Missing (blank template in `.env.example`)** |
| `SUPABASE_SERVICE_ROLE_KEY` | Windows Credential Manager & server-side API only | **Missing (blank template in `.env.example`)** |
| `SUPABASE_DB_URL` | Windows Credential Manager & server migrations | **Missing (blank template in `.env.example`)** |
| `LOCAL_MEDIA_SIGNING_SECRET` | Local dashboard/media proxy `.env` | **Optional in dev (ephemeral CSPRNG); required fixed secret in prod** |
| `C:\desi hood cars` folder | Windows PC local disk | **Not yet created on this machine until live agent run** |
| GitHub Secrets (`SUPABASE_DB_URL` if running live migrations in CI) | GitHub Repository Settings | **Not set (CI currently tests against `postgres:16` service container)** |
