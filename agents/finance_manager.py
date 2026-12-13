"""Finance Manager Agent: honest tracking of projects, invoices, verified payments, expenses, and profit."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from core.approval import ApprovalGate
from core.base_agent import BaseBusinessAgent


class FinanceManagerAgent(BaseBusinessAgent):
    """Tracks genuine financial records only; strictly refuses to invent payments or revenue."""

    agent_name = "finance_manager"

    def __init__(self, db, config=None, base_dir: Path | str | None = None) -> None:
        super().__init__(db=db, config=config, base_dir=base_dir)
        self.approval_gate = ApprovalGate(db)
        self.currency = self.config.get("default_currency", "USD")

    def run_financial_review(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        return self.execute_guarded(
            "finance_review",
            self._financial_review_impl,
            start_date=start_date,
            end_date=end_date,
            dry_run=dry_run,
        )

    def record_client_project(
        self,
        client_name: str,
        project_name: str,
        service_type: str,
        budget: float = 0.0,
        website_url: str | None = None,
        is_recurring: bool = False,
        recurring_monthly_fee: float = 0.0,
    ) -> Dict[str, int]:
        client_id = self.db.create_client(client_name=client_name)
        project_id = self.db.create_project(
            client_id=client_id,
            project_name=project_name,
            service_type=service_type,
            budget=budget,
            website_url=website_url,
            is_recurring=is_recurring,
            recurring_monthly_fee=recurring_monthly_fee,
            status="active",
        )
        return {"client_id": client_id, "project_id": project_id}

    def create_invoice(
        self,
        invoice_number: str,
        amount: float,
        client_id: int | None = None,
        project_id: int | None = None,
        quotation_id: int | None = None,
        due_date: str | None = None,
        is_recurring: bool = False,
        require_approval: bool = True,
    ) -> Dict[str, Any]:
        if amount <= 0:
            raise ValueError("Invoice amount must be positive.")
        status = "draft" if require_approval else "issued"
        invoice_id = self.db.create_invoice(
            invoice_number=invoice_number,
            amount=amount,
            currency=self.currency,
            client_id=client_id,
            project_id=project_id,
            quotation_id=quotation_id,
            due_date=due_date,
            status=status,
            is_recurring=is_recurring,
        )
        approval_id = None
        if require_approval:
            approval_id = self.approval_gate.request_approval(
                requested_by=self.agent_name,
                action_type="invoice_issue",
                entity_type="invoice",
                entity_id=invoice_id,
                title=f"Approve invoice {invoice_number} ({self.currency} {amount:,.2f})",
                payload={"invoice_id": invoice_id, "invoice_number": invoice_number, "amount": amount},
                compliance_notes="Owner must verify billing terms before issuing invoice externally.",
            )
        return {"invoice_id": invoice_id, "invoice_number": invoice_number, "approval_id": approval_id, "status": status}

    def record_verified_payment(
        self,
        invoice_id: int,
        amount: float,
        payment_method: str,
        reference_number: str,
        verified_by: str,
        notes: str = "",
    ) -> int:
        """Record a genuine verified payment. Never fabricates transactions."""
        return self.db.record_verified_payment(
            invoice_id=invoice_id,
            amount=amount,
            payment_method=payment_method,
            reference_number=reference_number,
            verified_by=verified_by,
            currency=self.currency,
            notes=notes,
        )

    def record_expense(
        self,
        category: str,
        description: str,
        amount: float,
        vendor: str = "",
        is_recurring: bool = False,
    ) -> int:
        return self.db.record_expense(
            category=category,
            description=description,
            amount=amount,
            currency=self.currency,
            vendor=vendor,
            is_recurring=is_recurring,
        )

    def list_recurring_subscriptions(self) -> List[Dict[str, Any]]:
        return [p for p in self.db.list_projects() if p.get("is_recurring")]

    def calculate_financial_summary(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> Dict[str, Any]:
        metrics = self.db.get_dashboard_metrics(start_date=start_date, end_date=end_date)
        fin = metrics["charts"]["financial_summary"]
        recurring_projects = self.list_recurring_subscriptions()
        recurring_mrr_contracted = round(
            sum(float(p.get("recurring_monthly_fee", 0.0)) for p in recurring_projects), 2
        )
        verified_revenue = float(fin["verified_revenue"])
        return {
            "currency": self.currency,
            "period_start": start_date or "all-time",
            "period_end": end_date or datetime.now(timezone.utc).date().isoformat(),
            "verified_revenue": verified_revenue,
            "outstanding_invoices": float(fin["outstanding_invoices"]),
            "total_expenses": float(fin["expenses"]),
            "estimated_profit": float(fin["estimated_profit"]),
            "recurring_subscriptions_count": len(recurring_projects),
            "contracted_recurring_monthly_value": recurring_mrr_contracted,
            "revenue_claim_allowed": verified_revenue > 0.0,
            "honesty_notice": (
                "Verified customer revenue recorded."
                if verified_revenue > 0.0
                else "No verified paying customer transactions recorded yet; revenue is USD 0.00."
            ),
        }

    def _financial_review_impl(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        summary_data = self.calculate_financial_summary(start_date=start_date, end_date=end_date)
        summary_text = (
            f"Verified Revenue: {self.currency} {summary_data['verified_revenue']:,.2f} | "
            f"Outstanding: {self.currency} {summary_data['outstanding_invoices']:,.2f} | "
            f"Expenses: {self.currency} {summary_data['total_expenses']:,.2f} | "
            f"Est. Profit: {self.currency} {summary_data['estimated_profit']:,.2f}"
        )
        if dry_run:
            return {
                "summary": f"[Dry-Run Read-Only] {summary_text}",
                "items_processed": 0,
                "financial_summary": summary_data,
                "dry_run": True,
                "read_only": True,
            }

        out_dir = self.base_dir / "reports" / "finance"
        out_dir.mkdir(parents=True, exist_ok=True)
        month_tag = datetime.now(timezone.utc).strftime("%Y-%m")
        json_path = out_dir / f"financial_report_{month_tag}.json"
        md_path = out_dir / f"financial_report_{month_tag}.md"

        json_path.write_text(json.dumps(summary_data, indent=2), encoding="utf-8")
        md_lines = [
            f"# Monthly Financial Report ({month_tag})",
            "",
            f"- **Verified Revenue**: {self.currency} {summary_data['verified_revenue']:,.2f}",
            f"- **Outstanding Invoices**: {self.currency} {summary_data['outstanding_invoices']:,.2f}",
            f"- **Total Expenses**: {self.currency} {summary_data['total_expenses']:,.2f}",
            f"- **Estimated Profit**: {self.currency} {summary_data['estimated_profit']:,.2f}",
            f"- **Recurring Subscriptions**: {summary_data['recurring_subscriptions_count']}",
            "",
            f"> {summary_data['honesty_notice']}",
        ]
        md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        rel_path = str(md_path.relative_to(self.base_dir))

        summary_text = (
            f"Verified Revenue: {self.currency} {summary_data['verified_revenue']:,.2f} | "
            f"Outstanding: {self.currency} {summary_data['outstanding_invoices']:,.2f} | "
            f"Expenses: {self.currency} {summary_data['total_expenses']:,.2f} | "
            f"Est. Profit: {self.currency} {summary_data['estimated_profit']:,.2f}"
        )
        self.db.save_department_report(
            department=self.agent_name,
            report_type="monthly",
            title=f"Financial Report ({month_tag})",
            summary=summary_text,
            metrics=summary_data,
            report_path=rel_path,
        )
        return {
            "summary": summary_text,
            "items_processed": 1,
            "financial_summary": summary_data,
            "report_path": rel_path,
        }
