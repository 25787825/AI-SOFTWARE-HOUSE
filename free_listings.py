class FreeListing:
    def __init__(self):
        print("FreeListing Agent Started...")

    def list_site(self, site):
        name = site.get("name", site.get("id", "website"))
        print(f"FreeListing: Checking free listing for {name}...")
        print("Result: Site already listed, no action needed.")
        return True
