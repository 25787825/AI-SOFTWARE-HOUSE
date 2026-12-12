"""Tests for security controls, locks, approval gates, robots.txt, and opt-outs."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.approval import ApprovalGate, ApprovalRequiredError
from core.compliance import RobotsChecker, validate_outreach_allowed
from core.controls import (
    ExecutionLock,
    LockAcquisitionError,
    is_agent_enabled,
    is_emergency_stop_active,
    set_emergency_stop_file,
)
from database.db import BusinessDatabase


class TestControlsAndSecurity(unittest.TestCase):
    def test_emergency_stop_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stopped, _ = is_emergency_stop_active({"emergency_stop": False}, base_dir=tmp_path)
            self.assertFalse(stopped)

            set_emergency_stop_file(True, reason="Maintenance", base_dir=tmp_path)
            stopped, _ = is_emergency_stop_active({"emergency_stop": False}, base_dir=tmp_path)
            self.assertTrue(stopped)

            set_emergency_stop_file(False, base_dir=tmp_path)
            stopped, _ = is_emergency_stop_active({"emergency_stop": False}, base_dir=tmp_path)
            self.assertFalse(stopped)

            with patch.dict(os.environ, {"EMERGENCY_STOP": "true"}):
                stopped, _ = is_emergency_stop_active({"emergency_stop": False}, base_dir=tmp_path)
                self.assertTrue(stopped)

    def test_agent_enable_disable_toggle(self):
        cfg = {"agents": {"business_hunter": {"enabled": False}, "sales_manager": {"enabled": True}}}
        self.assertFalse(is_agent_enabled("business_hunter", cfg))
        self.assertTrue(is_agent_enabled("sales_manager", cfg))
        with patch.dict(os.environ, {"AGENT_SALES_MANAGER_ENABLED": "false"}):
            self.assertFalse(is_agent_enabled("sales_manager", cfg))

    def test_execution_lock_prevents_duplicates_and_recovers_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_dir = Path(tmp) / "locks"
            with ExecutionLock("daily_job", lock_dir=lock_dir, ttl_seconds=60):
                with self.assertRaises(LockAcquisitionError):
                    with ExecutionLock("daily_job", lock_dir=lock_dir, ttl_seconds=60):
                        pass

            stale_lock = lock_dir / "stale_job.lock"
            stale_lock.write_text("{}", encoding="utf-8")
            old_ts = time.time() - 120
            os.utime(stale_lock, (old_ts, old_ts))
            with ExecutionLock("stale_job", lock_dir=lock_dir, ttl_seconds=10):
                self.assertTrue(stale_lock.exists())
            self.assertFalse(stale_lock.exists())

    def test_approval_gate_blocks_until_approved_and_dispatch_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = BusinessDatabase(db_path=Path(tmp) / "test.db", database_url="")
            db.initialize_schema()
            try:
                gate = ApprovalGate(db)
                aid = gate.request_approval("sales_manager", "external_email", "communication", 1, "Send email")
                with self.assertRaises(ApprovalRequiredError):
                    gate.assert_dispatch_permitted(aid, {"allow_external_dispatch": True})

                gate.approve(aid, reviewed_by="Owner")
                with self.assertRaises(ApprovalRequiredError):
                    gate.assert_dispatch_permitted(aid, {"allow_external_dispatch": False})

                gate.assert_dispatch_permitted(aid, {"allow_external_dispatch": True})
            finally:
                db.close()

    def test_robots_checker_and_opt_out_enforcement(self):
        resp_disallow = MagicMock()
        resp_disallow.status_code = 200
        resp_disallow.text = "User-agent: *\nDisallow: /\n"

        checker = RobotsChecker(user_agent="DesiAISoftwareHouseBot/1.0")
        with patch("core.compliance.requests.get", return_value=resp_disallow):
            self.assertFalse(checker.can_fetch("https://blocked.example.com/about"))

        with tempfile.TemporaryDirectory() as tmp:
            db = BusinessDatabase(db_path=Path(tmp) / "test.db", database_url="")
            db.initialize_schema()
            try:
                lead_id, _ = db.upsert_lead(
                    business_name="OptOut Bakery",
                    industry="shops",
                    public_email="info@bakery.example",
                )
                allowed, _ = validate_outreach_allowed(db, lead_id)
                self.assertTrue(allowed)

                db.mark_lead_opted_out(lead_id, reason="Requested removal")
                allowed_after, _ = validate_outreach_allowed(db, lead_id)
                self.assertFalse(allowed_after)
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
