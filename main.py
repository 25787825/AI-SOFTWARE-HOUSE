import json
from agents.super_ceo import SuperCEO

def main():
    # Load the list of websites from config
    with open("config/websites.json", "r") as f:
        config = json.load(f)

    print(f"Starting daily check for {config['company_name']}")

    ceo = SuperCEO()

    for site in config["websites"]:
        print(f"\nChecking {site['id']}...")
        ceo.run_daily_check(site)

    print("\nDaily check complete!")

if __name__ == "__main__":
    main()
