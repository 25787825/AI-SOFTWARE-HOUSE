# AI Software House — Business Architecture

## Dual-Track Execution Model
1. **Legacy Website Track (Preserved Unchanged)**:
   - Workflow: `.github/workflows/daily-run.yml` (`cron: '0 4 * * *'`)
   - Entry point: `main.py`
   - Modules: `SuperCEO.run_daily_check`, `MoneyHunter.hunt`, `FreeListing.list_site`, `config/websites.json`
2. **AI Business Company Track (New)**:
   - Workflows: `.github/workflows/business-daily-operations.yml` (`cron: '0 5 * * *'`), `.github/workflows/business-weekly-report.yml` (`cron: '0 6 * * 1'`), `.github/workflows/tests.yml`
   - Entry point: `business_main.py`
   - Modules: `core/`, `database/`, `agents/`, `dashboard/`

## Safety & Control Flow
Every department execution via `BaseBusinessAgent.execute_guarded` (and `SuperCEO._run_guarded_report`) passes through:
1. **Emergency Stop Check** (`EMERGENCY_STOP` env, `data/EMERGENCY_STOP` sentinel, or `config/business_config.json`)
2. **Agent Toggle Check** (`AGENT_<NAME>_ENABLED` env or `config/business_config.json`)
3. **Atomic Execution Lock** (`core/controls.py:ExecutionLock` in `data/locks/`)
4. **Execution Audit Log** (`agent_execution_logs` table via `core/logger.py`)
5. **Approval Gate** (`approval_queue` via `core/approval.py`) before any external email, marketing publish, invoice issue, or production deployment.

## Database Architecture
- `database/schema_postgres.sql`: Production PostgreSQL DDL (16 tables).
- `database/schema_sqlite.sql`: Local & CI SQLite DDL (16 tables).
- `database/db.py`: Probes `DATABASE_URL` honestly; if PostgreSQL driver/credentials are absent or unreachable, reports `live_postgres_connected: false` and operates safely on local SQLite without ever claiming live PostgreSQL integration is complete.
