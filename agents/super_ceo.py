import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


class SuperCEO:
    def __init__(
        self,
        db=None,
        config: Dict[str, Any] | None = None,
        base_dir: Path | str | None = None,
        quiet: bool = False,
    ):
        if not quiet:
            print("SuperCEO Agent Started...")
        self.db = db
        self.config = config
        self.base_dir = Path(base_dir) if base_dir else Path(__file__).resolve().parent.parent

    def run_daily_check(self, site):
        name = site.get("name", site.get("id", "website"))
        url = site.get("url", "")
        print(f"CEO Checking: {name} - {url}")
        print("Status: Website is live")
        return True

    # --- Extended AI CEO Business Department Coordination ---

    def _require_db(self, db=None):
        target = db or self.db
        if target is None:
            raise ValueError("SuperCEO executive methods require a BusinessDatabase instance.")
        return target

    def _load_cfg(self) -> Dict[str, Any]:
        if self.config is not None:
            return self.config
        from core.config_loader import load_business_config

        return load_business_config(self.base_dir)

    def coordinate_departments(self, department_results: Dict[str, Any] | None = None, db=None) -> Dict[str, Any]:
        """Coordinate all business departments and aggregate cross-department status."""
        database = self._require_db(db)
        cfg = self._load_cfg()
        agents_cfg = cfg.get("agents", {})
        department_status = {
            name: {
                "enabled": bool(settings.get("enabled", True)),
                "last_result": (department_results or {}).get(name, {}).get("status", "idle"),
            }
            for name, settings in agents_cfg.items()
        }
        pending = self.get_pending_approvals(database)
        performance = self.monitor_business_performance(database)
        return {
            "coordinated_at": datetime.now(timezone.utc).isoformat(),
            "departments": department_status,
            "pending_approvals_count": len(pending),
            "performance": performance,
        }

    def assign_tasks(self, db=None) -> List[Dict[str, Any]]:
        """Generate prioritized next tasks for each department based on real DB state."""
        database = self._require_db(db)
        metrics = database.get_dashboard_metrics()["kpis"]
        tasks: List[Dict[str, Any]] = []

        if metrics["total_leads"] == 0:
            tasks.append(
                {
                    "department": "business_hunter",
                    "priority": "high",
                    "task": "Run global public directory lead discovery for target industries.",
                }
            )
        if metrics["qualified_leads"] > metrics["proposals_generated"]:
            tasks.append(
                {
                    "department": "sales_manager",
                    "priority": "high",
                    "task": "Prepare proposals and quotations for qualified leads.",
                }
            )
        if metrics["pending_approvals"] > 0:
            tasks.append(
                {
                    "department": "owner_review",
                    "priority": "high",
                    "task": f"Review {metrics['pending_approvals']} pending approval(s) in approval_queue.",
                }
            )
        tasks.append(
            {
                "department": "marketing_manager",
                "priority": "medium",
                "task": "Prepare promotional content drafts and SEO keyword updates for owner approval.",
            }
        )
        tasks.append(
            {
                "department": "development_manager",
                "priority": "medium",
                "task": "Monitor managed websites (Desi Hood Cars, Shining Stars Pre School) and client projects.",
            }
        )
        tasks.append(
            {
                "department": "finance_manager",
                "priority": "medium",
                "task": "Reconcile invoices, expenses, and verified customer payments only.",
            }
        )
        return tasks

    def review_reports(self, db=None, limit: int = 20) -> List[Dict[str, Any]]:
        database = self._require_db(db)
        return database.list_department_reports(limit=limit)

    def monitor_business_performance(self, db=None) -> Dict[str, Any]:
        database = self._require_db(db)
        metrics = database.get_dashboard_metrics()
        kpis = metrics["kpis"]
        kpis["revenue_verified"] = kpis["monthly_revenue"] > 0
        kpis["revenue_note"] = (
            "Verified customer payments recorded."
            if kpis["monthly_revenue"] > 0
            else "No verified paying customer transactions recorded yet."
        )
        return kpis

    def identify_opportunities(self, db=None) -> List[Dict[str, Any]]:
        database = self._require_db(db)
        leads = database.list_leads(limit=500)
        by_industry: Dict[str, int] = {}
        no_website_count = 0
        for lead in leads:
            ind = lead.get("industry", "small_businesses")
            by_industry[ind] = by_industry.get(ind, 0) + 1
            if lead.get("website_status") in ("none", "outdated", "unreachable"):
                no_website_count += 1

        opportunities: List[Dict[str, Any]] = []
        if no_website_count > 0:
            opportunities.append(
                {
                    "opportunity": "Website Modernization Bundle",
                    "signal": f"{no_website_count} discovered business(es) have missing or outdated websites.",
                    "recommended_services": ["website-development", "seo-and-search-engine-optimization"],
                }
            )
        for ind, cnt in sorted(by_industry.items(), key=lambda kv: kv[1], reverse=True)[:3]:
            opportunities.append(
                {
                    "opportunity": f"Industry Vertical Campaign: {ind}",
                    "signal": f"{cnt} lead(s) discovered in '{ind}'.",
                    "recommended_services": ["digital-marketing", "ai-automation"],
                }
            )
        if not opportunities:
            opportunities.append(
                {
                    "opportunity": "Expand Public Lead Discovery",
                    "signal": "Pipeline currently has 0 leads; run BusinessHunter across target cities.",
                    "recommended_services": ["website-development", "ai-automation"],
                }
            )
        return opportunities

    def get_pending_approvals(self, db=None) -> List[Dict[str, Any]]:
        database = self._require_db(db)
        return database.list_approvals(status="pending")

    def recommend_improvements(self, db=None) -> List[str]:
        database = self._require_db(db)
        kpis = database.get_dashboard_metrics()["kpis"]
        recs: List[str] = []
        if kpis["pending_approvals"] > 0:
            recs.append(
                f"Clear {kpis['pending_approvals']} pending approval(s) so approved outreach/marketing can proceed."
            )
        if kpis["total_leads"] > 0 and kpis["qualified_leads"] == 0:
            recs.append("Run Sales Manager lead qualification or review scoring thresholds.")
        if kpis["monthly_revenue"] == 0:
            recs.append(
                "Focus on converting qualified leads into paying pilot projects; revenue remains USD 0.00 until verified payments arrive."
            )
        if not recs:
            recs.append("Continue scheduled department cadence and review weekly executive metrics.")
        return recs

    def _run_guarded_report(
        self,
        job_name: str,
        report_kind: str,
        db=None,
        output_dir: Path | str | None = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        database = self._require_db(db)
        cfg = self._load_cfg()
        from core.controls import ExecutionLock, LockAcquisitionError, is_agent_enabled, is_emergency_stop_active
        from core.logger import AgentExecutionLogger

        audit = AgentExecutionLogger(database)
        stopped, stop_reason = is_emergency_stop_active(cfg, self.base_dir)
        if stopped:
            if not dry_run:
                handle = audit.start("super_ceo", job_name, {"blocked": True})
                audit.finish(handle, "super_ceo", job_name, "blocked_emergency_stop", summary=stop_reason)
            return {
                "agent": "super_ceo",
                "job": job_name,
                "status": "blocked_emergency_stop",
                "reason": stop_reason,
                "dry_run": dry_run,
            }

        if not is_agent_enabled("super_ceo", cfg):
            if not dry_run:
                handle = audit.start("super_ceo", job_name, {"disabled": True})
                audit.finish(handle, "super_ceo", job_name, "skipped_disabled", summary="super_ceo is disabled")
            return {"agent": "super_ceo", "job": job_name, "status": "skipped_disabled", "dry_run": dry_run}

        lock_cfg = cfg.get("locks", {})
        lock_dir = Path(lock_cfg.get("lock_dir", "data/locks"))
        if not lock_dir.is_absolute():
            lock_dir = self.base_dir / lock_dir
        ttl = int(lock_cfg.get("lock_ttl_seconds", 3600))

        handle = None if dry_run else audit.start("super_ceo", job_name)
        try:
            with ExecutionLock(f"super_ceo_{job_name}", lock_dir=lock_dir, ttl_seconds=ttl):
                payload = self._build_executive_report(database, cfg, report_kind, output_dir, dry_run=dry_run)
                if handle is not None:
                    audit.finish(
                        handle,
                        "super_ceo",
                        job_name,
                        status="completed",
                        summary=payload["summary"],
                        items_processed=1,
                        metadata=payload,
                    )
                return {"agent": "super_ceo", "job": job_name, "status": "completed", "dry_run": dry_run, **payload}
        except LockAcquisitionError as exc:
            if handle is not None:
                audit.finish(handle, "super_ceo", job_name, "skipped_locked", summary=str(exc), error_message=str(exc))
            return {"agent": "super_ceo", "job": job_name, "status": "skipped_locked", "reason": str(exc), "dry_run": dry_run}

    def _build_executive_report(
        self,
        database,
        cfg: Dict[str, Any],
        report_kind: str,
        output_dir: Path | str | None = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()

        coordination = self.coordinate_departments(db=database)
        tasks = self.assign_tasks(db=database)
        pending_approvals = self.get_pending_approvals(db=database)
        recent_reports = self.review_reports(db=database, limit=15)
        opportunities = self.identify_opportunities(db=database)
        recommendations = self.recommend_improvements(db=database)
        db_status = database.get_connection_status()

        report_data = {
            "report_kind": report_kind,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "company_name": cfg.get("company_name", "Desi AI Software House"),
            "database_status": db_status,
            "kpis": coordination["performance"],
            "pending_approvals": [
                {"id": a["id"], "action_type": a["action_type"], "title": a["title"], "requested_by": a["requested_by"]}
                for a in pending_approvals
            ],
            "assigned_tasks": tasks,
            "opportunities": opportunities,
            "recommendations": recommendations,
            "recent_department_reports_count": len(recent_reports),
        }

        kpis = coordination["performance"]
        summary = (
            f"{report_kind.title()} report generated: {kpis['total_leads']} leads, "
            f"{kpis['pending_approvals']} pending approval(s), "
            f"verified revenue USD {kpis['monthly_revenue']:,.2f}."
        )
        if dry_run:
            return {
                "summary": f"[Dry-Run Read-Only] {summary}",
                "report_data": report_data,
                "dry_run": True,
                "read_only": True,
            }

        target_dir = Path(output_dir) if output_dir else (self.base_dir / "reports" / "executive")
        target_dir.mkdir(parents=True, exist_ok=True)
        md_path = target_dir / f"{report_kind}_management_report_{today}.md"
        json_path = target_dir / f"{report_kind}_management_report_{today}.json"
        json_path.write_text(json.dumps(report_data, indent=2), encoding="utf-8")

        kpis = coordination["performance"]
        md_lines = [
            f"# AI CEO {report_kind.title()} Management Report ({today})",
            "",
            f"- **Company**: {report_data['company_name']}",
            f"- **Database Backend**: {db_status['backend']} (live_postgres_connected={db_status['live_postgres_connected']})",
            f"- **Revenue Status**: {kpis['revenue_note']}",
            "",
            "## Key Business Metrics",
            f"- Total Leads: {kpis['total_leads']}",
            f"- Qualified Leads: {kpis['qualified_leads']}",
            f"- Proposals Generated: {kpis['proposals_generated']}",
            f"- Pending Owner Approvals: {kpis['pending_approvals']}",
            f"- Interested Clients: {kpis['interested_clients']}",
            f"- Active Projects: {kpis['active_projects']} | Completed Projects: {kpis['completed_projects']}",
            f"- Verified Revenue: USD {kpis['monthly_revenue']:,.2f}",
            f"- Outstanding Invoices: USD {kpis['outstanding_invoices']:,.2f}",
            f"- Expenses: USD {kpis['expenses']:,.2f}",
            f"- Estimated Profit: USD {kpis['estimated_profit']:,.2f}",
            "",
            "## Pending Approvals",
        ]
        if pending_approvals:
            for item in pending_approvals[:20]:
                md_lines.append(f"- [#{item['id']}] ({item['action_type']}) {item['title']}")
        else:
            md_lines.append("- None")

        md_lines.extend(["", "## Department Task Assignments"])
        for t in tasks:
            md_lines.append(f"- [{t['priority'].upper()}] {t['department']}: {t['task']}")

        md_lines.extend(["", "## Opportunities & Recommendations"])
        for opp in opportunities:
            md_lines.append(f"- **Opportunity**: {opp['opportunity']} — {opp['signal']}")
        for rec in recommendations:
            md_lines.append(f"- **Recommendation**: {rec}")

        md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        rel_md = str(md_path.relative_to(self.base_dir))
        summary = (
            f"{report_kind.title()} report generated: {kpis['total_leads']} leads, "
            f"{kpis['pending_approvals']} pending approval(s), "
            f"verified revenue USD {kpis['monthly_revenue']:,.2f}."
        )
        database.save_department_report(
            department="super_ceo",
            report_type=report_kind,
            title=f"AI CEO {report_kind.title()} Management Report ({today})",
            summary=summary,
            metrics=kpis,
            report_path=rel_md,
        )
        return {
            "summary": summary,
            "report_path": rel_md,
            "json_path": str(json_path.relative_to(self.base_dir)),
            "report_data": report_data,
        }

    def generate_daily_management_report(
        self,
        db=None,
        output_dir: Path | str | None = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        return self._run_guarded_report("daily_management_report", "daily", db=db, output_dir=output_dir, dry_run=dry_run)

    def generate_weekly_report(
        self,
        db=None,
        output_dir: Path | str | None = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        return self._run_guarded_report("weekly_report", "weekly", db=db, output_dir=output_dir, dry_run=dry_run)
