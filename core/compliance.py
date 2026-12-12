"""Compliance helpers: robots.txt verification, consent & opt-out enforcement."""

from __future__ import annotations

from typing import Dict, Tuple
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests


class RobotsChecker:
    """Checks robots.txt before inspecting public business websites."""

    def __init__(
        self,
        user_agent: str = "DesiAISoftwareHouseBot/1.0",
        timeout_seconds: int = 8,
        respect_robots_txt: bool = True,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.respect_robots_txt = respect_robots_txt
        self._cache: Dict[str, RobotFileParser | None] = {}

    def can_fetch(self, url: str) -> bool:
        if not self.respect_robots_txt:
            return True
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._cache:
            robots_url = f"{origin}/robots.txt"
            parser = RobotFileParser()
            parser.set_url(robots_url)
            try:
                resp = requests.get(
                    robots_url,
                    headers={"User-Agent": self.user_agent},
                    timeout=self.timeout_seconds,
                )
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                    self._cache[origin] = parser
                elif resp.status_code in (401, 403):
                    # Restricted robots.txt -> disallow conservatively
                    self._cache[origin] = None
                else:
                    # No robots.txt (e.g. 404) -> allowed per RFC 9309
                    parser.parse([])
                    self._cache[origin] = parser
            except requests.RequestException:
                # If robots.txt cannot be reached safely, fail closed for scraping
                self._cache[origin] = None

        cached = self._cache[origin]
        if cached is None:
            return False
        return cached.can_fetch(self.user_agent, url)


def validate_outreach_allowed(db, lead_id: int) -> Tuple[bool, str]:
    """Ensure a lead has not opted out and has no denied consent status."""
    lead = db.get_lead(lead_id)
    if not lead:
        return False, f"Lead {lead_id} does not exist"
    if lead.get("opted_out"):
        return False, f"Lead {lead_id} has opted out of outreach"
    if lead.get("stage") == "Lost":
        return False, f"Lead {lead_id} is marked Lost"

    contacts = db.get_contacts_for_lead(lead_id)
    for contact in contacts:
        if contact.get("consent_status") == "opted_out":
            return False, f"Contact for lead {lead_id} has opted_out consent status"
    return True, "Eligible for owner-approved outreach"


def append_opt_out_footer(body: str, company_name: str = "Desi AI Software House") -> str:
    """Append transparent sender identity and opt-out instructions to email drafts."""
    footer = (
        "\n\n---\n"
        f"Sent by {company_name} (draft awaiting owner approval).\n"
        "If you prefer not to receive future messages from us, simply reply with "
        "'OPT OUT' or 'UNSUBSCRIBE' and we will immediately remove your record."
    )
    if "OPT OUT" in body or "UNSUBSCRIBE" in body:
        return body
    return body.rstrip() + footer
