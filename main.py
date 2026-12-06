import json
from agents.super_ceo import SuperCEO
from agents.money_hunter import MoneyHunter
from free_listings import FreeListing

def main():
    with open("config/websites.json", "r") as f:
        config = json.load(f)

    print(f"Starting daily check for {config['company_name']}")
    ceo = SuperCEO()
    hunter = MoneyHunter()
    listing = FreeListing()

    for site in config["websites"]:
        print(f"--- Checking {site.get('id', 'site')} ---")
        ceo.run_daily_check(site)
        hunter.hunt(site)
        listing.list_site(site)

    print("Daily check complete!")

if __name__ == "__main__":
    main()
