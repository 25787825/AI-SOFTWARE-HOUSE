# AI Software House

This repo manages 2 websites:
1. Desi Hood Cars
2. Shining Stars Pre School

AI runs automatically every morning at 9 AM and creates a report.
To add a new website, add it in `config/websites.json`.

---

## AI Business Company Expansion (`feature/ai-business-expansion`)

Without altering the existing 9 AM website automation (`main.py`, `MoneyHunter`, `FreeListing`, `config/websites.json`, `.github/workflows/daily-run.yml`), this repository now operates as a multi-department AI Software House company:

### Business Departments (`agents/`)
- **Business Hunter (`agents/business_hunter.py`)**: Discovers global leads across target industries (schools, hospitals, clinics, pharmacies, real estate, hotels, restaurants, car dealers, shops, manufacturers, small businesses) from permitted public directories, inspects website health while honoring `robots.txt`, deduplicates, and scores opportunities.
- **Sales Manager (`agents/sales_manager.py`)**: Qualifies leads across a 10-stage pipeline (`New` -> `Lost`/`Won`), prepares itemized proposals & quotations (`reports/proposals/`, `reports/quotations/`), schedules follow-ups, honors opt-outs, and queues external emails in `approval_queue` for owner approval.
- **Marketing Manager (`agents/marketing_manager.py`)**: Promotes the 12 company services, drafts approval-gated social posts, generates SVG promotional posters (`reports/marketing/posters/`), builds 14-day content calendars, SEO keyword clusters, and landing page copy, and reports real campaign states only.
- **Development Manager (`agents/development_manager.py`)**: Monitors managed websites (`desi-hood-cars`, `shining-stars-pre-school`) and client projects, logs technical tasks, runs automated tests, and gates production/destructive deployments behind owner approval.
- **Finance Manager (`agents/finance_manager.py`)**: Tracks client projects, quotations, invoices, recurring subscriptions, expenses, verified payments, and profit. Refuses unverified or fabricated payments/revenue.
- **AI CEO (`agents/super_ceo.py`)**: Extends `SuperCEO` with department coordination, task assignment, report review, opportunity detection, pending approval highlights, and daily/weekly management reports (`reports/executive/`).

### 12 AI Company Services (`config/services_catalogue.json`)
1. Website Development
2. E-commerce Websites
3. School Management Websites
4. Hospital and Medical Websites
5. Real Estate Websites
6. Car Selling Websites
7. SEO and Search Engine Optimization
8. AI Automation
9. Business Management Systems
10. Digital Marketing
11. Website Maintenance
12. Custom Software Development

### Central Business Database (`database/`)
- Supports all 16 required tables (`leads`, `companies`, `contacts`, `proposals`, `quotations`, `projects`, `clients`, `communications`, `follow_ups`, `marketing_campaigns`, `invoices`, `payments`, `expenses`, `department_reports`, `approval_queue`, `agent_execution_logs`).
- PostgreSQL DDL is ready at `database/schema_postgres.sql`; SQLite (`data/business.db`) runs out-of-the-box locally and in CI when `DATABASE_URL` is not configured.

### Central Orchestration & Dashboard
- Run business jobs independently:
  - `python business_main.py --job all --dry-run`
  - `python business_main.py --status`
  - `python business_main.py --approve <id> --reviewer "Owner"`
  - `python business_main.py --emergency-stop on|off`
  - `python business_main.py --serve-dashboard --port 8080`
- Open `dashboard/index.html` via `--serve-dashboard` for live KPIs, charts, filters, approval actions, and CSV/JSON downloads.

### Security & Governance
- Store secrets in `.env` (never committed) or GitHub Secrets (`OPENAI_API_KEY`, `DATABASE_URL`, `EMERGENCY_STOP`).
- External communications, publishing, invoicing, and production deployments require explicit owner approval.
- Independent per-agent toggles in `config/business_config.json` or `AGENT_<NAME>_ENABLED` environment variables, plus file-based `ExecutionLock` to prevent duplicate runs.
