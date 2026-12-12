"""Tests for the Central Business Database layer (SQLite + PostgreSQL schema parity)."""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

from database.db import BusinessDatabase


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestBusinessDatabase(unittest.TestCase):
    def test_all_16_tables_present_in_sqlite_and_postgres(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = BusinessDatabase(db_path=Path(tmp) / "test.db", database_url="")
            db.initialize_schema()
            try:
                tables = set(db.get_table_names())
                for req in BusinessDatabase.REQUIRED_TABLES:
                    self.assertIn(req, tables)
                status = db.get_connection_status()
                self.assertTrue(status["all_tables_present"])
                self.assertFalse(status["live_postgres_connected"])
                self.assertTrue(status["postgres_schema_ready"])
            finally:
                db.close()

        pg_sql = (REPO_ROOT / "database" / "schema_postgres.sql").read_text(encoding="utf-8")
        pg_tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)\s*\(", pg_sql))
        for req in BusinessDatabase.REQUIRED_TABLES:
            self.assertIn(req, pg_tables)

    def test_lead_dedup_and_stage_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = BusinessDatabase(db_path=Path(tmp) / "test.db", database_url="")
            db.initialize_schema()
            try:
                lead_id1, is_new1 = db.upsert_lead(
                    business_name="City Care Clinic",
                    industry="clinics",
                    country="Pakistan",
                    city="Lahore",
                    lead_score=70,
                )
                lead_id2, is_new2 = db.upsert_lead(
                    business_name="  city care clinic ",
                    industry="clinics",
                    country="pakistan",
                    city="lahore",
                    lead_score=80,
                )
                self.assertTrue(is_new1)
                self.assertFalse(is_new2)
                self.assertEqual(lead_id1, lead_id2)
                lead = db.get_lead(lead_id1)
                self.assertEqual(lead["lead_score"], 80)

                with self.assertRaises(ValueError):
                    db.update_lead_stage(lead_id1, "InvalidStage")
            finally:
                db.close()

    def test_honest_postgres_status_when_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = BusinessDatabase(
                db_path=Path(tmp) / "test.db",
                database_url="postgresql://user:pass@127.0.0.1:59999/nonexistent",
            )
            db.initialize_schema()
            try:
                status = db.get_connection_status()
                self.assertFalse(status["live_postgres_connected"])
                self.assertEqual(status["backend"], "sqlite")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
