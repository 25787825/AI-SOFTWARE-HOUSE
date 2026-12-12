"""Human-in-the-loop approval gates for external and high-risk actions."""

from __future__ import annotations

from typing import Any, Dict, List


class ApprovalRequiredError(PermissionError):
    """Raised when an external, financial, or deployment action lacks approval."""


class ApprovalGate:
    """Manages approval requests in the central approval_queue table."""

    def __init__(self, db) -> None:
        self.db = db

    def request_approval(
        self,
        requested_by: str,
        action_type: str,
        entity_type: str,
        entity_id: int | None,
        title: str,
        payload: Dict[str, Any] | None = None,
        compliance_notes: str = "",
    ) -> int:
        return self.db.create_approval_request(
            requested_by=requested_by,
            action_type=action_type,
            entity_type=entity_type,
            entity_id=entity_id,
            title=title,
            payload=payload or {},
            compliance_notes=compliance_notes,
        )

    def approve(self, approval_id: int, reviewed_by: str = "Owner", notes: str = "") -> Dict[str, Any]:
        return self.db.decide_approval(
            approval_id=approval_id,
            status="approved",
            reviewed_by=reviewed_by,
            notes=notes,
        )

    def reject(self, approval_id: int, reviewed_by: str = "Owner", notes: str = "") -> Dict[str, Any]:
        return self.db.decide_approval(
            approval_id=approval_id,
            status="rejected",
            reviewed_by=reviewed_by,
            notes=notes,
        )

    def is_approved(self, approval_id: int) -> bool:
        record = self.db.get_approval(approval_id)
        return bool(record and record.get("status") == "approved")

    def list_pending(self) -> List[Dict[str, Any]]:
        return self.db.list_approvals(status="pending")

    def assert_dispatch_permitted(
        self,
        approval_id: int | None,
        config: Dict[str, Any] | None = None,
    ) -> None:
        """Block external sending unless both owner approval and dispatch flag are True."""
        if approval_id is None:
            raise ApprovalRequiredError("Action has no approval_queue record.")
        record = self.db.get_approval(approval_id)
        if not record:
            raise ApprovalRequiredError(f"Approval record #{approval_id} not found.")
        if record.get("status") != "approved":
            raise ApprovalRequiredError(
                f"Approval #{approval_id} is '{record.get('status')}'; owner approval is required."
            )
        if config is not None and not bool(config.get("allow_external_dispatch", False)):
            raise ApprovalRequiredError(
                "External dispatch is disabled (ALLOW_EXTERNAL_DISPATCH=false)."
            )
