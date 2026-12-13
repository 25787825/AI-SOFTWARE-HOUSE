# AI Software House – Phase 3: Production Safety & Database Fixes Report

**Branch:** `feature/phase3-production-safety-db`  
**Base:** `main`  

## Summary of Changes

1. **Genuinely Persistent PostgreSQL Support (`database/db.py`, `requirements.txt`, `requirements-business.txt`)**
   - Added `psycopg2-binary>=2.9.9` to `requirements.txt` and `requirements-business.txt`.
   - Implemented `_PgConnectionAdapter` and `_PgCursorAdapter` in `database/db.py` to execute real PostgreSQL queries across all 16 business tables (`schema_postgres.sql`), translating `?` placeholders to `%s`, appending `RETURNING id` for inserts, normalizing `TIMESTAMPTZ` / `Decimal` / `JSONB` values, and querying `information_schema.tables` for schema verification.
   - Updated `opted_out = TRUE` for cross-compatibility between SQLite and PostgreSQL.

2. **GitHub Actions Business Record Preservation & Safe Default Schedule (`.github/workflows/business-daily-operations.yml`, `.github/workflows/business-weekly-report.yml`, `.github/workflows/tests.yml`)**
   - Added `actions/cache@v4` (`data/business.db`) and artifact upload (`data/business.db`, `reports/`, `dashboard/data/dashboard_data.json`) so SQLite business records are preserved between runs when `DATABASE_URL` is not configured.
   - Changed scheduled business runs (`schedule`) to execute with `--dry-run` by default until `vars.LIVE_OPERATIONS_ENABLED == 'true'` is explicitly set by the owner.
   - Hard-pinned `ALLOW_EXTERNAL_DISPATCH: 'false'`, `EMAIL_PROVIDER_ENABLED: 'false'`, and `SOCIAL_PUBLISHING_ENABLED: 'false'` in workflow environments.
   - Added a `postgres:16` service container to `.github/workflows/tests.yml` so CI executes real PostgreSQL queries on every push and PR.

3. **Truly Read-Only Dry-Run Mode Across ALL Agents (`core/base_agent.py`, `agents/*.py`, `business_main.py`)**
   - `BaseBusinessAgent.execute_guarded` skips `agent_execution_logs` writes when `dry_run=True`.
   - `BusinessHunterAgent`, `SalesManagerAgent`, `MarketingManagerAgent`, `DevelopmentManagerAgent`, `FinanceManagerAgent`, `SuperCEO`, and `business_main.py` all honor `dry_run=True` with **zero** database mutations, **zero** report/snapshot/poster file writes, and **zero** external requests.

4. **Dedicated Email Provider (Disabled) & Social Publishing Disabled (`core/email_provider.py`, `agents/marketing_manager.py`, `config/business_config.json`, `.env.example`)**
   - Added `EmailProvider` in `core/email_provider.py`, disabled by default (`EMAIL_PROVIDER_ENABLED=false` and `ALLOW_EXTERNAL_DISPATCH=false`) and strictly requiring `ApprovalGate` owner approval.
   - Kept social media publishing disabled (`social_publishing.enabled = false` and `MarketingManagerAgent.publish_approved_post` blocked).

5. **Preserved Legacy Entrypoints & Website Configurations**
   - `main.py`, `.github/workflows/daily-run.yml`, and `config/websites.json` (both existing websites) were left completely untouched.

6. **Regression Tests (`tests/test_phase3_safety_and_postgres.py`, `tests/test_orchestrator.py`)**
   - Added regression tests for `psycopg2` importability, SQL placeholder/`RETURNING id` translation, live PostgreSQL persistence (`TEST_DATABASE_URL`), SQLite persistence, read-only dry-run across all 16 tables and disk paths, dispatch/email/social blocks, and legacy file preservation.
