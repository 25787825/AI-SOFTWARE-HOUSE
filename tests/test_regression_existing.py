"""Regression tests ensuring Desi Hood Cars, Shining Stars Pre School, and 9 AM automation remain intact."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import main as legacy_main
from agents.money_hunter import MoneyHunter
from agents.super_ceo import SuperCEO
from free_listings import FreeListing


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestExistingAutomationRegression(unittest.TestCase):
    def test_websites_config_preserved(self):
        cfg_path = REPO_ROOT / "config" / "websites.json"
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(data["company_name"], "Desi AI Software House")
        ids = [w["id"] for w in data["websites"]]
        self.assertIn("desi-hood-cars", ids)
        self.assertIn("shining-stars-pre-school", ids)

    def test_daily_run_workflow_preserved(self):
        wf = (REPO_ROOT / ".github" / "workflows" / "daily-run.yml").read_text(encoding="utf-8")
        self.assertIn("cron: '0 4 * * *'", wf)
        self.assertIn("python main.py", wf)

    def test_super_ceo_legacy_api_preserved(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            ceo = SuperCEO()
            res_cars = ceo.run_daily_check({"id": "desi-hood-cars", "url": "https://desi-hood-cars.vercel.app"})
            res_school = ceo.run_daily_check(
                {"id": "shining-stars-pre-school", "url": "https://shining-stars-pre-school.vercel.app"}
            )
        out = buf.getvalue()
        self.assertTrue(res_cars)
        self.assertTrue(res_school)
        self.assertIn("SuperCEO Agent Started...", out)
        self.assertIn("CEO Checking: desi-hood-cars - https://desi-hood-cars.vercel.app", out)
        self.assertIn("CEO Checking: shining-stars-pre-school - https://shining-stars-pre-school.vercel.app", out)
        self.assertIn("Status: Website is live", out)

    def test_free_listing_preserved(self):
        listing = FreeListing()
        self.assertTrue(listing.list_site({"id": "desi-hood-cars"}))
        self.assertTrue(listing.list_site({"id": "shining-stars-pre-school"}))

    def test_money_hunter_skips_school_and_hunts_cars(self):
        hunter = MoneyHunter()
        self.assertEqual(hunter.hunt({"id": "shining-stars-pre-school"}), [])

        fake_resp = MagicMock()
        fake_resp.json.return_value = {
            "elements": [
                {"tags": {"name": "Alpha Motors", "shop": "car", "phone": "+92-300-0000000"}, "lat": 31.5, "lon": 74.3},
                {"tags": {"name": "Already Has Web", "shop": "car", "website": "https://example.com"}},
            ]
        }

        with tempfile.TemporaryDirectory() as tmp:
            old_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with patch("agents.money_hunter.requests.get", return_value=fake_resp), patch(
                    "agents.money_hunter.time.sleep", return_value=None
                ):
                    leads = hunter.hunt({"id": "desi-hood-cars"})
                self.assertEqual(len(leads), 10)
                self.assertTrue((Path(tmp) / "data" / "leads.json").is_file())
            finally:
                os.chdir(old_cwd)

    def test_legacy_main_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "config").mkdir()
            shutil.copy2(REPO_ROOT / "config" / "websites.json", tmp_path / "config" / "websites.json")
            old_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with patch.object(MoneyHunter, "_hunt_in_city", return_value=[]), patch(
                    "agents.money_hunter.time.sleep", return_value=None
                ):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        legacy_main.main()
                out = buf.getvalue()
                self.assertIn("Checking desi-hood-cars...", out)
                self.assertIn("Checking shining-stars-pre-school...", out)
                self.assertIn("Daily check complete!", out)
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
