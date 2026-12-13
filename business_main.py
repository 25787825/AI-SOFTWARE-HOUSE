"""Independent central orchestration entry point for AI Software House business departments.

Existing main.py and .github/workflows/daily-run.yml remain completely independent
and continue managing Desi Hood Cars and Shining Stars Pre School at 9 AM.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from agents.business_hunter import BusinessHunterAgent
from agents.development_manager import DevelopmentManagerAgent
from agents.finance_manager import FinanceManagerAgent
from agents.marketing_manager import MarketingManagerAgent
from agents.sales_manager import SalesManagerAgent
from agents.super_ceo import SuperCEO
from core.approval import ApprovalGate
from core.config_loader import REPO_ROOT, load_business_config
from core.controls import (
    ExecutionLock,
    LockAcquisitionError,
    is_agent_enabled,
    is_emergency_stop_active,
    set_emergency_stop_file,
)
from dashboard.generator import write_dashboard_snapshot
from dashboard.server import create_server
from database.db import BusinessDatabase


VALID_JOBS = [
    "all",
    "lead_discovery",
    "lead_qualification",
    "proposal_preparation",
    "marketing_content",
    "development_monitoring",
    "finance_review",
    "daily_management_report",
    "weekly_report",
    "dashboard_refresh",
]


def build_database(config: Dict[str, Any], base_dir: Path, db_path_override: str | None = None) -> BusinessDatabase:
    sqlite_rel = db_path_override or config.get("database", {}).get("sqlite_path", "data/business.db")
    sqlite_path = Path(sqlite_rel)
    if not sqlite_path.is_absolute():
        sqlite_path = base_dir / sqlite_path
    db = BusinessDatabase(db_path=sqlite_path)
    db.initialize_schema()
    return db


def run_job(
    job_name: str,
    db: BusinessDatabase,
    config: Dict[str, Any],
    base_dir: Path = REPO_ROOT,
    dry_run: bool = False,
    max_cities: int | None = None,
    limit: int | None = None,
) -> Dict[str, Any]:
    if job_name not in VALID_JOBS:
        raise ValueError(f"Unknown job '{job_name}'. Valid choices: {VALID_JOBS}")

    lock_cfg = config.get("locks", {})
    lock_dir = Path(lock_cfg.get("lock_dir", "data/locks"))
    if not lock_dir.is_absolute():
        lock_dir = base_dir / lock_dir
    ttl_seconds = int(lock_cfg.get("lock_ttl_seconds", 3600))

    try:
        with ExecutionLock(f"orchestrator_{job_name}", lock_dir=lock_dir, ttl_seconds=ttl_seconds):
            return _dispatch_job(
                job_name=job_name,
                db=db,
                config=config,
                base_dir=base_dir,
                dry_run=dry_run,
                max_cities=max_cities,
                limit=limit,
            )
    except LockAcquisitionError as exc:
        return {"job": job_name, "status": "skipped_locked", "reason": str(exc)}


def _dispatch_job(
    job_name: str,
    db: BusinessDatabase,
    config: Dict[str, Any],
    base_dir: Path,
    dry_run: bool,
    max_cities: int | None,
    limit: int | None,
) -> Dict[str, Any]:
    hunter = BusinessHunterAgent(db, config=config, base_dir=base_dir)
    sales = SalesManagerAgent(db, config=config, base_dir=base_dir)
    marketing = MarketingManagerAgent(db, config=config, base_dir=base_dir)
    dev = DevelopmentManagerAgent(db, config=config, base_dir=base_dir)
    finance = FinanceManagerAgent(db, config=config, base_dir=base_dir)
    ceo = SuperCEO(db=db, config=config, base_dir=base_dir, quiet=True)

    if job_name == "lead_discovery":
        res = hunter.run_discovery(max_cities=max_cities, dry_run=dry_run)
        if not dry_run:
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "lead_qualification":
        res = sales.run_qualification(dry_run=dry_run)
        if not dry_run:
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "proposal_preparation":
        res = sales.run_proposal_preparation(limit=limit, dry_run=dry_run)
        if not dry_run:
            sales.run_follow_up_scheduling(dry_run=False)
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "marketing_content":
        res = marketing.run_marketing_cycle(dry_run=dry_run)
        if not dry_run:
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "development_monitoring":
        res = dev.run_monitoring(dry_run=dry_run, run_tests=False)
        if not dry_run:
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "finance_review":
        res = finance.run_financial_review(dry_run=dry_run)
        if not dry_run:
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "daily_management_report":
        res = ceo.generate_daily_management_report(db=db, dry_run=dry_run)
        if not dry_run:
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "weekly_report":
        res = ceo.generate_weekly_report(db=db, dry_run=dry_run)
        if not dry_run:
            write_dashboard_snapshot(db, config, base_dir=base_dir)
        return res

    if job_name == "dashboard_refresh":
        if dry_run:
            return {"job": "dashboard_refresh", "status": "completed", "dry_run": True, "read_only": True}
        snap = write_dashboard_snapshot(db, config, base_dir=base_dir)
        return {"job": "dashboard_refresh", "status": "completed", "snapshot_path": str(snap)}

    # job_name == "all"
    results: Dict[str, Any] = {}
    results["business_hunter"] = hunter.run_discovery(max_cities=max_cities, dry_run=dry_run)
    results["sales_qualification"] = sales.run_qualification(dry_run=dry_run)
    results["sales_proposals"] = sales.run_proposal_preparation(limit=limit, dry_run=dry_run)
    results["sales_follow_ups"] = sales.run_follow_up_scheduling(dry_run=dry_run)
    results["marketing_manager"] = marketing.run_marketing_cycle(dry_run=dry_run)
    results["development_manager"] = dev.run_monitoring(dry_run=dry_run, run_tests=False)
    results["finance_manager"] = finance.run_financial_review(dry_run=dry_run)
    results["super_ceo"] = ceo.generate_daily_management_report(db=db, dry_run=dry_run)
    snapshot = None if dry_run else write_dashboard_snapshot(db, config, base_dir=base_dir)
    return {
        "job": "all",
        "status": "completed",
        "dry_run": dry_run,
        "read_only": dry_run,
        "snapshot_path": str(snapshot) if snapshot else None,
        "departments": results,
    }


def get_system_status(db: BusinessDatabase, config: Dict[str, Any], base_dir: Path = REPO_ROOT) -> Dict[str, Any]:
    stopped, reason = is_emergency_stop_active(config, base_dir)
    gate = ApprovalGate(db)
    return {
        "company_name": config.get("company_name", "Desi AI Software House"),
        "emergency_stop": stopped,
        "emergency_stop_reason": reason,
        "allow_external_dispatch": bool(config.get("allow_external_dispatch", False)),
        "database": db.get_connection_status(),
        "agents": {
            name: is_agent_enabled(name, config)
            for name in config.get("agents", {}).keys()
        },
        "pending_approvals": len(gate.list_pending()),
        "kpis": db.get_dashboard_metrics()["kpis"],
    }


def main(argv: List[str] | None = None, base_dir: Path | str | None = None) -> int:
    root = Path(base_dir) if base_dir else REPO_ROOT
    parser = argparse.ArgumentParser(description="AI Software House Central Business Orchestrator")
    parser.add_argument("--job", choices=VALID_JOBS, help="Business orchestration job to execute")
    parser.add_argument("--dry-run", action="store_true", help="Skip external HTTP/Overpass requests")
    parser.add_argument("--max-cities", type=int, default=None, help="Limit cities per BusinessHunter run")
    parser.add_argument("--limit", type=int, default=None, help="Limit items processed (e.g. proposals)")
    parser.add_argument("--db-path", type=str, default=None, help="Override SQLite database path")
    parser.add_argument("--status", action="store_true", help="Print JSON system health & KPIs")
    parser.add_argument("--approve", type=int, default=None, help="Approve pending item ID in approval_queue")
    parser.add_argument("--reject", type=int, default=None, help="Reject pending item ID in approval_queue")
    parser.add_argument("--reviewer", type=str, default="Owner", help="Reviewer name for approvals")
    parser.add_argument("--notes", type=str, default="", help="Review notes for approvals")
    parser.add_argument("--emergency-stop", choices=["on", "off"], default=None, help="Toggle emergency stop sentinel")
    parser.add_argument("--serve-dashboard", action="store_true", help="Start local business dashboard HTTP server")
    parser.add_argument("--port", type=int, default=8080, help="Port for dashboard HTTP server")
    args = parser.parse_args(argv)

    config = load_business_config(root)

    if args.emergency_stop is not None:
        enabled = args.emergency_stop == "on"
        sentinel = set_emergency_stop_file(enabled, base_dir=root)
        print(json.dumps({"emergency_stop": enabled, "sentinel_path": str(sentinel)}, indent=2))
        return 0

    db = build_database(config, root, db_path_override=args.db_path)
    try:
        if args.approve is not None:
            res = ApprovalGate(db).approve(args.approve, reviewed_by=args.reviewer, notes=args.notes)
            write_dashboard_snapshot(db, config, base_dir=root)
            print(json.dumps(res, indent=2))
            return 0

        if args.reject is not None:
            res = ApprovalGate(db).reject(args.reject, reviewed_by=args.reviewer, notes=args.notes)
            write_dashboard_snapshot(db, config, base_dir=root)
            print(json.dumps(res, indent=2))
            return 0

        if args.status:
            print(json.dumps(get_system_status(db, config, base_dir=root), indent=2))
            return 0

        if args.serve_dashboard:
            write_dashboard_snapshot(db, config, base_dir=root)
            server = create_server(db, config, port=args.port, base_dir=root)
            print(f"Serving AI Software House Dashboard on http://127.0.0.1:{server.server_address[1]}")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                server.server_close()
            return 0

        job = args.job or "all"
        outcome = run_job(
            job_name=job,
            db=db,
            config=config,
            base_dir=root,
            dry_run=args.dry_run,
            max_cities=args.max_cities,
            limit=args.limit,
        )
        print(json.dumps(outcome, indent=2, default=str))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
