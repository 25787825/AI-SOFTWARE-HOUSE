import json
from datetime import datetime

Load the list of websites from config
with open("config/websites.json") as f:
    config = json.load(f)

print(f"--- {config['company_name']} - Daily Report {datetime.now()} ---")

for site in config["websites"]:
    print(f"\nChecking: {site['id']}")
    print(f"Repo: {site['repo']}")
    print(f"URL: {site['url']}")
    print(f"Goal: {site['goal']}")
    # Super CEO Agent will check each website here:
    # 1. Is the website live?
    # 2. Are there any new issues?
    # 3. What is today's idea?
    # 4. What is today's Facebook post?

print("\nDONE - Report is ready. Send it to GitHub Issues.")
