"""Tests for all 5 new business department agents and extended SuperCEO."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agents.business_hunter import BusinessHunterAgent
from agents.development_manager import DevelopmentManagerAgent
from agents.finance_manager import FinanceManagerAgent
from agents.marketing_manager import MarketingManagerAgent
from agents.sales_manager import SalesManagerAgent
from agents.super_ceo import SuperCEO
from core.config_loader import load_business_config
from database.db import BusinessDatabase


REPO_ROOT = Path(__file__).resolve().parent.parent


def prepare_workspace(tmp_dir: str) -> tuple[Path, dict, BusinessDatabase]:
    root = Path(tmp_dir)
    (root / "config").mkdir(parents=True, exist_ok=True)
    for cfg_name in ("business_config.json", "services_catalogue.json", "websites.json"):
        shutil.copy2(REPO_ROOT / "config" / cfg_name, root / "config" / cfg_name)
    config = load_business_config(root)
    db = BusinessDatabase(db_path=root / "data" / "business.db", database_url="")
    db.initialize_schema()
    return root, config, db


class TestDepartmentAgents(unittest.TestCase):
    def test_business_hunter_and_sales_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, config, db = prepare_workspace(tmp)
            try:
                hunter = BusinessHunterAgent(db, config=config, base_dir=root)
                ingest = hunter.ingest_public_records(
                    [
                        {
                            "business_name": "Sunrise Public School",
                            "industry": "schools",
                            "country": "Pakistan",
                            "city": "Lahore",
                            "public_email": "admissions@sunrise.example",
                        },
                        {
                            "business_name": "Sunrise Public School",
                            "industry": "schools",
                            "country": "Pakistan",
                            "city": "Lahore",
                        },
                    ]
                )
                self.assertEqual(ingest["new_leads"], 1)
                self.assertEqual(ingest["duplicates_skipped"], 1)
                lead = db.get_lead(ingest["lead_ids"][0])
                self.assertEqual(lead["website_status"], "none")
                self.assertGreaterEqual(lead["lead_score"], 50)

                sales = SalesManagerAgent(db, config=config, base_dir=root)
                qual = sales.run_qualification()
                self.assertEqual(len(qual["qualified_ids"]), 1)

                prep = sales.run_proposal_preparation()
                self.assertEqual(prep["items_processed"], 1)
                updated_lead = db.get_lead(lead["id"])
                self.assertEqual(updated_lead["stage"], "Awaiting Approval")

                comm_id = prep["prepared"][0]["communication_id"]
                with self.assertRaises(PermissionError):
                    sales.dispatch_approved_communication(comm_id)
            finally:
                db.close()

    def test_marketing_manager_assets_and_honest_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, config, db = prepare_workspace(tmp)
            try:
                mkt = MarketingManagerAgent(db, config=config, base_dir=root)
                res = mkt.run_marketing_cycle()
                self.assertEqual(res["status"], "completed")
                self.assertTrue(len(res["posts"]) >= 1)
                self.assertTrue(len(res["posters"]) >= 1)
                poster_path = root / res["posters"][0]["path"]
                self.assertTrue(poster_path.is_file())
                self.assertEqual(res["performance"]["published_campaigns"], 0)
            finally:
                db.close()

    def test_development_manager_monitoring_and_deploy_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, config, db = prepare_workspace(tmp)
            try:
                fake_resp = MagicMock()
                fake_resp.status_code = 200
                fake_resp.url = "https://desi-hood-cars.vercel.app"
                fake_resp.headers = {}

                dev = DevelopmentManagerAgent(db, config=config, base_dir=root)
                with patch("agents.development_manager.requests.get", return_value=fake_resp):
                    res = dev.run_monitoring(dry_run=False, run_tests=False)
                self.assertEqual(res["status"], "completed")
                self.assertEqual(len(res["checks"]), 2)

                approval_id = dev.request_deployment_approval("desi-hood-cars", "Add HSTS header", ["vercel.json"])
                approval = db.get_approval(approval_id)
                self.assertEqual(approval["action_type"], "production_deploy")
                self.assertEqual(approval["status"], "pending")
            finally:
                db.close()

    def test_finance_manager_honest_tracking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, config, db = prepare_workspace(tmp)
            try:
                fin = FinanceManagerAgent(db, config=config, base_dir=root)
                empty_summary = fin.calculate_financial_summary()
                self.assertEqual(empty_summary["verified_revenue"], 0.0)
                self.assertFalse(empty_summary["revenue_claim_allowed"])

                cp = fin.record_client_project(
                    client_name="Al-Noor Clinic",
                    project_name="Clinic Portal",
                    service_type="hospital-and-medical-websites",
                    budget=1200.0,
                    is_recurring=True,
                    recurring_monthly_fee=89.0,
                )
                inv = fin.create_invoice("INV-2026-001", 1200.0, client_id=cp["client_id"], project_id=cp["project_id"], require_approval=False)

                with self.assertRaises(ValueError):
                    fin.record_verified_payment(inv["invoice_id"], 500.0, "Bank", "", "Owner")

                fin.record_verified_payment(inv["invoice_id"], 1200.0, "Bank Transfer", "TXN-9981", "Owner")
                fin.record_expense("Hosting", "Cloud VM", 100.0, vendor="CloudCo")
                summary = fin.calculate_financial_summary()
                self.assertEqual(summary["verified_revenue"], 1200.0)
                self.assertEqual(summary["total_expenses"], 100.0)
                self.assertEqual(summary["estimated_profit"], 1100.0)
                self.assertTrue(summary["revenue_claim_allowed"])
            finally:
                db.close()

    def test_super_ceo_executive_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, config, db = prepare_workspace(tmp)
            try:
                ceo = SuperCEO(db=db, config=config, base_dir=root)
                daily = ceo.generate_daily_management_report()
                weekly = ceo.generate_weekly_report()
                self.assertEqual(daily["status"], "completed")
                self.assertEqual(weekly["status"], "completed")
                self.assertTrue((root / daily["report_path"]).is_file())
                self.assertTrue((root / weekly["report_path"]).is_file())
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
