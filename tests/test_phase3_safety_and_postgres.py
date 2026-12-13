"""Phase 3 Regression Tests: PostgreSQL persistence, read-only dry-run, and dispatch safety."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import business_main
from agents.marketing_manager import MarketingManagerAgent
from agents.sales_manager import SalesManagerAgent
from core.approval import ApprovalGate, ApprovalRequiredError
from core.config_loader import REPO_ROOT, load_business_config, load_websites_config
from core.email_provider import EmailProvider, EmailProviderDisabledError
from database.db import BusinessDatabase, _PgConnectionAdapter, _translate_qmarks_to_percent_s


class Phase3DatabaseAndSafetyTests(unittest.TestCase):
    def _table_counts(self, db: BusinessDatabase) -> dict[str, int]:
        counts: dict[str, int] = {}
        with db._connect() as conn:
            for tbl in db.REQUIRED_TABLES:
                row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()
                counts[tbl] = int(dict(row)["cnt"])
        return counts

    def test_postgres_driver_importable_and_sql_translation(self) -> None:
        import psycopg2  # noqa: F401

        translated = _translate_qmarks_to_percent_s(
            "SELECT * FROM leads WHERE city = ? AND notes = 'what?' AND stage = ?"
        )
        self.assertEqual(
            translated,
            "SELECT * FROM leads WHERE city = %s AND notes = 'what?' AND stage = %s",
        )

        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = {"id": 42}
        mock_conn.cursor.return_value = mock_cursor
        adapter = _PgConnectionAdapter(mock_conn, "psycopg2")
        cur = adapter.execute("INSERT INTO companies (name) VALUES (?)", ("Acme",))
        self.assertEqual(cur.lastrowid, 42)
        executed_sql = mock_cursor.execute.call_args[0][0]
        self.assertIn("RETURNING id", executed_sql)
        self.assertIn("%s", executed_sql)

    def test_live_postgres_persistence_when_configured(self) -> None:
        pg_url = os.environ.get("TEST_DATABASE_URL", "").strip()
        if not pg_url:
            self.skipTest("TEST_DATABASE_URL not set; skipping live PostgreSQL integration test.")

        db1 = BusinessDatabase(database_url=pg_url, strict_postgres=True)
        self.assertEqual(db1.backend, "postgresql")
        self.assertTrue(db1.live_postgres_connected)
        db1.initialize_schema()

        lead_id, created = db1.upsert_lead(
            business_name="Phase3 Postgres Verification Co",
            industry="schools",
            country="Pakistan",
            city="Lahore",
            lead_score=85,
        )
        self.assertGreater(lead_id, 0)
        db1.close()

        db2 = BusinessDatabase(database_url=pg_url, strict_postgres=True)
        fetched = db2.get_lead(lead_id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["business_name"], "Phase3 Postgres Verification Co")
        self.assertTrue(db2.get_connection_status()["all_tables_present"])
        db2.close()

    def test_sqlite_persistence_across_instances(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "persisted.db"
            db1 = BusinessDatabase(db_path=db_file)
            db1.initialize_schema()
            lead_id, created = db1.upsert_lead(
                business_name="Persistent Lead Ltd",
                industry="clinics",
                country="Pakistan",
                city="Karachi",
                lead_score=75,
            )
            self.assertTrue(created)
            db1.close()

            db2 = BusinessDatabase(db_path=db_file)
            fetched = db2.get_lead(lead_id)
            self.assertIsNotNone(fetched)
            self.assertEqual(fetched["business_name"], "Persistent Lead Ltd")
            db2.close()

    def test_dry_run_is_truly_read_only_across_all_agents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "config").mkdir(parents=True, exist_ok=True)
            for name in ("business_config.json", "services_catalogue.json", "websites.json"):
                (base / "config" / name).write_text(
                    (REPO_ROOT / "config" / name).read_text(encoding="utf-8"),
                    encoding="utf-8",
                )

            db = BusinessDatabase(db_path=base / "data" / "business.db")
            db.initialize_schema()
            db.upsert_lead("New Lead Co", "schools", "Pakistan", "Lahore", lead_score=80, stage="New")
            db.upsert_lead("Qualified Lead Co", "clinics", "UAE", "Dubai", lead_score=90, stage="Qualified")
            db.upsert_lead("Contacted Lead Co", "restaurants", "UK", "London", lead_score=85, stage="Contacted")

            before_counts = self._table_counts(db)
            config = load_business_config(base)

            res_all = business_main.run_job("all", db, config, base_dir=base, dry_run=True)
            self.assertEqual(res_all["status"], "completed")
            self.assertTrue(res_all["dry_run"])
            self.assertTrue(res_all["read_only"])

            res_weekly = business_main.run_job("weekly_report", db, config, base_dir=base, dry_run=True)
            self.assertEqual(res_weekly["status"], "completed")
            self.assertTrue(res_weekly["dry_run"])

            after_counts = self._table_counts(db)
            self.assertEqual(before_counts, after_counts)
            self.assertFalse((base / "reports").exists())
            self.assertFalse((base / "dashboard" / "data" / "dashboard_data.json").exists())
            db.close()

    def test_external_dispatch_email_and_social_remain_disabled(self) -> None:
        config = load_business_config(REPO_ROOT)
        self.assertFalse(config.get("allow_external_dispatch", True))

        db = BusinessDatabase(db_path=":memory:")
        db.initialize_schema()
        lead_id, _ = db.upsert_lead(
            "Safety Test Corp",
            "schools",
            "Pakistan",
            "Islamabad",
            public_email="info@safetytest.example",
            lead_score=90,
        )
        comm_id = db.create_communication(
            lead_id=lead_id,
            client_id=None,
            channel="email",
            recipient="info@safetytest.example",
            subject="Test",
            body="Body",
            status="awaiting_approval",
        )
        gate = ApprovalGate(db)
        approval_id = gate.request_approval(
            "sales_manager",
            "external_email",
            "communication",
            comm_id,
            "Approve test",
            {},
        )
        db.update_communication_approval(comm_id, approval_id)
        gate.approve(approval_id, reviewed_by="Owner")

        email_provider = EmailProvider(config)
        self.assertFalse(email_provider.is_enabled())
        with self.assertRaises(EmailProviderDisabledError):
            email_provider.send_approved_email(db, comm_id, dry_run=False)

        sales = SalesManagerAgent(db, config=config, base_dir=REPO_ROOT)
        with self.assertRaises(ApprovalRequiredError):
            sales.dispatch_approved_communication(comm_id)

        marketing = MarketingManagerAgent(db, config=config, base_dir=REPO_ROOT)
        with self.assertRaises(PermissionError):
            marketing.publish_approved_post(1)
        db.close()

    def test_existing_websites_and_legacy_entrypoints_preserved(self) -> None:
        self.assertTrue((REPO_ROOT / "main.py").is_file())
        self.assertTrue((REPO_ROOT / ".github" / "workflows" / "daily-run.yml").is_file())
        websites_cfg = load_websites_config(REPO_ROOT)
        websites = websites_cfg.get("websites", [])
        self.assertGreaterEqual(len(websites), 2)


if __name__ == "__main__":
    unittest.main()
