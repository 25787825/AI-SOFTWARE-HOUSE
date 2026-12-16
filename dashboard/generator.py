"""Dashboard data builder, snapshot writer, and CSV/JSON report exporter."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from core.config_loader import REPO_ROOT, load_services_catalogue, load_websites_config
from core.controls import is_agent_enabled, is_emergency_stop_active
from hybrid_storage.database import HybridStorageDatabase


def build_storage_dashboard_section(
    storage_db: HybridStorageDatabase | None = None,
    base_dir: Path | str | None = None,
    site_slug: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> Dict[str, Any]:
    """Build the 10-metric hybrid storage & Windows sync monitoring section."""
    root = Path(base_dir) if base_dir else REPO_ROOT
    if storage_db is not None:
        return storage_db.get_storage_dashboard_metrics(
            site_slug=site_slug,
            start_date=start_date,
            end_date=end_date,
        )

    candidate_db = root / "data" / "hybrid_storage.db"
    if candidate_db.is_file():
        temp_db = HybridStorageDatabase(db_path=candidate_db, database_url="")
        try:
            status = temp_db.get_connection_status()
            if status.get("all_tables_present"):
                return temp_db.get_storage_dashboard_metrics(
                    site_slug=site_slug,
                    start_date=start_date,
                    end_date=end_date,
                )
        finally:
            temp_db.close()

    websites = load_websites_config(root).get("websites", [])
    return {
        "filters": {
            "site_slug": site_slug,
            "start_date": start_date,
            "end_date": end_date,
        },
        "kpis": {
            "total_consumers": 0,
            "total_uploaded_photos": 0,
            "local_storage_bytes": 0,
            "cloud_storage_bytes": 0,
            "pending_sync_jobs": 0,
            "synced_photos": 0,
            "failed_uploads": 0,
            "last_successful_sync": None,
            "windows_agent_status": "offline",
            "backup_status": "not_run",
        },
        "agent_heartbeat": None,
        "latest_backup": None,
        "latest_verified_recovery": None,
        "sites": [
            {"id": w.get("id"), "slug": w.get("id"), "name": w.get("id"), "domain": w.get("url"), "site_type": w.get("type"), "status": "active"}
            for w in websites
        ],
        "recent_sync_jobs": [],
        "recent_media": [],
        "recent_backups": [],
    }


def build_dashboard_payload(
    db,
    config: Dict[str, Any],
    base_dir: Path | str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    industry: str | None = None,
    stage: str | None = None,
    storage_db: HybridStorageDatabase | None = None,
    site_slug: str | None = None,
) -> Dict[str, Any]:
    """Assemble all 12 KPIs, chart datasets, filtered tables, storage metrics, and honest system status."""
    root = Path(base_dir) if base_dir else REPO_ROOT
    metrics = db.get_dashboard_metrics(
        start_date=start_date,
        end_date=end_date,
        industry=industry,
        stage=stage,
    )
    kpis = metrics["kpis"]
    stopped, stop_reason = is_emergency_stop_active(config, root)
    agents_enabled = {
        agent_name: is_agent_enabled(agent_name, config)
        for agent_name in config.get("agents", {}).keys()
    }
    db_status = db.get_connection_status()
    services = load_services_catalogue(root)

    leads = db.list_leads(
        stage=stage,
        industry=industry,
        start_date=start_date,
        end_date=end_date,
        limit=200,
    )
    approvals = db.list_approvals(limit=100)
    projects = db.list_projects()
    invoices = db.list_invoices()
    reports = db.list_department_reports(limit=30)

    verified_rev = float(kpis["monthly_revenue"])
    revenue_disclaimer = (
        f"Verified paying customer revenue: {config.get('default_currency', 'USD')} {verified_rev:,.2f}."
        if verified_rev > 0
        else "No verified paying customer transactions exist yet (Revenue: USD 0.00)."
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "company_name": config.get("company_name", "Desi AI Software House"),
        "currency": config.get("default_currency", "USD"),
        "filters": {
            "start_date": start_date,
            "end_date": end_date,
            "industry": industry,
            "stage": stage,
        },
        "system_status": {
            "emergency_stop": stopped,
            "emergency_stop_reason": stop_reason,
            "allow_external_dispatch": bool(config.get("allow_external_dispatch", False)),
            "agents_enabled": agents_enabled,
            "database": db_status,
            "revenue_disclaimer": revenue_disclaimer,
        },
        "kpis": kpis,
        "charts": metrics["charts"],
        "storage_monitoring": build_storage_dashboard_section(
            storage_db=storage_db,
            base_dir=root,
            site_slug=site_slug,
            start_date=start_date,
            end_date=end_date,
        ),
        "tables": {
            "leads": leads,
            "approvals": approvals,
            "projects": projects,
            "invoices": invoices,
            "department_reports": reports,
            "services": services,
        },
    }


def write_dashboard_snapshot(
    db,
    config: Dict[str, Any],
    base_dir: Path | str | None = None,
    output_path: Path | str | None = None,
) -> Path:
    root = Path(base_dir) if base_dir else REPO_ROOT
    target = Path(output_path) if output_path else (root / "dashboard" / "data" / "dashboard_data.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_dashboard_payload(db, config, base_dir=root)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return target


def export_report_csv(
    db,
    report_type: str = "leads",
    start_date: str | None = None,
    end_date: str | None = None,
    industry: str | None = None,
    stage: str | None = None,
) -> str:
    """Export business tables or KPIs as UTF-8 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)

    if report_type == "leads":
        rows = db.list_leads(
            stage=stage, industry=industry, start_date=start_date, end_date=end_date, limit=1000
        )
        writer.writerow(
            [
                "id",
                "business_name",
                "industry",
                "city",
                "country",
                "website_url",
                "public_email",
                "phone",
                "website_status",
                "lead_score",
                "stage",
                "opted_out",
                "created_at",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.get("id"),
                    r.get("business_name"),
                    r.get("industry"),
                    r.get("city"),
                    r.get("country"),
                    r.get("website_url"),
                    r.get("public_email"),
                    r.get("phone"),
                    r.get("website_status"),
                    r.get("lead_score"),
                    r.get("stage"),
                    r.get("opted_out"),
                    r.get("created_at"),
                ]
            )
    elif report_type == "finance":
        metrics = db.get_dashboard_metrics(start_date=start_date, end_date=end_date)["charts"][
            "financial_summary"
        ]
        writer.writerow(["metric", "amount", "currency"])
        for key, val in metrics.items():
            writer.writerow([key, val, "USD"])
    elif report_type == "approvals":
        rows = db.list_approvals(limit=1000)
        writer.writerow(["id", "requested_by", "action_type", "title", "status", "reviewed_by", "created_at"])
        for r in rows:
            writer.writerow(
                [
                    r.get("id"),
                    r.get("requested_by"),
                    r.get("action_type"),
                    r.get("title"),
                    r.get("status"),
                    r.get("reviewed_by"),
                    r.get("created_at"),
                ]
            )
    else:
        metrics = db.get_dashboard_metrics(
            start_date=start_date, end_date=end_date, industry=industry, stage=stage
        )["kpis"]
        writer.writerow(["kpi", "value"])
        for key, val in metrics.items():
            writer.writerow([key, val])

    return buf.getvalue()


def export_report_json(
    db,
    config: Dict[str, Any],
    report_type: str = "executive",
    base_dir: Path | str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    industry: str | None = None,
    stage: str | None = None,
) -> str:
    payload = build_dashboard_payload(
        db,
        config,
        base_dir=base_dir,
        start_date=start_date,
        end_date=end_date,
        industry=industry,
        stage=stage,
    )
    if report_type in ("leads", "approvals", "projects", "invoices"):
        data = {
            "report_type": report_type,
            "generated_at": payload["generated_at"],
            "filters": payload["filters"],
            "items": payload["tables"].get(report_type, []),
        }
        return json.dumps(data, indent=2)
    if report_type == "finance":
        data = {
            "report_type": "finance",
            "generated_at": payload["generated_at"],
            "filters": payload["filters"],
            "financial_summary": payload["charts"]["financial_summary"],
            "revenue_disclaimer": payload["system_status"]["revenue_disclaimer"],
            "invoices": payload["tables"]["invoices"],
        }
        return json.dumps(data, indent=2)
    return json.dumps(payload, indent=2)
