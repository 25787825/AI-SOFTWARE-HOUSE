# Current System Baseline (`25787825/AI-SOFTWARE-HOUSE`)

- **Captured From Branch**: `main`
- **Baseline Commit**: `928a052b097510f7136e8f4c62644649f7d7f780` (`Update main.py`)
- **Backup Tag**: `backup/pre-business-expansion`
- **Feature Branch**: `feature/ai-business-expansion`

## Existing File Inventory (Preserved Baseline)

1. `.github/workflows/daily-run.yml`
   - Schedule: `cron: '0 4 * * *'` (9:00 AM PKT / UTC+5) + `workflow_dispatch`.
   - Runtime: `ubuntu-latest`, Python `3.11`, installs `requirements.txt`, executes `python main.py` with `OPENAI_API_KEY` secret.
2. `main.py`
   - Reads `config/websites.json`.
   - Instantiates `SuperCEO()`, `MoneyHunter()`, and `FreeListing()`.
   - Loops through `config["websites"]`, calls `ceo.run_daily_check(site)` for every site, and for `site["id"] == "desi-hood-cars"` calls `hunter.hunt(site)` and prints `"FreeListing: Site already listed"`.
3. `agents/super_ceo.py`
   - `SuperCEO.__init__(self)` prints `"SuperCEO Agent Started..."`.
   - `SuperCEO.run_daily_check(self, site)` prints `"CEO Checking: {name} - {url}"`, `"Status: Website is live"`, and returns `True`.
4. `agents/money_hunter.py`
   - `MoneyHunter` rotates 10 cities per day across 52 Pakistani cities and 18 international cities (`all_cities`, 70 total).
   - Queries OpenStreetMap Overpass API (`https://overpass-api.de/api/interpreter`) for car-related POIs (`shop=car`, `shop=car_repair`, `shop=car_parts`, `amenity=car_wash`) lacking a `website` tag.
   - Only runs for `site["id"] == "desi-hood-cars"`, sleeps 2s between cities, and writes `data/leads.json`.
5. `free_listings.py`
   - `FreeListing.__init__(self)` prints `"FreeListing Agent Started..."`.
   - `FreeListing.list_site(self, site)` prints `"FreeListing: Checking free listing for {name}..."`, `"Result: Site already listed, no action needed."`, and returns `True`.
6. `config/websites.json`
   - `company_name`: `"Desi AI Software House"`
   - `owner`: `"25787825"`
   - Managed websites:
     - `desi-hood-cars` (`https://desi-hood-cars.vercel.app`, `Car Selling Website`, `Urdu + English`)
     - `shining-stars-pre-school` (`https://shining-stars-pre-school.vercel.app`, `School Website`, `Urdu + English`)
7. `requirements.txt`
   - Contains `requests`.
8. `README.md`
   - Documents the 2 managed websites and the 9 AM daily automation.

## Critical Preservation Rules

- Do **not** delete, rename, or break `SuperCEO`, `MoneyHunter`, `FreeListing`, `config/websites.json`, `main.py`, `.github/workflows/daily-run.yml`, or `requirements.txt`.
- `SuperCEO()` with zero arguments and `SuperCEO.run_daily_check(site)` must remain 100% backward-compatible with `main.py`.
- All new business departments, central database, dashboard, orchestration (`business_main.py`), and GitHub Actions workflows operate independently alongside the existing 9 AM website check.
