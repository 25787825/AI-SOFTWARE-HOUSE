"""Dedicated email provider integration (disabled by default for Phase 3 safety)."""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from typing import Any, Dict

from core.approval import ApprovalGate, ApprovalRequiredError
from core.compliance import validate_outreach_allowed
from core.config_loader import parse_bool_env


class EmailProviderDisabledError(PermissionError):
    """Raised when email dispatch is attempted while the email provider is disabled."""


class EmailProvider:
    """SMTP / API email dispatcher guarded by owner approval and explicit enable flags."""

    def __init__(self, config: Dict[str, Any] | None = None) -> None:
        self.config = config or {}
        email_cfg = self.config.get("email_provider", {})
        self.provider_name = os.environ.get("EMAIL_PROVIDER", email_cfg.get("provider", "smtp")).strip().lower()
        self.from_address = os.environ.get("EMAIL_FROM", email_cfg.get("from_address", "")).strip()

    def is_enabled(self) -> bool:
        """Email sending requires BOTH EMAIL_PROVIDER_ENABLED=true and ALLOW_EXTERNAL_DISPATCH=true."""
        env_enabled = parse_bool_env("EMAIL_PROVIDER_ENABLED")
        cfg_enabled = bool(self.config.get("email_provider", {}).get("enabled", False))
        provider_enabled = env_enabled if env_enabled is not None else cfg_enabled

        env_dispatch = parse_bool_env("ALLOW_EXTERNAL_DISPATCH")
        cfg_dispatch = bool(self.config.get("allow_external_dispatch", False))
        dispatch_allowed = env_dispatch if env_dispatch is not None else cfg_dispatch

        return bool(provider_enabled and dispatch_allowed)

    def send_approved_email(
        self,
        db,
        communication_id: int,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Dispatch an owner-approved communication only when email & dispatch flags are enabled."""
        if dry_run:
            return {
                "communication_id": communication_id,
                "status": "dry_run_blocked",
                "sent": False,
                "reason": "Dry-run mode never dispatches emails.",
            }

        if not self.is_enabled():
            raise EmailProviderDisabledError(
                "Email provider is disabled (EMAIL_PROVIDER_ENABLED=false or ALLOW_EXTERNAL_DISPATCH=false)."
            )

        comm = db.get_communication(communication_id)
        if not comm:
            raise ValueError(f"Communication #{communication_id} not found.")

        if comm.get("lead_id"):
            allowed, reason = validate_outreach_allowed(db, int(comm["lead_id"]))
            if not allowed:
                raise ApprovalRequiredError(f"Outreach blocked: {reason}")

        gate = ApprovalGate(db)
        gate.assert_dispatch_permitted(comm.get("approval_id"), self.config)

        recipient = (comm.get("recipient") or "").strip()
        if not recipient:
            raise ValueError(f"Communication #{communication_id} has no recipient email address.")

        if self.provider_name == "smtp":
            self._send_via_smtp(
                recipient=recipient,
                subject=comm.get("subject") or "Desi AI Software House",
                body=comm.get("body") or "",
            )
        else:
            raise EmailProviderDisabledError(
                f"Unsupported or unconfigured email provider '{self.provider_name}'."
            )

        db.mark_communication_sent(communication_id)
        return {
            "communication_id": communication_id,
            "recipient": recipient,
            "provider": self.provider_name,
            "status": "sent",
            "sent": True,
        }

    def _send_via_smtp(self, recipient: str, subject: str, body: str) -> None:
        host = os.environ.get("SMTP_HOST", "").strip()
        port = int(os.environ.get("SMTP_PORT", "587"))
        user = os.environ.get("SMTP_USER", "").strip()
        password = os.environ.get("SMTP_PASSWORD", "").strip()
        if not host or not self.from_address:
            raise EmailProviderDisabledError("SMTP_HOST and EMAIL_FROM must be configured.")

        msg = EmailMessage()
        msg["From"] = self.from_address
        msg["To"] = recipient
        msg["Subject"] = subject
        msg.set_content(body)

        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls()
            if user and password:
                server.login(user, password)
            server.send_message(msg)
