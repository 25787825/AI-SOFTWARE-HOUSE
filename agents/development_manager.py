"""Development Manager Agent: monitors managed websites, runs tests, proposes tasks, gates deploys."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import requests

from core.approval import ApprovalGate
from core.base_agent import BaseBusinessAgent
from core.config_loader import load_websites_config


class DevelopmentManagerAgent(BaseBusinessAgent):
    """Monitors website uptime/health, runs tests, proposes improvements, and gates deployments."""

    agent_name = "development_manager"

    def __init__(self, db, config=None, base_dir: Path | str | None = None) -> None:
        super().__init__(db=db, config=config, base_dir=base_dir)
        self.approval_gate = ApprovalGate(db)
        compliance = self.config.get("compliance", {})
        self.user_agent = compliance.get("user_agent", "DesiAISoftwareHouseBot/1.0")
        self.timeout = int(compliance.get("request_timeout_seconds", 15))

    def run_monitoring(self, dry_run: bool = False, run_tests: bool = False) -> Dict[str, Any]:
        return self.execute_guarded(
            "development_monitoring",
            self._monitoring_impl,
            dry_run=dry_run,
            run_tests=run_tests,
        )

    def request_deployment_approval(
        self,
        project_name: str,
        change_summary: str,
        files_changed: List[str] | None = None,
    ) -> int:
        """All production or destructive deployments must pass owner approval."""
        return self.approval_gate.request_approval(
            requested_by=self.agent_name,
            action_type="production_deploy",
            entity_type="deployment",
            entity_id=None,
            title=f"Approve production deployment for {project_name}",
            payload={
                "project_name": project_name,
                "change_summary": change_summary,
                "files_changed": files_changed or [],
                "auto_deploy": False,
            },
            compliance_notes="Destructive or production deployments require explicit owner approval.",
        )

    def _collect_targets(self) -> List[Dict[str, str]]:
        targets: List[Dict[str, str]] = []
        seen_urls = set()

        websites_cfg = load_websites_config(self.base_dir)
        for site in websites_cfg.get("websites", []):
            url = site.get("url", "").strip()
            if url and url not in seen_urls:
                seen_urls.add(url)
                targets.append(
                    {
                        "id": site.get("id", "site"),
                        "name": site.get("id", "site"),
                        "url": url,
                        "repo": site.get("repo", ""),
                        "source": "config/websites.json",
                    }
                )

        for proj in self.db.list_projects():
            url = (proj.get("website_url") or "").strip()
            if url and url not in seen_urls and proj.get("status") in ("active", "planned", "in_progress"):
                seen_urls.add(url)
                targets.append(
                    {
                        "id": f"project-{proj['id']}",
                        "name": proj["project_name"],
                        "url": url,
                        "repo": proj.get("repo") or "",
                        "source": "database/projects",
                    }
                )
        return targets

    def check_website(self, target: Dict[str, str], dry_run: bool = False) -> Dict[str, Any]:
        url = target["url"]
        if dry_run:
            return {
                "id": target["id"],
                "url": url,
                "status": "dry_run_skipped",
                "http_status": None,
                "latency_ms": 0,
                "https": url.startswith("https://"),
                "issues": [],
            }

        started = time.monotonic()
        issues: List[str] = []
        if not url.startswith("https://"):
            issues.append("Site URL does not enforce HTTPS")

        try:
            resp = requests.get(
                url,
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
                allow_redirects=True,
            )
            latency_ms = int((time.monotonic() - started) * 1000)
            if resp.status_code >= 400:
                issues.append(f"HTTP error status {resp.status_code}")
            if latency_ms > 3000:
                issues.append(f"Slow response time ({latency_ms} ms)")
            headers_lower = {k.lower() for k in resp.headers.keys()}
            if "strict-transport-security" not in headers_lower:
                issues.append("Missing Strict-Transport-Security header")
            if "x-content-type-options" not in headers_lower:
                issues.append("Missing X-Content-Type-Options header")
            return {
                "id": target["id"],
                "url": url,
                "status": "up" if resp.status_code < 400 else "error",
                "http_status": resp.status_code,
                "latency_ms": latency_ms,
                "https": str(resp.url).startswith("https://"),
                "issues": issues,
            }
        except requests.RequestException as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            return {
                "id": target["id"],
                "url": url,
                "status": "down",
                "http_status": None,
                "latency_ms": latency_ms,
                "https": url.startswith("https://"),
                "issues": [f"Request failed: {exc}"],
            }

    def run_automated_tests(self, test_dir: str = "tests") -> Dict[str, Any]:
        tests_path = self.base_dir / test_dir
        if not tests_path.is_dir():
            return {"ran": False, "passed": False, "summary": "No tests directory found."}
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", str(tests_path)],
            cwd=str(self.base_dir),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return {
            "ran": True,
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "summary": (proc.stderr or proc.stdout or "").strip()[-400:],
        }

    def generate_tasks_and_proposals(self, checks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        tasks: List[Dict[str, Any]] = []
        for check in checks:
            for issue in check.get("issues", []):
                priority = "high" if check["status"] in ("down", "error") else "medium"
                tasks.append(
                    {
                        "site": check["id"],
                        "priority": priority,
                        "issue": issue,
                        "proposed_action": (
                            f"Investigate and remediate '{issue}' on {check['url']} "
                            "(requires owner approval before deploy)."
                        ),
                    }
                )
        return tasks

    def _monitoring_impl(self, dry_run: bool = False, run_tests: bool = False) -> Dict[str, Any]:
        targets = self._collect_targets()
        checks = [self.check_website(t, dry_run=dry_run) for t in targets]
        tasks = self.generate_tasks_and_proposals(checks)
        test_result = (
            self.run_automated_tests()
            if (run_tests and not dry_run)
            else {"ran": False, "summary": "Skipped"}
        )

        report_payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dry_run": dry_run,
            "monitored_targets": checks,
            "development_tasks": tasks,
            "automated_tests": test_result,
            "deployment_policy": "Owner approval required before any production or destructive deployment.",
        }

        down_count = sum(1 for c in checks if c["status"] in ("down", "error"))
        summary = (
            f"Monitored {len(checks)} website(s) ({down_count} down/error), "
            f"generated {len(tasks)} technical task(s)."
        )
        if dry_run:
            return {
                "summary": f"[Dry-Run Read-Only] {summary}",
                "items_processed": len(checks),
                "checks": checks,
                "tasks": tasks,
                "dry_run": True,
                "read_only": True,
            }

        out_dir = self.base_dir / "reports" / "development"
        out_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).date().isoformat()
        report_path = out_dir / f"technical_report_{today}.json"
        report_path.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")
        rel_path = str(report_path.relative_to(self.base_dir))

        self.db.save_department_report(
            department=self.agent_name,
            report_type="technical",
            title="Development & Uptime Technical Report",
            summary=summary,
            metrics={
                "targets_checked": len(checks),
                "down_or_error": down_count,
                "tasks_generated": len(tasks),
            },
            report_path=rel_path,
        )
        return {
            "summary": summary,
            "items_processed": len(checks),
            "checks": checks,
            "tasks": tasks,
            "automated_tests": test_result,
            "report_path": rel_path,
        }
