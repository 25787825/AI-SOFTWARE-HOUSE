import json
import os
import requests
import time
from datetime import datetime

class MoneyHunter:
    def __init__(self):
        self.leads_file = "data/leads.json"
        # ALL PAKISTAN CITIES
        self.pakistan_cities = [
            "Lahore", "Karachi", "Islamabad", "Rawalpindi",
            "Faisalabad", "Multan", "Peshawar", "Hyderabad",
            "Quetta", "Gujranwala", "Sialkot", "Bahawalpur",
            "Sargodha", "Abbottabad", "Bhimber", "Mirpur",
            "Kotli", "Muzaffarabad", "Jhelum", "Gujrat",
            "Sheikhupura", "Kasur", "Okara", "Sahiwal",
            "Rahim Yar Khan", "Mardan", "Swat", "Mansehra",
            "Kohat", "Dera Ghazi Khan", "Larkana", "Sukkur",
            "Nawabshah", "Jacobabad", "Chakwal", "Attock",
            "Mianwali", "Jhang", "Chiniot", "Vehari",
            "Kharian", "Dina", "Kahuta", "Taxila",
            "Wah Cantonment", "Haripur", "Nowshera", "Charsadda",
            "Swabi", "Bannu", "Dera Ismail Khan", "Zhob"
        ]
        # OTHER COUNTRIES - MAIN CITIES
        self.world_cities = [
            "Dubai", "Abu Dhabi", "Sharjah",
            "London", "Manchester", "Birmingham",
            "New York", "Los Angeles", "Houston",
            "Toronto", "Vancouver", "Mississauga",
            "Sydney", "Melbourne",
            "Riyadh", "Jeddah", "Doha", "Kuwait City"
        ]
        # Sab cities ek list me
        self.all_cities = self.pakistan_cities + self.world_cities

    def hunt(self, site):
        if site.get("id") != "desi-hood-cars":
            print("MoneyHunter: Skipping - not car site")
            return []

        # Rotation: Aaj ka din dekh ke 10 cities select karo
        day_number = datetime.now().timetuple().tm_yday
        start = (day_number * 10) % len(self.all_cities)
        today_cities = []
        for i in range(10):
            today_cities.append(self.all_cities[(start + i) % len(self.all_cities)])

        print(f"MoneyHunter Agent Started... Today hunting in: {today_cities}")
        all_leads = []

        for city in today_cities:
            print(f"--- Hunting in {city} ---")
            leads = self._hunt_in_city(city)
            print(f"Found {len(leads)} leads in {city}")
            all_leads.extend(leads)
            time.sleep(2)

        os.makedirs("data", exist_ok=True)
        with open(self.leads_file, "w") as f:
            json.dump(all_leads, f, indent=2)

        print(f"MoneyHunter: Total {len(all_leads)} new leads found today!")
        for lead in all_leads[:10]:
            print(f"LEAD: {lead['name']} | {lead['city']} | {lead['type']}")

        return all_leads

    def _hunt_in_city(self, city):
        url = "https://overpass-api.de/api/interpreter"
        query = f"""
        [out:json][timeout:25];
        area[name="{city}"]->.searchArea;
        (
          node["shop"="car"](area.searchArea);
          node["shop"="car_repair"](area.searchArea);
          node["shop"="car_parts"](area.searchArea);
          node["amenity"="car_wash"](area.searchArea);
        );
        out 20;
        """
        try:
            res = requests.get(url, params={"data": query}, timeout=30)
            data = res.json()
            leads = []
            for el in data.get("elements", []):
                tags = el.get("tags", {})
                name = tags.get("name")
                if not name:
                    continue
                if "website" in tags:
                    continue
                leads.append({
                    "name": name,
                    "city": city,
                    "type": tags.get("shop", tags.get("amenity", "car")),
                    "phone": tags.get("phone", "No Phone"),
                    "lat": el.get("lat"),
                    "lon": el.get("lon"),
                    "message": f"Hello {name} - I am from Desi AI Software House. I saw your showroom in {city}, you don't have a website. We can make a website + Google listing for 5000 Rs. Reply if interested?"
                })
            return leads
        except Exception as e:
            print(f"Error in {city}: {e}")
            return []
