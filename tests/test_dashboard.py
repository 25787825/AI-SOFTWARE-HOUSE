"""Tests for central business dashboard generator, CSV/JSON exports, and HTTP server."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

import requests

from core.approval import ApprovalGate
from core.config_loader import load_business_config
from dashboard.generator import build_dashboard_payload, export_report_csv, export_report_json
from dashboard.server import create_server
from database.db import BusinessDatabase


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestDashboard(unittest.TestCase):
    def _setup_root(self, tmp: str) -> tuple[Path, dict, BusinessDatabase]:
        root = Path(tmp)
        (root / "config").mkdir(parents=True, exist_ok=True)
        shutil.copytree(REPO_ROOT / "dashboard", root / "dashboard", dirs_exist_ok=True)
        for cfg_name in ("business_config.json", "services_catalogue.json", "websites.json"):
            shutil.copy2(REPO_ROOT / "config" / cfg_name, root / "config" / cfg_name)
        cfg = load_business_config(root)
        db = BusinessDatabase(db_path=root / "data" / "business.db", database_url="")
        db.initialize_schema()
        return root, cfg, db

    def test_dashboard_payload_filters_and_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cfg, db = self._setup_root(tmp)
            try:
                db.upsert_lead("Green Hotel", "hotels", country="UAE", city="Dubai", lead_score=75)
                db.upsert_lead("Apex Auto", "car_dealers", country="Pakistan", city="Lahore", lead_score=65)

                payload = build_dashboard_payload(db, cfg, base_dir=root, industry="hotels")
                self.assertEqual(payload["kpis"]["total_leads"], 1)
                self.assertIn("monthly_revenue", payload["kpis"])
                self.assertIn("estimated_profit", payload["kpis"])

                csv_text = export_report_csv(db, report_type="leads")
                self.assertIn("Green Hotel", csv_text)
                self.assertIn("Apex Auto", csv_text)

                json_text = export_report_json(db, cfg, report_type="finance", base_dir=root)
                self.assertEqual(json.loads(json_text)["financial_summary"]["verified_revenue"], 0.0)
            finally:
                db.close()

    def test_dashboard_http_server_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cfg, db = self._setup_root(tmp)
            try:
                aid = ApprovalGate(db).request_approval("sales_manager", "external_email", "communication", 1, "Test Email")
                server = create_server(db, cfg, host="127.0.0.1", port=0, base_dir=root)
                port = server.server_address[1]
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    health = requests.get(f"http://127.0.0.1:{port}/api/health", timeout=5)
                    self.assertEqual(health.status_code, 200)
                    self.assertTrue(health.json()["ok"])

                    dash = requests.get(f"http://127.0.0.1:{port}/api/dashboard", timeout=5)
                    self.assertEqual(dash.status_code, 200)
                    self.assertEqual(dash.json()["kpis"]["pending_approvals"], 1)

                    approve_resp = requests.post(
                        f"http://127.0.0.1:{port}/api/approvals/{aid}/approve",
                        json={"reviewed_by": "Owner", "notes": "Approved"},
                        timeout=5,
                    )
                    self.assertEqual(approve_resp.status_code, 200)
                    self.assertEqual(approve_resp.json()["approval"]["status"], "approved")

                    csv_resp = requests.get(f"http://127.0.0.1:{port}/api/export?type=leads&format=csv", timeout=5)
                    self.assertEqual(csv_resp.status_code, 200)
                    self.assertIn("text/csv", csv_resp.headers["Content-Type"])
                finally:
                    server.shutdown()
                    server.server_close()
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
