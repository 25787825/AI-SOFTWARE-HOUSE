# Pull Request: Upgrade AI Software House into a Multi-Department AI Business Company

## Summary
Expands `25787825/AI-SOFTWARE-HOUSE` on branch `feature/ai-business-expansion` into a modular AI Software House operating across Lead Discovery, Sales, Marketing, Development, Finance, and Executive AI CEO coordination, backed by a 16-table database layer, interactive dashboard, approval gates, and separate GitHub Actions workflows.

## Preserved Existing Components (Verified Zero Diff)
- `main.py`
- `agents/money_hunter.py`
- `free_listings.py`
- `config/websites.json` (Desi Hood Cars & Shining Stars Pre School)
- `.github/workflows/daily-run.yml` (9 AM daily automation)
- `requirements.txt`
- `SuperCEO()` zero-arg constructor & `SuperCEO.run_daily_check(site)` behavior preserved in `agents/super_ceo.py`.

## New Components
- **Controls & Compliance (`core/`)**: Emergency stop switch, per-agent enable/disable toggles, atomic `ExecutionLock`, `ApprovalGate`, `RobotsChecker`, opt-out enforcement, and `agent_execution_logs` auditing.
- **Central Database (`database/`)**: Matching 16-table schemas for PostgreSQL (`schema_postgres.sql`) and SQLite (`schema_sqlite.sql`) with honest connection reporting.
- **Department Agents (`agents/`)**:
  - `business_hunter.py` (`BusinessHunterAgent`)
  - `sales_manager.py` (`SalesManagerAgent`)
  - `marketing_manager.py` (`MarketingManagerAgent`)
  - `development_manager.py` (`DevelopmentManagerAgent`)
  - `finance_manager.py` (`FinanceManagerAgent`)
  - Extended `super_ceo.py` (`SuperCEO`)
- **Service Catalogue (`config/services_catalogue.json`)**: All 12 AI Software House services.
- **Central Dashboard (`dashboard/`)**: 12 KPIs, native bar charts, date/industry/stage filters, approval actions, and CSV/JSON downloadable reports.
- **Orchestration & Workflows**: `business_main.py`, `business-daily-operations.yml`, `business-weekly-report.yml`, `tests.yml`.
- **Tests (`tests/`)**: Unit and regression suite covering existing automations, DB schema, controls, all agents, orchestrator, and dashboard API.

## Verification Checklist
- [ ] Run `.github/workflows/tests.yml` (`python -m unittest discover -s tests -v`)
- [ ] Review pending approvals workflow and confirm secrets (`OPENAI_API_KEY`, optional `DATABASE_URL`, `EMERGENCY_STOP`) before enabling external dispatch.
- [ ] Merge only after owner review and green CI checks.
