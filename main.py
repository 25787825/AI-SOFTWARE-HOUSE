import json
from agents.super_ceo import SuperCEO
from agents.money_hunter import MoneyHunter
from agents.free_listing import FreeListing

def main():
    with open("config/websites.json", "r") as f:
        config = json.load(f)

    print(f"Starting daily check for {config['company_name']}")

    ceo = SuperCEO()
    hunter = MoneyHunter()
    listing = FreeListing()

    for site in config["websites"]:
        print(f"\nChecking {site['id']}...")
        ceo.run_daily_check(site)
        if site['id'] == "desi-hood-cars":
            hunter.hunt(site)
            print("FreeListing: Site already listed")

    print("\nDaily check complete!")

if __name__ == "__main__":
    main()
