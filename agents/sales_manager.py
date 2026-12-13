"""Sales Manager Agent: qualifies leads, prepares proposals/quotations, drafts emails with owner approval."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from core.approval import ApprovalGate
from core.base_agent import BaseBusinessAgent
from core.compliance import append_opt_out_footer, validate_outreach_allowed
from core.config_loader import load_services_catalogue


class SalesManagerAgent(BaseBusinessAgent):
    """Manages lead pipeline, proposals, quotations, follow-ups, and approval-gated outreach."""

    agent_name = "sales_manager"

    def __init__(self, db, config=None, base_dir: Path | str | None = None) -> None:
        super().__init__(db=db, config=config, base_dir=base_dir)
        self.approval_gate = ApprovalGate(db)
        services = load_services_catalogue(self.base_dir)
        self.services_by_id = {svc["id"]: svc for svc in services}
        self.company_name = self.config.get("company_name", "Desi AI Software House")
        self.currency = self.config.get("default_currency", "USD")

    def run_qualification(self, min_score: int | None = None, dry_run: bool = False) -> Dict[str, Any]:
        return self.execute_guarded(
            "lead_qualification",
            self._qualify_impl,
            min_score=min_score,
            dry_run=dry_run,
        )

    def run_proposal_preparation(self, limit: int | None = None, dry_run: bool = False) -> Dict[str, Any]:
        return self.execute_guarded(
            "proposal_preparation",
            self._prepare_proposals_impl,
            limit=limit,
            dry_run=dry_run,
        )

    def run_follow_up_scheduling(self, dry_run: bool = False) -> Dict[str, Any]:
        return self.execute_guarded(
            "follow_up_scheduling",
            self._schedule_follow_ups_impl,
            dry_run=dry_run,
        )

    def record_opt_out(self, lead_id: int, reason: str = "Recipient opted out") -> Dict[str, Any]:
        self.db.mark_lead_opted_out(lead_id, reason=reason)
        return {"lead_id": lead_id, "opted_out": True, "reason": reason}

    def dispatch_approved_communication(self, communication_id: int) -> Dict[str, Any]:
        """Enforces owner approval and explicit dispatch permission before marking sent."""
        comm = self.db.get_communication(communication_id)
        if not comm:
            raise ValueError(f"Communication #{communication_id} not found.")
        if comm.get("lead_id"):
            allowed, reason = validate_outreach_allowed(self.db, int(comm["lead_id"]))
            if not allowed:
                raise PermissionError(f"Outreach blocked: {reason}")
        self.approval_gate.assert_dispatch_permitted(comm.get("approval_id"), self.config)
        self.db.mark_communication_sent(communication_id)
        if comm.get("lead_id"):
            self.db.update_lead_stage(int(comm["lead_id"]), "Contacted")
        return {"communication_id": communication_id, "status": "sent"}

    def _qualify_impl(self, min_score: int | None = None, dry_run: bool = False) -> Dict[str, Any]:
        agent_cfg = self.config.get("agents", {}).get(self.agent_name, {})
        threshold = int(min_score if min_score is not None else agent_cfg.get("min_qualification_score", 50))

        candidates = self.db.list_leads(stage="New", limit=500) + self.db.list_leads(stage="Researched", limit=500)
        qualified_ids: List[int] = []
        researched_ids: List[int] = []

        for lead in candidates:
            if lead.get("opted_out"):
                continue
            lead_id = int(lead["id"])
            score = int(lead.get("lead_score", 0))
            if score >= threshold:
                if not dry_run:
                    self.db.update_lead_stage(lead_id, "Qualified")
                qualified_ids.append(lead_id)
            elif lead["stage"] == "New":
                if not dry_run:
                    self.db.update_lead_stage(lead_id, "Researched")
                researched_ids.append(lead_id)

        summary = (
            f"Evaluated {len(candidates)} leads (threshold {threshold}): "
            f"{len(qualified_ids)} qualified, {len(researched_ids)} marked Researched."
        )
        if dry_run:
            return {
                "summary": f"[Dry-Run Read-Only] {summary}",
                "items_processed": 0,
                "would_qualify": qualified_ids,
                "would_research": researched_ids,
                "dry_run": True,
                "read_only": True,
            }
        self.db.save_department_report(
            department=self.agent_name,
            report_type="daily",
            title="Sales Qualification Report",
            summary=summary,
            metrics={
                "evaluated": len(candidates),
                "qualified": len(qualified_ids),
                "researched": len(researched_ids),
                "min_score": threshold,
            },
        )
        return {
            "summary": summary,
            "items_processed": len(candidates),
            "qualified_ids": qualified_ids,
            "researched_ids": researched_ids,
        }

    def _select_services_for_lead(self, lead: Dict[str, Any]) -> List[Dict[str, Any]]:
        selected: List[Dict[str, Any]] = []
        for svc_id in lead.get("recommended_services") or []:
            if svc_id in self.services_by_id and svc_id not in {s["id"] for s in selected}:
                selected.append(self.services_by_id[svc_id])
            if len(selected) >= 2:
                break
        if not selected and "website-development" in self.services_by_id:
            selected.append(self.services_by_id["website-development"])
        return selected

    def _prepare_proposals_impl(self, limit: int | None = None, dry_run: bool = False) -> Dict[str, Any]:
        agent_cfg = self.config.get("agents", {}).get(self.agent_name, {})
        max_items = int(limit if limit is not None else agent_cfg.get("max_proposals_per_run", 10))
        validity_days = int(agent_cfg.get("proposal_validity_days", 14))
        qualified_leads = self.db.list_leads(stage="Qualified", limit=max_items)

        if dry_run:
            eligible_ids = [
                int(lead["id"])
                for lead in qualified_leads
                if validate_outreach_allowed(self.db, int(lead["id"]))[0]
            ]
            return {
                "summary": f"[Dry-Run Read-Only] Would prepare {len(eligible_ids)} proposal(s) and quotation(s).",
                "items_processed": 0,
                "would_prepare_lead_ids": eligible_ids,
                "dry_run": True,
                "read_only": True,
            }

        proposals_dir = self.base_dir / "reports" / "proposals"
        quotations_dir = self.base_dir / "reports" / "quotations"
        proposals_dir.mkdir(parents=True, exist_ok=True)
        quotations_dir.mkdir(parents=True, exist_ok=True)

        prepared: List[Dict[str, Any]] = []
        now = datetime.now(timezone.utc)
        valid_until = (now + timedelta(days=validity_days)).date().isoformat()

        for lead in qualified_leads:
            lead_id = int(lead["id"])
            allowed, _ = validate_outreach_allowed(self.db, lead_id)
            if not allowed:
                continue

            services = self._select_services_for_lead(lead)
            line_items = [
                {
                    "service_id": svc["id"],
                    "service_name": svc["name"],
                    "unit_price": float(svc["base_price_usd"]),
                    "quantity": 1,
                    "estimated_weeks": int(svc["estimated_weeks"]),
                }
                for svc in services
            ]
            subtotal = round(sum(item["unit_price"] for item in line_items), 2)
            total_weeks = max((item["estimated_weeks"] for item in line_items), default=2)

            title = f"Digital Growth & Software Proposal for {lead['business_name']}"
            proposal_file = proposals_dir / f"proposal_lead_{lead_id}.md"
            proposal_md = self._render_proposal_markdown(lead, services, subtotal, total_weeks)
            proposal_file.write_text(proposal_md, encoding="utf-8")

            proposal_id = self.db.create_proposal(
                lead_id=lead_id,
                title=title,
                services=services,
                estimated_cost=subtotal,
                currency=self.currency,
                estimated_weeks=total_weeks,
                summary=f"Recommended {len(services)} service(s) totaling {self.currency} {subtotal:,.2f}.",
                document_path=str(proposal_file.relative_to(self.base_dir)),
                status="prepared",
            )

            quote_number = f"QT-{now.strftime('%Y%m%d')}-{lead_id:04d}-{proposal_id:03d}"
            quote_file = quotations_dir / f"{quote_number}.md"
            quote_md = self._render_quotation_markdown(
                quote_number, lead, line_items, subtotal, valid_until
            )
            quote_file.write_text(quote_md, encoding="utf-8")

            quotation_id = self.db.create_quotation(
                proposal_id=proposal_id,
                lead_id=lead_id,
                quote_number=quote_number,
                subtotal=subtotal,
                discount=0.0,
                tax=0.0,
                total_amount=subtotal,
                currency=self.currency,
                valid_until=valid_until,
                line_items=line_items,
                document_path=str(quote_file.relative_to(self.base_dir)),
                status="prepared",
            )

            self.db.update_lead_stage(lead_id, "Proposal Prepared")

            email_subject = f"Website & Digital Solutions Proposal for {lead['business_name']}"
            email_body = self._draft_outreach_email(lead, services, subtotal, quote_number)
            comm_id = self.db.create_communication(
                lead_id=lead_id,
                client_id=None,
                channel="email",
                recipient=lead.get("public_email"),
                subject=email_subject,
                body=email_body,
                status="awaiting_approval",
            )

            approval_id = self.approval_gate.request_approval(
                requested_by=self.agent_name,
                action_type="external_email",
                entity_type="communication",
                entity_id=comm_id,
                title=f"Approve outreach email & quote {quote_number} for {lead['business_name']}",
                payload={
                    "lead_id": lead_id,
                    "business_name": lead["business_name"],
                    "recipient": lead.get("public_email") or "No public email on file",
                    "proposal_id": proposal_id,
                    "quotation_number": quote_number,
                    "estimated_cost": subtotal,
                    "currency": self.currency,
                    "subject": email_subject,
                },
                compliance_notes=(
                    "Owner approval mandatory before sending. Verify recipient consent and local anti-spam laws."
                ),
            )
            self.db.update_communication_approval(comm_id, approval_id)
            self.db.update_lead_stage(lead_id, "Awaiting Approval")

            prepared.append(
                {
                    "lead_id": lead_id,
                    "proposal_id": proposal_id,
                    "quotation_id": quotation_id,
                    "quotation_number": quote_number,
                    "communication_id": comm_id,
                    "approval_id": approval_id,
                }
            )

        summary = (
            f"Prepared {len(prepared)} proposal(s), quotation(s), and owner-approval email draft(s)."
        )
        self.db.save_department_report(
            department=self.agent_name,
            report_type="daily",
            title="Sales Proposal & Quotation Report",
            summary=summary,
            metrics={"proposals_prepared": len(prepared)},
        )
        return {
            "summary": summary,
            "items_processed": len(prepared),
            "prepared": prepared,
        }

    def _schedule_follow_ups_impl(self, dry_run: bool = False) -> Dict[str, Any]:
        agent_cfg = self.config.get("agents", {}).get(self.agent_name, {})
        delay_days = int(agent_cfg.get("default_follow_up_days", 3))
        due_date = (datetime.now(timezone.utc) + timedelta(days=delay_days)).date().isoformat()

        existing = {int(f["lead_id"]) for f in self.db.list_follow_ups(status="scheduled")}
        eligible = self.db.list_leads(stage="Contacted", limit=100) + self.db.list_leads(
            stage="Interested", limit=100
        )

        if dry_run:
            eligible_ids = [
                int(lead["id"])
                for lead in eligible
                if int(lead["id"]) not in existing and validate_outreach_allowed(self.db, int(lead["id"]))[0]
            ]
            return {
                "summary": f"[Dry-Run Read-Only] Would schedule {len(eligible_ids)} follow-up(s) due {due_date}.",
                "items_processed": 0,
                "would_schedule_lead_ids": eligible_ids,
                "dry_run": True,
                "read_only": True,
            }

        created = 0
        for lead in eligible:
            lead_id = int(lead["id"])
            if lead_id in existing:
                continue
            allowed, _ = validate_outreach_allowed(self.db, lead_id)
            if not allowed:
                continue
            msg = append_opt_out_footer(
                f"Hello {lead['business_name']} team,\n\n"
                f"Following up on our recent proposal from {self.company_name}. "
                "Please let us know if you would like to review scope or pricing options.",
                self.company_name,
            )
            self.db.schedule_follow_up(
                lead_id=lead_id,
                due_date=due_date,
                recommended_channel="email",
                recommended_message=msg,
            )
            created += 1

        return {
            "summary": f"Scheduled {created} follow-up recommendation(s) due {due_date}.",
            "items_processed": created,
            "follow_ups_scheduled": created,
        }

    def _render_proposal_markdown(
        self,
        lead: Dict[str, Any],
        services: List[Dict[str, Any]],
        estimated_cost: float,
        estimated_weeks: int,
    ) -> str:
        lines = [
            f"# Project Proposal: {lead['business_name']}",
            "",
            f"- **Prepared By**: {self.company_name}",
            f"- **Industry**: {lead.get('industry')}",
            f"- **Location**: {lead.get('city') or 'N/A'}, {lead.get('country') or 'N/A'}",
            f"- **Current Website Status**: {lead.get('website_status')}",
            f"- **Estimated Investment**: {self.currency} {estimated_cost:,.2f}",
            f"- **Estimated Timeline**: {estimated_weeks} week(s)",
            "",
            "## Identified Opportunities",
            f"{lead.get('needs_summary') or 'Digital presence and workflow modernization.'}",
            "",
            "## Recommended Services & Deliverables",
        ]
        for svc in services:
            lines.append(f"### {svc['name']} ({self.currency} {svc['base_price_usd']:,.2f})")
            lines.append(svc["description"])
            for item in svc.get("deliverables", []):
                lines.append(f"- {item}")
            lines.append("")
        lines.append("## Next Step")
        lines.append("Owner review and approval required prior to external delivery.")
        return "\n".join(lines) + "\n"

    def _render_quotation_markdown(
        self,
        quote_number: str,
        lead: Dict[str, Any],
        line_items: List[Dict[str, Any]],
        total: float,
        valid_until: str,
    ) -> str:
        lines = [
            f"# Quotation {quote_number}",
            "",
            f"- **Issued By**: {self.company_name}",
            f"- **Client Prospect**: {lead['business_name']}",
            f"- **Valid Until**: {valid_until}",
            f"- **Currency**: {self.currency}",
            "",
            "| Service | Qty | Estimated Weeks | Amount |",
            "|---|---:|---:|---:|",
        ]
        for item in line_items:
            lines.append(
                f"| {item['service_name']} | {item['quantity']} | {item['estimated_weeks']} | "
                f"{self.currency} {item['unit_price']:,.2f} |"
            )
        lines.extend(
            [
                "",
                f"**Estimated Total**: {self.currency} {total:,.2f}",
                "",
                "_Note: Estimates are subject to final scope confirmation and owner approval._",
            ]
        )
        return "\n".join(lines) + "\n"

    def _draft_outreach_email(
        self,
        lead: Dict[str, Any],
        services: List[Dict[str, Any]],
        estimated_cost: float,
        quote_number: str,
    ) -> str:
        service_names = ", ".join(svc["name"] for svc in services)
        location = ", ".join(p for p in [lead.get("city"), lead.get("country")] if p) or "your area"
        raw = (
            f"Hello {lead['business_name']} Team,\n\n"
            f"I am reaching out from {self.company_name}. While reviewing public business listings in "
            f"{location}, we noticed an opportunity to strengthen your online presence.\n\n"
            f"We prepared an initial scope ({quote_number}) covering {service_names}, with an estimated "
            f"starting investment of {self.currency} {estimated_cost:,.2f}.\n\n"
            "If this is relevant for your business, reply to this message and we will be glad to share "
            "the full proposal and discuss your goals."
        )
        return append_opt_out_footer(raw, self.company_name)
