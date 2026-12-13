"""Marketing Manager Agent: promotes services, drafts posts/posters/calendars, SEO, and honest analytics."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any, Dict, List

from core.approval import ApprovalGate
from core.base_agent import BaseBusinessAgent
from core.config_loader import load_services_catalogue


class MarketingManagerAgent(BaseBusinessAgent):
    """Creates approval-gated marketing campaigns, promotional posters, calendars, SEO plans, and copy."""

    agent_name = "marketing_manager"

    def __init__(self, db, config=None, base_dir: Path | str | None = None) -> None:
        super().__init__(db=db, config=config, base_dir=base_dir)
        self.approval_gate = ApprovalGate(db)
        self.services = load_services_catalogue(self.base_dir)
        self.company_name = self.config.get("company_name", "Desi AI Software House")

    def run_marketing_cycle(self, dry_run: bool = False) -> Dict[str, Any]:
        return self.execute_guarded("marketing_content", self._run_cycle_impl, dry_run=dry_run)

    def publish_approved_post(self, campaign_id: int) -> Dict[str, Any]:
        """Social media publishing is intentionally disabled until owner enables it."""
        if not bool(self.config.get("allow_external_dispatch", False)):
            raise PermissionError(
                "Social media publishing is disabled (ALLOW_EXTERNAL_DISPATCH=false)."
            )
        raise PermissionError(
            "Social media publishing integration is disabled by policy in Phase 3."
        )

    def _run_cycle_impl(self, dry_run: bool = False) -> Dict[str, Any]:
        agent_cfg = self.config.get("agents", {}).get(self.agent_name, {})
        posts_limit = int(agent_cfg.get("posts_per_run", 4))
        posters_limit = int(agent_cfg.get("posters_per_run", 2))
        calendar_days = int(agent_cfg.get("calendar_days", 14))
        channels = list(agent_cfg.get("channels", ["LinkedIn", "Facebook", "Instagram", "X"]))

        if dry_run:
            perf = self.analyze_performance()
            return {
                "summary": (
                    f"[Dry-Run Read-Only] Would prepare {posts_limit} social post drafts, "
                    f"{posters_limit} poster assets, and {calendar_days}-day calendar. "
                    "Social publishing remains disabled."
                ),
                "items_processed": 0,
                "planned_posts": min(posts_limit, len(self.services)),
                "planned_posters": min(posters_limit, len(self.services)),
                "channels": channels,
                "social_publishing_enabled": False,
                "performance": perf,
                "dry_run": True,
                "read_only": True,
            }

        posts = self.generate_social_posts(limit=posts_limit, channels=channels)
        posters = self.generate_poster_assets(limit=posters_limit)
        calendar = self.generate_marketing_calendar(days=calendar_days, channels=channels)
        seo = self.generate_seo_and_keywords()
        web_copy = self.generate_website_content(service_index=0)
        perf = self.analyze_performance()

        total_items = len(posts) + len(posters) + 3
        summary = (
            f"Prepared {len(posts)} social post drafts (queued for approval), {len(posters)} SVG poster assets, "
            f"{calendar_days}-day calendar, SEO keyword pack, and service landing copy."
        )
        self.db.save_department_report(
            department=self.agent_name,
            report_type="daily",
            title="Marketing Content & SEO Report",
            summary=summary,
            metrics={
                "social_posts_drafted": len(posts),
                "posters_generated": len(posters),
                "calendar_path": calendar["path"],
                "seo_path": seo["path"],
                "website_copy_path": web_copy["path"],
                "performance": perf,
            },
            report_path=calendar["path"],
        )
        return {
            "summary": summary,
            "items_processed": total_items,
            "posts": posts,
            "posters": posters,
            "calendar": calendar,
            "seo": seo,
            "website_content": web_copy,
            "performance": perf,
        }

    def generate_social_posts(self, limit: int = 4, channels: List[str] | None = None) -> List[Dict[str, Any]]:
        channels = channels or ["LinkedIn", "Facebook", "Instagram", "X"]
        day_offset = datetime.now(timezone.utc).timetuple().tm_yday
        created: List[Dict[str, Any]] = []
        if not self.services:
            return created

        for idx in range(min(limit, len(self.services))):
            svc = self.services[(day_offset + idx) % len(self.services)]
            channel = channels[idx % len(channels)]
            post_text = (
                f"Upgrade your business with {svc['name']} by {self.company_name}.\n\n"
                f"{svc['description']}\n"
                f"Key deliverables: {', '.join(svc['deliverables'][:3])}.\n"
                f"Starting around USD {svc['base_price_usd']:,.0f}. Reach out for a tailored proposal!\n"
                f"#AISoftwareHouse #{svc['id'].replace('-', '')} #WebDevelopment #BusinessGrowth"
            )
            scheduled_date = (datetime.now(timezone.utc) + timedelta(days=idx + 1)).date().isoformat()
            camp_id = self.db.create_marketing_campaign(
                campaign_name=f"{svc['name']} - {channel} Promo",
                campaign_type="social_post",
                channel=channel,
                service_id=svc["id"],
                target_industry=",".join(svc.get("target_industries", [])[:3]),
                content=post_text,
                scheduled_date=scheduled_date,
                status="awaiting_approval",
            )
            approval_id = self.approval_gate.request_approval(
                requested_by=self.agent_name,
                action_type="marketing_publish",
                entity_type="marketing_campaign",
                entity_id=camp_id,
                title=f"Approve {channel} post for {svc['name']}",
                payload={"campaign_id": camp_id, "channel": channel, "service": svc["name"]},
                compliance_notes="Owner approval required before publishing externally.",
            )
            self.db.update_marketing_approval(camp_id, approval_id)
            created.append({"campaign_id": camp_id, "approval_id": approval_id, "channel": channel, "service": svc["name"]})
        return created

    def generate_poster_assets(self, limit: int = 2) -> List[Dict[str, Any]]:
        posters_dir = self.base_dir / "reports" / "marketing" / "posters"
        posters_dir.mkdir(parents=True, exist_ok=True)
        day_offset = datetime.now(timezone.utc).timetuple().tm_yday
        generated: List[Dict[str, Any]] = []
        if not self.services:
            return generated

        for idx in range(min(limit, len(self.services))):
            svc = self.services[(day_offset + idx) % len(self.services)]
            filename = f"poster_{svc['id']}.svg"
            filepath = posters_dir / filename
            svg = self._build_svg_poster(svc)
            filepath.write_text(svg, encoding="utf-8")
            rel_path = str(filepath.relative_to(self.base_dir))
            camp_id = self.db.create_marketing_campaign(
                campaign_name=f"Poster - {svc['name']}",
                campaign_type="poster",
                channel="Visual Asset",
                service_id=svc["id"],
                target_industry=",".join(svc.get("target_industries", [])[:3]),
                content=f"Promotional SVG poster generated for {svc['name']}.",
                asset_path=rel_path,
                status="draft",
            )
            generated.append({"campaign_id": camp_id, "service": svc["name"], "path": rel_path})
        return generated

    def _build_svg_poster(self, service: Dict[str, Any]) -> str:
        title = escape(service["name"])
        company = escape(self.company_name)
        desc = escape(service["description"][:110])
        bullets = "".join(
            f'<text x="70" y="{310 + i * 44}" fill="#e2e8f0" font-family="Arial, sans-serif" font-size="22">• {escape(d)}</text>'
            for i, d in enumerate(service.get("deliverables", [])[:4])
        )
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="600" viewBox="0 0 900 600">\n'
            '  <defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0%" stop-color="#0f172a"/><stop offset="100%" stop-color="#1e3a8a"/>'
            "</linearGradient></defs>\n"
            '  <rect width="900" height="600" fill="url(#bg)" rx="24"/>\n'
            f'  <text x="60" y="80" fill="#38bdf8" font-family="Arial, sans-serif" font-size="22" font-weight="bold">{company}</text>\n'
            f'  <text x="60" y="155" fill="#ffffff" font-family="Arial, sans-serif" font-size="42" font-weight="bold">{title}</text>\n'
            f'  <text x="60" y="215" fill="#cbd5e1" font-family="Arial, sans-serif" font-size="20">{desc}</text>\n'
            f"  {bullets}\n"
            '  <rect x="60" y="505" width="380" height="54" rx="12" fill="#0ea5e9"/>\n'
            '  <text x="85" y="540" fill="#0f172a" font-family="Arial, sans-serif" font-size="22" font-weight="bold">'
            f"Starting at USD {service['base_price_usd']:,.0f}</text>\n"
            "</svg>\n"
        )

    def generate_marketing_calendar(self, days: int = 14, channels: List[str] | None = None) -> Dict[str, Any]:
        channels = channels or ["LinkedIn", "Facebook", "Instagram", "X"]
        out_dir = self.base_dir / "reports" / "marketing"
        out_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).date()
        entries = []
        if self.services:
            for offset in range(days):
                svc = self.services[offset % len(self.services)]
                entries.append(
                    {
                        "date": (today + timedelta(days=offset + 1)).isoformat(),
                        "channel": channels[offset % len(channels)],
                        "service": svc["name"],
                        "content_format": "Case Study / Feature Spotlight" if offset % 2 == 0 else "Educational Tip + CTA",
                        "approval_required": True,
                    }
                )
        cal_path = out_dir / f"marketing_calendar_{today.isoformat()}.json"
        cal_path.write_text(json.dumps(entries, indent=2), encoding="utf-8")
        rel_path = str(cal_path.relative_to(self.base_dir))
        self.db.create_marketing_campaign(
            campaign_name=f"{days}-Day Marketing Calendar ({today.isoformat()})",
            campaign_type="calendar",
            channel="Multi-Channel",
            content=f"{len(entries)} planned entries across {', '.join(channels)}.",
            asset_path=rel_path,
            status="draft",
        )
        return {"days": days, "entries": len(entries), "path": rel_path}

    def generate_seo_and_keywords(self) -> Dict[str, Any]:
        out_dir = self.base_dir / "reports" / "marketing"
        out_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).date().isoformat()
        clusters = []
        for svc in self.services:
            base = svc["name"].lower()
            clusters.append(
                {
                    "service_id": svc["id"],
                    "service_name": svc["name"],
                    "seed_keywords": [
                        base,
                        f"{base} company",
                        f"affordable {base}",
                        f"{base} for small business",
                    ],
                    "on_page_checklist": [
                        f"Unique H1 targeting '{svc['name']}'",
                        "Meta description under 155 characters with clear CTA",
                        "JSON-LD Service schema & FAQ schema",
                        "Fast mobile Core Web Vitals & internal links",
                    ],
                    "note": "Strategic keyword clusters; live search volumes require connected SEO tool API.",
                }
            )
        seo_path = out_dir / f"seo_strategy_{today}.json"
        seo_path.write_text(json.dumps(clusters, indent=2), encoding="utf-8")
        rel_path = str(seo_path.relative_to(self.base_dir))
        self.db.create_marketing_campaign(
            campaign_name=f"SEO Strategy & Keyword Research ({today})",
            campaign_type="seo_strategy",
            channel="Organic Search",
            content=f"Generated {len(clusters)} service SEO keyword clusters.",
            asset_path=rel_path,
            status="draft",
        )
        return {"clusters": len(clusters), "path": rel_path}

    def generate_website_content(self, service_index: int = 0) -> Dict[str, Any]:
        out_dir = self.base_dir / "reports" / "marketing"
        out_dir.mkdir(parents=True, exist_ok=True)
        svc = self.services[service_index % len(self.services)]
        md = "\n".join(
            [
                f"# {svc['name']} — {self.company_name}",
                "",
                "## Hero Section",
                f"**Headline**: Reliable {svc['name']} Engineered for Business Growth",
                f"**Subheadline**: {svc['description']}",
                "",
                "## What Is Included",
                *[f"- {d}" for d in svc.get("deliverables", [])],
                "",
                "## Timeline & Starting Estimate",
                f"Typical delivery: **{svc['estimated_weeks']} week(s)** | Starting from **USD {svc['base_price_usd']:,.0f}**.",
                "",
                "## Call To Action",
                "Request a tailored consultation and itemized quotation.",
            ]
        )
        copy_path = out_dir / f"website_copy_{svc['id']}.md"
        copy_path.write_text(md + "\n", encoding="utf-8")
        rel_path = str(copy_path.relative_to(self.base_dir))
        self.db.create_marketing_campaign(
            campaign_name=f"Website Copy - {svc['name']}",
            campaign_type="website_content",
            channel="Website",
            service_id=svc["id"],
            content=md,
            asset_path=rel_path,
            status="draft",
        )
        return {"service": svc["name"], "path": rel_path}

    def analyze_performance(self) -> Dict[str, Any]:
        """Summarize real recorded campaign states only; never invent impressions or clicks."""
        campaigns = self.db.list_marketing_campaigns(limit=500)
        by_status: Dict[str, int] = {}
        published_count = 0
        for camp in campaigns:
            st = camp.get("status", "draft")
            by_status[st] = by_status.get(st, 0) + 1
            if st == "published":
                published_count += 1
        return {
            "total_campaigns": len(campaigns),
            "by_status": by_status,
            "published_campaigns": published_count,
            "analytics_note": (
                "No externally published campaign metrics recorded yet."
                if published_count == 0
                else f"Tracking {published_count} published campaign(s)."
            ),
        }
