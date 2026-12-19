"""Facebook Page marketing planner with publishing disabled by design.

This module deliberately has no Facebook SDK, HTTP client, token loader, or network
calls. It can validate content and produce a local dry-run plan only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class FacebookPublishBlocked(PermissionError):
    """Raised whenever code attempts to publish to Facebook from this module."""


@dataclass(frozen=True)
class FacebookConnectConfig:
    """Safe configuration: no credential fields are accepted or stored."""

    dry_run: bool = True
    publishing_enabled: bool = False
    require_owner_approval: bool = True
    require_page_admin_confirmation: bool = True

    def __post_init__(self) -> None:
        if not self.dry_run or self.publishing_enabled:
            raise ValueError(
                "Facebook Connect is locked to dry-run mode; live publishing cannot be enabled."
            )
        if not self.require_owner_approval or not self.require_page_admin_confirmation:
            raise ValueError("Owner approval and Page admin confirmation must remain required.")


class FacebookConnectAgent:
    """Create and validate Facebook Page post drafts without external side effects."""

    def __init__(self, config: FacebookConnectConfig | None = None) -> None:
        self.config = config or FacebookConnectConfig()

    @staticmethod
    def validate_post(text: str) -> tuple[bool, str]:
        if not isinstance(text, str) or not text.strip():
            return False, "Post text is required."
        if len(text) > 63_206:
            return False, "Post text exceeds the supported Facebook post length."
        return True, "Post draft is valid."

    def create_draft(self, text: str, *, campaign: str = "") -> dict[str, Any]:
        valid, message = self.validate_post(text)
        if not valid:
            raise ValueError(message)
        return {
            "platform": "facebook_page",
            "campaign": campaign.strip(),
            "message": text.strip(),
            "status": "draft",
            "dry_run": True,
            "published": False,
            "requires_owner_approval": True,
            "requires_page_admin_confirmation": True,
            "external_request_made": False,
        }

    def run(self, posts: list[dict[str, str]]) -> dict[str, Any]:
        drafts = [
            self.create_draft(item.get("message", ""), campaign=item.get("campaign", ""))
            for item in posts
        ]
        return {
            "agent": "facebook_connect",
            "mode": "DRY_RUN",
            "draft_count": len(drafts),
            "published_count": 0,
            "external_requests": 0,
            "drafts": drafts,
        }

    def publish(self, *_: Any, **__: Any) -> None:
        """Fail closed. A future live integration requires a separately reviewed change."""
        raise FacebookPublishBlocked(
            "Live Facebook publishing is disabled. This agent only creates local drafts."
        )
