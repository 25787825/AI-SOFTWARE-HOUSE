"""Tests for central orchestration CLI (business_main.py)."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import business_main


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestOrchestrator(unittest.TestCase):
    def _prepare_dir(self, tmp: str) -> Path:
        root = Path(tmp)
        (root / "config").mkdir(parents=True, exist_ok=True)
        for cfg_name in ("business_config.json", "services_catalogue.json", "websites.json"):
            shutil.copy2(REPO_ROOT / "config" / cfg_name, root / "config" / cfg_name)
        return root

    def test_cli_dry_run_status_and_emergency_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._prepare_dir(tmp)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = business_main.main(["--job", "all", "--dry-run"], base_dir=root)
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["status"], "completed")
            self.assertTrue(out["dry_run"])
            self.assertTrue(out["read_only"])
            self.assertFalse((root / "dashboard" / "data" / "dashboard_data.json").is_file())

            status_buf = io.StringIO()
            with redirect_stdout(status_buf):
                rc2 = business_main.main(["--status"], base_dir=root)
            self.assertEqual(rc2, 0)
            status_out = json.loads(status_buf.getvalue())
            self.assertFalse(status_out["emergency_stop"])
            self.assertEqual(status_out["pending_approvals"], 0)

            live_buf = io.StringIO()
            with redirect_stdout(live_buf):
                rc3 = business_main.main(["--job", "marketing_content"], base_dir=root)
            self.assertEqual(rc3, 0)
            self.assertTrue((root / "dashboard" / "data" / "dashboard_data.json").is_file())

            status_buf2 = io.StringIO()
            with redirect_stdout(status_buf2):
                business_main.main(["--status"], base_dir=root)
            self.assertGreaterEqual(json.loads(status_buf2.getvalue())["pending_approvals"], 1)

            stop_buf = io.StringIO()
            with redirect_stdout(stop_buf):
                business_main.main(["--emergency-stop", "on"], base_dir=root)
            self.assertTrue(json.loads(stop_buf.getvalue())["emergency_stop"])

            blocked_buf = io.StringIO()
            with redirect_stdout(blocked_buf):
                business_main.main(["--job", "marketing_content"], base_dir=root)
            blocked_out = json.loads(blocked_buf.getvalue())
            self.assertEqual(blocked_out["status"], "blocked_emergency_stop")

            business_main.main(["--emergency-stop", "off"], base_dir=root)


if __name__ == "__main__":
    unittest.main()
