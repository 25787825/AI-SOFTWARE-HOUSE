"""Business Hunter Agent: discovers global potential business clients from permitted public sources."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse

import requests

from core.base_agent import BaseBusinessAgent
from core.compliance import RobotsChecker
from database.models import TARGET_INDUSTRIES


OVERPASS_URL = "https://overpass-api.de/api/interpreter"
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
META_DESC_RE = re.compile(r'<meta[^>]+name=["\']description["\'][^>]*>', re.IGNORECASE)
META_VIEWPORT_RE = re.compile(r'<meta[^>]+name=["\']viewport["\'][^>]*>', re.IGNORECASE)


class BusinessHunterAgent(BaseBusinessAgent):
    """Discovers public business leads globally, evaluates digital needs, deduplicates, and scores."""

    agent_name = "business_hunter"

    def __init__(self, db, config=None, base_dir: Path | str | None = None) -> None:
        super().__init__(db=db, config=config, base_dir=base_dir)
        compliance = self.config.get("compliance", {})
        self.user_agent = compliance.get("user_agent", "DesiAISoftwareHouseBot/1.0")
        self.request_timeout = int(compliance.get("request_timeout_seconds", 15))
        self.request_delay = float(compliance.get("request_delay_seconds", 1.5))
        self.robots = RobotsChecker(
            user_agent=self.user_agent,
            timeout_seconds=min(8, self.request_timeout),
            respect_robots_txt=bool(compliance.get("respect_robots_txt", True)),
        )

    def run_discovery(
        self,
        max_cities: int | None = None,
        industries: List[str] | None = None,
        dry_run: bool = False,
        inspect_websites: bool | None = None,
    ) -> Dict[str, Any]:
        return self.execute_guarded(
            "lead_discovery",
            self._discover_impl,
            max_cities=max_cities,
            industries=industries,
            dry_run=dry_run,
            inspect_websites=inspect_websites,
        )

    def ingest_public_records(
        self,
        records: List[Dict[str, Any]],
        source: str = "public_directory_import",
        inspect_websites: bool = False,
    ) -> Dict[str, Any]:
        return self.execute_guarded(
            "public_record_ingest",
            self._ingest_records_impl,
            records=records,
            source=source,
            inspect_websites=inspect_websites,
        )

    def _select_locations(self, max_cities: int | None) -> List[Dict[str, str]]:
        agent_cfg = self.config.get("agents", {}).get(self.agent_name, {})
        locations = list(agent_cfg.get("target_locations", []))
        if not locations:
            return []
        count = max_cities if max_cities is not None else int(agent_cfg.get("cities_per_run", 3))
        count = max(0, min(count, len(locations)))
        if count == 0:
            return []
        day_index = datetime.now(timezone.utc).timetuple().tm_yday
        start = (day_index * count) % len(locations)
        return [locations[(start + i) % len(locations)] for i in range(count)]

    def _discover_impl(
        self,
        max_cities: int | None = None,
        industries: List[str] | None = None,
        dry_run: bool = False,
        inspect_websites: bool | None = None,
    ) -> Dict[str, Any]:
        agent_cfg = self.config.get("agents", {}).get(self.agent_name, {})
        target_industries = industries or list(agent_cfg.get("target_industries", list(TARGET_INDUSTRIES.keys())))
        target_industries = [ind for ind in target_industries if ind in TARGET_INDUSTRIES]
        selected_locations = self._select_locations(max_cities)
        should_inspect = (
            inspect_websites
            if inspect_websites is not None
            else bool(agent_cfg.get("inspect_existing_websites", True))
        )

        if dry_run:
            summary = (
                f"Dry-run lead discovery prepared for {len(selected_locations)} locations "
                f"and {len(target_industries)} industries. No external queries sent."
            )
            self.db.save_department_report(
                department=self.agent_name,
                report_type="daily",
                title="Business Hunter Discovery (Dry Run)",
                summary=summary,
                metrics={
                    "dry_run": True,
                    "locations_planned": selected_locations,
                    "industries_planned": target_industries,
                    "new_leads": 0,
                    "duplicates_skipped": 0,
                },
            )
            return {
                "summary": summary,
                "items_processed": 0,
                "new_leads": 0,
                "duplicates_skipped": 0,
                "locations_searched": selected_locations,
                "dry_run": True,
            }

        raw_records: List[Dict[str, Any]] = []
        errors: List[str] = []
        max_per_query = int(agent_cfg.get("max_results_per_city_industry", 10))

        for loc in selected_locations:
            city = loc.get("city", "")
            country = loc.get("country", "")
            for industry in target_industries:
                try:
                    found = self._query_overpass(city, country, industry, limit=max_per_query)
                    raw_records.extend(found)
                except Exception as exc:
                    errors.append(f"{city}/{industry}: {exc}")
                if self.request_delay > 0:
                    time.sleep(min(self.request_delay, 2.0))

        ingest_result = self._ingest_records_impl(
            records=raw_records,
            source="openstreetmap_overpass",
            inspect_websites=should_inspect,
        )
        ingest_result["locations_searched"] = selected_locations
        ingest_result["query_errors"] = errors
        return ingest_result

    def _query_overpass(
        self,
        city: str,
        country: str,
        industry: str,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        spec = TARGET_INDUSTRIES[industry]
        safe_city = city.replace('"', '\\"')
        filter_lines = "\n".join(
            f'  node["{k}"="{v}"](area.searchArea);' for k, v in spec["osm_filters"]
        )
        query = (
            f"[out:json][timeout:25];\n"
            f'area[name="{safe_city}"]->.searchArea;\n'
            f"(\n{filter_lines}\n);\n"
            f"out {int(limit)};"
        )
        resp = requests.get(
            OVERPASS_URL,
            params={"data": query},
            headers={"User-Agent": self.user_agent},
            timeout=self.request_timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        records: List[Dict[str, Any]] = []
        for el in payload.get("elements", []):
            tags = el.get("tags", {})
            name = (tags.get("name") or "").strip()
            if not name:
                continue
            website = (tags.get("website") or tags.get("contact:website") or "").strip() or None
            email = (tags.get("email") or tags.get("contact:email") or "").strip() or None
            phone = (tags.get("phone") or tags.get("contact:phone") or "").strip() or None
            records.append(
                {
                    "business_name": name,
                    "industry": industry,
                    "country": country or tags.get("addr:country"),
                    "city": city or tags.get("addr:city"),
                    "website_url": website,
                    "public_email": email,
                    "phone": phone,
                    "source": "openstreetmap_overpass",
                    "metadata": {
                        "osm_id": el.get("id"),
                        "lat": el.get("lat"),
                        "lon": el.get("lon"),
                    },
                }
            )
        return records

    def inspect_website(self, url: str | None) -> Dict[str, Any]:
        """Inspect a public website while honoring robots.txt to detect outdated/missing SEO signals."""
        if not url:
            return {"status": "none", "issues": ["No website listed"], "needs": ["website-development"]}

        normalized = url if url.startswith(("http://", "https://")) else f"https://{url}"
        parsed = urlparse(normalized)
        issues: List[str] = []
        needs: List[str] = []

        if parsed.scheme != "https":
            issues.append("Not using HTTPS")
            needs.append("website-maintenance")

        if not self.robots.can_fetch(normalized):
            return {
                "status": "robots_restricted",
                "issues": ["Inspection skipped per robots.txt"],
                "needs": ["seo-and-search-engine-optimization"],
            }

        try:
            resp = requests.get(
                normalized,
                headers={"User-Agent": self.user_agent},
                timeout=self.request_timeout,
                allow_redirects=True,
            )
            if resp.status_code >= 400:
                return {
                    "status": "unreachable",
                    "http_status": resp.status_code,
                    "issues": [f"Website returned HTTP {resp.status_code}"],
                    "needs": ["website-development", "website-maintenance"],
                }
            html = resp.text[:50000]
            if not TITLE_RE.search(html):
                issues.append("Missing <title> tag")
                needs.append("seo-and-search-engine-optimization")
            if not META_DESC_RE.search(html):
                issues.append("Missing meta description")
                needs.append("seo-and-search-engine-optimization")
            if not META_VIEWPORT_RE.search(html):
                issues.append("Missing mobile viewport meta tag")
                needs.append("website-development")

            status = "outdated" if len(issues) >= 2 else "modern"
            return {
                "status": status,
                "http_status": resp.status_code,
                "issues": issues,
                "needs": sorted(set(needs)),
            }
        except requests.RequestException:
            return {
                "status": "unreachable",
                "issues": ["Website unreachable or timed out"],
                "needs": ["website-development", "website-maintenance"],
            }

    def score_lead(
        self,
        industry: str,
        website_status: str,
        public_email: str | None,
        phone: str | None,
        needs: List[str],
    ) -> Tuple[int, str]:
        """Compute deterministic opportunity score (0-100) and human-readable needs summary."""
        score = 20
        reasons: List[str] = []

        if website_status == "none":
            score += 35
            reasons.append("No website detected")
        elif website_status in ("outdated", "unreachable"):
            score += 25
            reasons.append(f"Website status: {website_status}")
        elif website_status == "modern":
            score += 10
            reasons.append("Active website; potential SEO/automation upgrade")

        if industry in TARGET_INDUSTRIES:
            score += 15
            reasons.append(f"Target industry: {industry}")

        if public_email:
            score += 15
            reasons.append("Public business email available")
        elif phone:
            score += 8
            reasons.append("Public phone available")

        if len(needs) >= 2:
            score += 15
            reasons.append(f"Multiple service needs ({len(needs)})")
        elif len(needs) == 1:
            score += 8

        return min(100, score), "; ".join(reasons)

    def _ingest_records_impl(
        self,
        records: List[Dict[str, Any]],
        source: str = "public_directory_import",
        inspect_websites: bool = False,
    ) -> Dict[str, Any]:
        new_count = 0
        dup_count = 0
        stored_ids: List[int] = []

        for rec in records:
            name = (rec.get("business_name") or "").strip()
            if not name:
                continue
            industry = rec.get("industry", "small_businesses")
            if industry not in TARGET_INDUSTRIES:
                industry = "small_businesses"

            website_url = (rec.get("website_url") or "").strip() or None
            public_email = (rec.get("public_email") or "").strip() or None
            phone = (rec.get("phone") or "").strip() or None

            if not website_url:
                inspection = {"status": "none", "issues": ["No website listed"], "needs": ["website-development"]}
            elif inspect_websites:
                inspection = self.inspect_website(website_url)
            else:
                inspection = {
                    "status": rec.get("website_status") or "unknown",
                    "issues": [],
                    "needs": ["seo-and-search-engine-optimization", "digital-marketing"],
                }

            industry_services = list(TARGET_INDUSTRIES[industry]["recommended_services"])
            recommended = []
            for svc in industry_services + inspection.get("needs", []):
                if svc not in recommended:
                    recommended.append(svc)

            score, needs_summary = self.score_lead(
                industry=industry,
                website_status=inspection["status"],
                public_email=public_email,
                phone=phone,
                needs=recommended,
            )

            lead_id, is_new = self.db.upsert_lead(
                business_name=name,
                industry=industry,
                country=rec.get("country"),
                city=rec.get("city"),
                website_url=website_url,
                public_email=public_email,
                phone=phone,
                website_status=inspection["status"],
                needs_summary=needs_summary,
                recommended_services=recommended,
                lead_score=score,
                stage="New",
                source=rec.get("source") or source,
                metadata={
                    **(rec.get("metadata") or {}),
                    "website_issues": inspection.get("issues", []),
                },
            )
            stored_ids.append(lead_id)
            if is_new:
                new_count += 1
            else:
                dup_count += 1

        summary = (
            f"Processed {len(records)} public records: {new_count} new leads stored, "
            f"{dup_count} duplicates deduplicated."
        )
        self.db.save_department_report(
            department=self.agent_name,
            report_type="daily",
            title="Business Hunter Lead Discovery Report",
            summary=summary,
            metrics={
                "records_evaluated": len(records),
                "new_leads": new_count,
                "duplicates_skipped": dup_count,
            },
        )
        return {
            "summary": summary,
            "items_processed": len(records),
            "new_leads": new_count,
            "duplicates_skipped": dup_count,
            "lead_ids": stored_ids,
        }
