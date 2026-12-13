"""Central Business Database Layer supporting SQLite (local/CI) and PostgreSQL."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from database.models import LEAD_STAGES


SCHEMA_DIR = Path(__file__).resolve().parent


def _normalize_row(row: Any) -> Dict[str, Any]:
    """Convert SQLite Row or PostgreSQL dict row to plain JSON-friendly dict."""
    if row is None:
        return {}
    out: Dict[str, Any] = {}
    for k, v in dict(row).items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = float(v)
        else:
            out[k] = v
    return out


def _decode_json_value(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw) if raw else default
        except json.JSONDecodeError:
            return default
    return default


def _translate_qmarks_to_percent_s(sql: str) -> str:
    """Replace ? parameter placeholders with %s outside single-quoted SQL literals."""
    out: List[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_single = not in_single
            out.append(ch)
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PgCursorAdapter:
    """Adapts a PostgreSQL cursor to match sqlite3.Cursor patterns used in BusinessDatabase."""

    def __init__(self, cursor: Any, lastrowid: Optional[int] = None) -> None:
        self._cursor = cursor
        self.lastrowid = lastrowid or 0

    def fetchone(self) -> Optional[Dict[str, Any]]:
        row = self._cursor.fetchone()
        return _normalize_row(row) if row is not None else None

    def fetchall(self) -> List[Dict[str, Any]]:
        rows = self._cursor.fetchall()
        return [_normalize_row(r) for r in rows]


class _PgConnectionAdapter:
    """Adapts psycopg2/psycopg connections to support sqlite3-style execute() & lastrowid."""

    def __init__(self, conn: Any, driver_name: str) -> None:
        self._conn = conn
        self._driver_name = driver_name

    def _new_cursor(self) -> Any:
        if self._driver_name == "psycopg2":
            import psycopg2.extras  # type: ignore

            return self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        return self._conn.cursor()

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> _PgCursorAdapter:
        pg_sql = _translate_qmarks_to_percent_s(sql).strip()
        is_insert = pg_sql.upper().startswith("INSERT INTO ")
        needs_returning = is_insert and "RETURNING " not in pg_sql.upper()
        if needs_returning:
            pg_sql = pg_sql.rstrip(";") + " RETURNING id"

        cur = self._new_cursor()
        cur.execute(pg_sql, params)
        lastrowid = 0
        if needs_returning:
            inserted = cur.fetchone()
            if inserted is not None:
                row_dict = dict(inserted)
                lastrowid = int(row_dict.get("id") or 0)
        return _PgCursorAdapter(cur, lastrowid=lastrowid)

    def executescript(self, sql_script: str) -> None:
        cur = self._conn.cursor()
        cur.execute(sql_script)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.strip().lower().split())


def make_dedup_key(
    business_name: str,
    city: str | None = None,
    country: str | None = None,
    website_url: str | None = None,
) -> str:
    """Create a deterministic deduplication key for a business lead."""
    raw = "|".join(
        [
            normalize_text(business_name),
            normalize_text(city),
            normalize_text(country),
            normalize_text(website_url),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class BusinessDatabase:
    """Database access layer for all 16 business tables."""

    REQUIRED_TABLES = [
        "companies",
        "leads",
        "contacts",
        "clients",
        "proposals",
        "quotations",
        "projects",
        "communications",
        "follow_ups",
        "marketing_campaigns",
        "invoices",
        "payments",
        "expenses",
        "department_reports",
        "approval_queue",
        "agent_execution_logs",
    ]

    def __init__(
        self,
        db_path: Path | str | None = None,
        database_url: str | None = None,
        strict_postgres: bool = False,
    ) -> None:
        env_url = os.environ.get("DATABASE_URL", "").strip()
        self.database_url = (database_url if database_url is not None else env_url).strip()
        self.db_path = str(db_path or os.environ.get("SQLITE_DB_PATH") or "data/business.db")
        self.strict_postgres = strict_postgres

        self.live_postgres_connected = False
        self.postgres_status_detail = "DATABASE_URL not configured; using local SQLite store."
        self.backend = "sqlite"
        self._pg_driver: Any = None
        self._pg_driver_name: str = ""

        if self.database_url.startswith(("postgres://", "postgresql://")):
            self._probe_postgres()

        if self.backend == "sqlite" and self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._memory_conn: Optional[sqlite3.Connection] = None

    def _probe_postgres(self) -> None:
        driver = None
        driver_name = ""
        for mod_name in ("psycopg2", "psycopg"):
            try:
                driver = __import__(mod_name)
                driver_name = mod_name
                break
            except ImportError:
                continue

        if driver is None:
            self.postgres_status_detail = (
                "DATABASE_URL is set for PostgreSQL, but psycopg2/psycopg driver is not installed. "
                "Schema is prepared in database/schema_postgres.sql; falling back to SQLite."
            )
            if self.strict_postgres:
                raise RuntimeError(self.postgres_status_detail)
            return

        try:
            conn = driver.connect(self.database_url, connect_timeout=5)
            conn.close()
            self._pg_driver = driver
            self._pg_driver_name = driver_name
            self.live_postgres_connected = True
            self.backend = "postgresql"
            self.postgres_status_detail = f"Connected to live PostgreSQL database via {driver_name}."
        except Exception as exc:
            self.postgres_status_detail = (
                f"PostgreSQL connection unavailable ({exc}). "
                "PostgreSQL schema is ready in database/schema_postgres.sql; falling back to SQLite."
            )
            if self.strict_postgres:
                raise RuntimeError(self.postgres_status_detail) from exc

    @contextmanager
    def _connect(self) -> Iterable[Any]:
        if self.backend == "postgresql" and self._pg_driver is not None:
            if self._pg_driver_name == "psycopg":
                from psycopg.rows import dict_row  # type: ignore

                raw_conn = self._pg_driver.connect(self.database_url, row_factory=dict_row)
            else:
                raw_conn = self._pg_driver.connect(self.database_url)
            adapter = _PgConnectionAdapter(raw_conn, self._pg_driver_name)
            try:
                yield adapter
                adapter.commit()
            except Exception:
                adapter.rollback()
                raise
            finally:
                adapter.close()
            return

        if self.db_path == ":memory:":
            if self._memory_conn is None:
                self._memory_conn = sqlite3.connect(":memory:")
                self._memory_conn.row_factory = sqlite3.Row
                self._memory_conn.execute("PRAGMA foreign_keys = ON;")
            yield self._memory_conn
            self._memory_conn.commit()
            return

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def close(self) -> None:
        if self._memory_conn is not None:
            self._memory_conn.close()
            self._memory_conn = None

    def initialize_schema(self) -> None:
        if self.backend == "postgresql":
            pg_schema = (SCHEMA_DIR / "schema_postgres.sql").read_text(encoding="utf-8")
            with self._connect() as conn:
                conn.executescript(pg_schema)
            return
        sqlite_schema = (SCHEMA_DIR / "schema_sqlite.sql").read_text(encoding="utf-8")
        with self._connect() as conn:
            conn.executescript(sqlite_schema)

    def get_table_names(self) -> List[str]:
        with self._connect() as conn:
            if self.backend == "postgresql":
                rows = conn.execute(
                    "SELECT table_name AS name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                    "ORDER BY table_name"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
        return [row["name"] for row in rows]

    def get_connection_status(self) -> Dict[str, Any]:
        tables = self.get_table_names()
        return {
            "backend": self.backend,
            "live_postgres_connected": self.live_postgres_connected,
            "postgres_schema_ready": (SCHEMA_DIR / "schema_postgres.sql").is_file(),
            "sqlite_path": self.db_path,
            "tables_initialized": len(tables),
            "required_tables_count": len(self.REQUIRED_TABLES),
            "all_tables_present": all(t in tables for t in self.REQUIRED_TABLES),
            "status_message": self.postgres_status_detail,
        }

    # --- Companies, Leads & Contacts ---

    def upsert_lead(
        self,
        business_name: str,
        industry: str,
        country: str | None = None,
        city: str | None = None,
        website_url: str | None = None,
        public_email: str | None = None,
        phone: str | None = None,
        website_status: str = "none",
        needs_summary: str = "",
        recommended_services: List[str] | None = None,
        lead_score: int = 0,
        stage: str = "New",
        source: str = "public_directory",
        metadata: Dict[str, Any] | None = None,
    ) -> Tuple[int, bool]:
        if stage not in LEAD_STAGES:
            raise ValueError(f"Invalid lead stage '{stage}'. Allowed: {LEAD_STAGES}")

        dedup_key = make_dedup_key(business_name, city, country, website_url)
        now = utc_now_iso()
        rec_services_json = json.dumps(recommended_services or [])
        meta_json = json.dumps(metadata or {})

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, company_id, lead_score, public_email, phone FROM leads WHERE dedup_key = ?",
                (dedup_key,),
            ).fetchone()

            if existing:
                lead_id = int(existing["id"])
                new_score = max(int(existing["lead_score"]), int(lead_score))
                conn.execute(
                    """
                    UPDATE leads
                    SET website_url = COALESCE(?, website_url),
                        public_email = COALESCE(?, public_email),
                        phone = COALESCE(?, phone),
                        website_status = ?,
                        needs_summary = ?,
                        recommended_services = ?,
                        lead_score = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        website_url,
                        public_email or existing["public_email"],
                        phone or existing["phone"],
                        website_status,
                        needs_summary,
                        rec_services_json,
                        new_score,
                        now,
                        lead_id,
                    ),
                )
                return lead_id, False

            cur = conn.execute(
                """
                INSERT INTO companies (
                    name, industry, country, city, website_url, public_email, phone,
                    website_status, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    business_name,
                    industry,
                    country,
                    city,
                    website_url,
                    public_email,
                    phone,
                    website_status,
                    source,
                    now,
                    now,
                ),
            )
            company_id = int(cur.lastrowid)

            cur = conn.execute(
                """
                INSERT INTO leads (
                    dedup_key, company_id, business_name, industry, country, city,
                    website_url, public_email, phone, website_status, needs_summary,
                    recommended_services, lead_score, stage, source, metadata,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dedup_key,
                    company_id,
                    business_name,
                    industry,
                    country,
                    city,
                    website_url,
                    public_email,
                    phone,
                    website_status,
                    needs_summary,
                    rec_services_json,
                    int(lead_score),
                    stage,
                    source,
                    meta_json,
                    now,
                    now,
                ),
            )
            lead_id = int(cur.lastrowid)

            if public_email or phone:
                conn.execute(
                    """
                    INSERT INTO contacts (
                        company_id, lead_id, full_name, role, email, phone,
                        consent_status, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        company_id,
                        lead_id,
                        None,
                        "Public Business Contact",
                        public_email,
                        phone,
                        "unknown",
                        source,
                        now,
                    ),
                )

            return lead_id, True

    def get_lead(self, lead_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return self._decode_lead(row) if row else None

    def list_leads(
        self,
        stage: str | None = None,
        industry: str | None = None,
        min_score: int | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        clauses = ["1=1"]
        params: List[Any] = []
        if stage:
            clauses.append("stage = ?")
            params.append(stage)
        if industry:
            clauses.append("industry = ?")
            params.append(industry)
        if min_score is not None:
            clauses.append("lead_score >= ?")
            params.append(int(min_score))
        if start_date:
            clauses.append("substr(created_at, 1, 10) >= ?")
            params.append(start_date[:10])
        if end_date:
            clauses.append("substr(created_at, 1, 10) <= ?")
            params.append(end_date[:10])
        params.append(int(limit))
        sql = (
            f"SELECT * FROM leads WHERE {' AND '.join(clauses)} "
            "ORDER BY lead_score DESC, id DESC LIMIT ?"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._decode_lead(r) for r in rows]

    def update_lead_stage(self, lead_id: int, new_stage: str) -> None:
        if new_stage not in LEAD_STAGES:
            raise ValueError(f"Invalid lead stage '{new_stage}'. Allowed: {LEAD_STAGES}")
        with self._connect() as conn:
            conn.execute(
                "UPDATE leads SET stage = ?, updated_at = ? WHERE id = ?",
                (new_stage, utc_now_iso(), lead_id),
            )

    def mark_lead_opted_out(self, lead_id: int, reason: str = "Opt-out requested") -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE leads SET opted_out = TRUE, opt_out_reason = ?, stage = 'Lost', updated_at = ? WHERE id = ?",
                (reason, now, lead_id),
            )
            conn.execute(
                "UPDATE contacts SET consent_status = 'opted_out' WHERE lead_id = ?",
                (lead_id,),
            )
            conn.execute(
                "UPDATE follow_ups SET status = 'cancelled' WHERE lead_id = ? AND status = 'scheduled'",
                (lead_id,),
            )

    def get_contacts_for_lead(self, lead_id: int) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM contacts WHERE lead_id = ?", (lead_id,)).fetchall()
        return [dict(r) for r in rows]

    def _decode_lead(self, row: Any) -> Dict[str, Any]:
        item = _normalize_row(row)
        item["opted_out"] = bool(item.get("opted_out", False))
        item["recommended_services"] = _decode_json_value(item.get("recommended_services"), [])
        item["metadata"] = _decode_json_value(item.get("metadata"), {})
        return item

    # --- Proposals, Quotations, Communications, Follow-ups ---

    def create_proposal(
        self,
        lead_id: int,
        title: str,
        services: List[Dict[str, Any]],
        estimated_cost: float,
        currency: str,
        estimated_weeks: int,
        summary: str,
        document_path: str | None = None,
        status: str = "prepared",
    ) -> int:
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO proposals (
                    lead_id, title, services_json, estimated_cost, currency,
                    estimated_weeks, summary, document_path, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id,
                    title,
                    json.dumps(services),
                    float(estimated_cost),
                    currency,
                    int(estimated_weeks),
                    summary,
                    document_path,
                    status,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def create_quotation(
        self,
        proposal_id: int | None,
        lead_id: int,
        quote_number: str,
        subtotal: float,
        discount: float,
        tax: float,
        total_amount: float,
        currency: str,
        valid_until: str,
        line_items: List[Dict[str, Any]],
        document_path: str | None = None,
        status: str = "prepared",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO quotations (
                    proposal_id, lead_id, quote_number, subtotal, discount, tax,
                    total_amount, currency, valid_until, line_items, document_path, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal_id,
                    lead_id,
                    quote_number,
                    float(subtotal),
                    float(discount),
                    float(tax),
                    float(total_amount),
                    currency,
                    valid_until,
                    json.dumps(line_items),
                    document_path,
                    status,
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def create_communication(
        self,
        lead_id: int | None,
        client_id: int | None,
        channel: str,
        recipient: str | None,
        subject: str,
        body: str,
        status: str = "awaiting_approval",
        approval_id: int | None = None,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO communications (
                    lead_id, client_id, channel, direction, recipient, subject,
                    body, status, approval_id, created_at
                ) VALUES (?, ?, ?, 'outbound', ?, ?, ?, ?, ?, ?)
                """,
                (lead_id, client_id, channel, recipient, subject, body, status, approval_id, utc_now_iso()),
            )
            return int(cur.lastrowid)

    def get_communication(self, comm_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM communications WHERE id = ?", (comm_id,)).fetchone()
        return dict(row) if row else None

    def update_communication_approval(self, comm_id: int, approval_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE communications SET approval_id = ? WHERE id = ?", (approval_id, comm_id))

    def mark_communication_sent(self, comm_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE communications SET status = 'sent', sent_at = ? WHERE id = ?",
                (utc_now_iso(), comm_id),
            )

    def schedule_follow_up(
        self,
        lead_id: int,
        due_date: str,
        recommended_channel: str,
        recommended_message: str,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO follow_ups (lead_id, due_date, recommended_channel, recommended_message, status, created_at)
                VALUES (?, ?, ?, ?, 'scheduled', ?)
                """,
                (lead_id, due_date, recommended_channel, recommended_message, utc_now_iso()),
            )
            return int(cur.lastrowid)

    def list_follow_ups(self, status: str | None = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute("SELECT * FROM follow_ups WHERE status = ? ORDER BY due_date ASC", (status,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM follow_ups ORDER BY due_date ASC").fetchall()
        return [dict(r) for r in rows]

    # --- Marketing Campaigns ---

    def create_marketing_campaign(
        self,
        campaign_name: str,
        campaign_type: str,
        channel: str,
        content: str,
        service_id: str | None = None,
        target_industry: str | None = None,
        asset_path: str | None = None,
        scheduled_date: str | None = None,
        status: str = "awaiting_approval",
        approval_id: int | None = None,
        metrics: Dict[str, Any] | None = None,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO marketing_campaigns (
                    campaign_name, campaign_type, channel, service_id, target_industry,
                    content, asset_path, scheduled_date, status, approval_id, metrics_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    campaign_name,
                    campaign_type,
                    channel,
                    service_id,
                    target_industry,
                    content,
                    asset_path,
                    scheduled_date,
                    status,
                    approval_id,
                    json.dumps(metrics or {}),
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def update_marketing_approval(self, campaign_id: int, approval_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE marketing_campaigns SET approval_id = ? WHERE id = ?", (approval_id, campaign_id))

    def list_marketing_campaigns(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM marketing_campaigns ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Clients, Projects, Invoices, Payments, Expenses ---

    def create_client(
        self,
        client_name: str,
        industry: str | None = None,
        country: str | None = None,
        city: str | None = None,
        primary_email: str | None = None,
        lead_id: int | None = None,
        company_id: int | None = None,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO clients (
                    company_id, lead_id, client_name, industry, country, city, primary_email, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (company_id, lead_id, client_name, industry, country, city, primary_email, utc_now_iso()),
            )
            return int(cur.lastrowid)

    def create_project(
        self,
        project_name: str,
        service_type: str,
        budget: float = 0.0,
        client_id: int | None = None,
        lead_id: int | None = None,
        quotation_id: int | None = None,
        website_url: str | None = None,
        repo: str | None = None,
        status: str = "active",
        recurring_monthly_fee: float = 0.0,
        is_recurring: bool = False,
        start_date: str | None = None,
        target_end_date: str | None = None,
    ) -> int:
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO projects (
                    client_id, lead_id, quotation_id, project_name, service_type,
                    website_url, repo, status, budget, recurring_monthly_fee,
                    is_recurring, start_date, target_end_date, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    client_id,
                    lead_id,
                    quotation_id,
                    project_name,
                    service_type,
                    website_url,
                    repo,
                    status,
                    float(budget),
                    float(recurring_monthly_fee),
                    1 if is_recurring else 0,
                    start_date or now[:10],
                    target_end_date,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def list_projects(self, status: str | None = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute("SELECT * FROM projects WHERE status = ? ORDER BY id DESC", (status,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM projects ORDER BY id DESC").fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["is_recurring"] = bool(d.get("is_recurring", 0))
            items.append(d)
        return items

    def complete_project(self, project_id: int) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET status = 'completed', completed_at = ?, updated_at = ? WHERE id = ?",
                (now[:10], now, project_id),
            )

    def create_invoice(
        self,
        invoice_number: str,
        amount: float,
        currency: str = "USD",
        client_id: int | None = None,
        project_id: int | None = None,
        quotation_id: int | None = None,
        due_date: str | None = None,
        status: str = "issued",
        is_recurring: bool = False,
    ) -> int:
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO invoices (
                    invoice_number, client_id, project_id, quotation_id, amount, paid_amount,
                    currency, due_date, status, is_recurring, issued_at, created_at
                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_number,
                    client_id,
                    project_id,
                    quotation_id,
                    float(amount),
                    currency,
                    due_date,
                    status,
                    1 if is_recurring else 0,
                    now[:10],
                    now,
                ),
            )
            return int(cur.lastrowid)

    def list_invoices(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM invoices ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def record_verified_payment(
        self,
        invoice_id: int,
        amount: float,
        payment_method: str,
        reference_number: str,
        verified_by: str,
        currency: str = "USD",
        paid_at: str | None = None,
        notes: str = "",
    ) -> int:
        if amount <= 0:
            raise ValueError("Payment amount must be greater than zero.")
        if not reference_number.strip() or not verified_by.strip() or not payment_method.strip():
            raise ValueError("Verified payments require payment_method, reference_number, and verified_by.")

        now = utc_now_iso()
        with self._connect() as conn:
            inv = conn.execute("SELECT id, amount, paid_amount FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
            if not inv:
                raise ValueError(f"Invoice {invoice_id} not found.")
            cur = conn.execute(
                """
                INSERT INTO payments (
                    invoice_id, amount, currency, payment_method, reference_number,
                    verified, verified_by, paid_at, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    invoice_id,
                    float(amount),
                    currency,
                    payment_method.strip(),
                    reference_number.strip(),
                    verified_by.strip(),
                    paid_at or now[:10],
                    notes,
                    now,
                ),
            )
            new_paid = float(inv["paid_amount"]) + float(amount)
            new_status = "paid" if new_paid >= float(inv["amount"]) else "partial"
            conn.execute(
                "UPDATE invoices SET paid_amount = ?, status = ? WHERE id = ?",
                (new_paid, new_status, invoice_id),
            )
            return int(cur.lastrowid)

    def record_expense(
        self,
        category: str,
        description: str,
        amount: float,
        currency: str = "USD",
        vendor: str = "",
        incurred_date: str | None = None,
        is_recurring: bool = False,
    ) -> int:
        if amount < 0:
            raise ValueError("Expense amount cannot be negative.")
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO expenses (
                    category, description, amount, currency, vendor, incurred_date, is_recurring, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    category,
                    description,
                    float(amount),
                    currency,
                    vendor,
                    incurred_date or now[:10],
                    1 if is_recurring else 0,
                    now,
                ),
            )
            return int(cur.lastrowid)

    # --- Reports, Approval Queue, Execution Logs ---

    def save_department_report(
        self,
        department: str,
        report_type: str,
        title: str,
        summary: str,
        metrics: Dict[str, Any] | None = None,
        report_path: str | None = None,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO department_reports (
                    department, report_type, title, summary, metrics_json, report_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    department,
                    report_type,
                    title,
                    summary,
                    json.dumps(metrics or {}),
                    report_path,
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def list_department_reports(self, department: str | None = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if department:
                rows = conn.execute(
                    "SELECT * FROM department_reports WHERE department = ? ORDER BY id DESC LIMIT ?",
                    (department, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM department_reports ORDER BY id DESC LIMIT ?", (int(limit),)
                ).fetchall()
        results = []
        for r in rows:
            item = _normalize_row(r)
            item["metrics"] = _decode_json_value(item.get("metrics_json"), {})
            results.append(item)
        return results

    def create_approval_request(
        self,
        requested_by: str,
        action_type: str,
        entity_type: str,
        entity_id: int | None,
        title: str,
        payload: Dict[str, Any],
        compliance_notes: str = "",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO approval_queue (
                    requested_by, action_type, entity_type, entity_id, title,
                    payload_json, compliance_notes, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    requested_by,
                    action_type,
                    entity_type,
                    entity_id,
                    title,
                    json.dumps(payload),
                    compliance_notes,
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def get_approval(self, approval_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM approval_queue WHERE id = ?", (approval_id,)).fetchone()
        if not row:
            return None
        item = _normalize_row(row)
        item["payload"] = _decode_json_value(item.get("payload_json"), {})
        return item

    def list_approvals(self, status: str | None = None, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM approval_queue WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approval_queue ORDER BY id DESC LIMIT ?", (int(limit),)
                ).fetchall()
        items = []
        for r in rows:
            d = _normalize_row(r)
            d["payload"] = _decode_json_value(d.get("payload_json"), {})
            items.append(d)
        return items

    def decide_approval(
        self,
        approval_id: int,
        status: str,
        reviewed_by: str = "Owner",
        notes: str = "",
    ) -> Dict[str, Any]:
        if status not in ("approved", "rejected"):
            raise ValueError("Approval status must be 'approved' or 'rejected'.")
        now = utc_now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM approval_queue WHERE id = ?", (approval_id,)).fetchone()
            if not row:
                raise ValueError(f"Approval #{approval_id} not found.")
            conn.execute(
                """
                UPDATE approval_queue
                SET status = ?, reviewed_by = ?, review_notes = ?, reviewed_at = ?
                WHERE id = ?
                """,
                (status, reviewed_by, notes, now, approval_id),
            )
            if row["entity_type"] == "communication" and row["entity_id"] is not None:
                new_comm_status = "approved" if status == "approved" else "rejected"
                conn.execute(
                    "UPDATE communications SET status = ? WHERE id = ?",
                    (new_comm_status, row["entity_id"]),
                )
            elif row["entity_type"] == "marketing_campaign" and row["entity_id"] is not None:
                new_camp_status = "approved" if status == "approved" else "rejected"
                conn.execute(
                    "UPDATE marketing_campaigns SET status = ? WHERE id = ?",
                    (new_camp_status, row["entity_id"]),
                )
        return self.get_approval(approval_id) or {}

    def start_agent_log(self, agent_name: str, job_name: str, metadata: Dict[str, Any]) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_execution_logs (
                    agent_name, job_name, status, items_processed, duration_ms,
                    metadata_json, started_at
                ) VALUES (?, ?, 'running', 0, 0, ?, ?)
                """,
                (agent_name, job_name, json.dumps(metadata), utc_now_iso()),
            )
            return int(cur.lastrowid)

    def finish_agent_log(
        self,
        log_id: int,
        status: str,
        summary: str,
        items_processed: int,
        duration_ms: int,
        error_message: str = "",
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE agent_execution_logs
                SET status = ?, summary = ?, items_processed = ?, duration_ms = ?,
                    error_message = ?, metadata_json = ?, finished_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    summary,
                    int(items_processed),
                    int(duration_ms),
                    error_message,
                    json.dumps(metadata or {}),
                    utc_now_iso(),
                    log_id,
                ),
            )

    def list_agent_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_execution_logs ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Dashboard & Reporting Aggregations ---

    def get_dashboard_metrics(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        industry: str | None = None,
        stage: str | None = None,
    ) -> Dict[str, Any]:
        lead_where = ["1=1"]
        lead_params: List[Any] = []
        if start_date:
            lead_where.append("substr(created_at, 1, 10) >= ?")
            lead_params.append(start_date[:10])
        if end_date:
            lead_where.append("substr(created_at, 1, 10) <= ?")
            lead_params.append(end_date[:10])
        if industry:
            lead_where.append("industry = ?")
            lead_params.append(industry)
        if stage:
            lead_where.append("stage = ?")
            lead_params.append(stage)
        lead_filter = " AND ".join(lead_where)

        date_created_where = ["1=1"]
        date_created_params: List[Any] = []
        if start_date:
            date_created_where.append("substr(created_at, 1, 10) >= ?")
            date_created_params.append(start_date[:10])
        if end_date:
            date_created_where.append("substr(created_at, 1, 10) <= ?")
            date_created_params.append(end_date[:10])
        created_filter = " AND ".join(date_created_where)

        pay_where = ["verified = 1"]
        pay_params: List[Any] = []
        if start_date:
            pay_where.append("substr(paid_at, 1, 10) >= ?")
            pay_params.append(start_date[:10])
        if end_date:
            pay_where.append("substr(paid_at, 1, 10) <= ?")
            pay_params.append(end_date[:10])

        exp_where = ["1=1"]
        exp_params: List[Any] = []
        if start_date:
            exp_where.append("substr(incurred_date, 1, 10) >= ?")
            exp_params.append(start_date[:10])
        if end_date:
            exp_where.append("substr(incurred_date, 1, 10) <= ?")
            exp_params.append(end_date[:10])

        with self._connect() as conn:
            total_leads = int(
                conn.execute(f"SELECT COUNT(*) FROM leads WHERE {lead_filter}", lead_params).fetchone()[0]
            )
            qualified_stages = ("Qualified", "Proposal Prepared", "Awaiting Approval", "Contacted", "Interested", "Negotiation", "Won")
            placeholders = ",".join(["?"] * len(qualified_stages))
            qualified_leads = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM leads WHERE {lead_filter} AND stage IN ({placeholders})",
                    [*lead_params, *qualified_stages],
                ).fetchone()[0]
            )
            interested_clients = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM leads WHERE {lead_filter} AND stage IN ('Interested', 'Negotiation', 'Won')",
                    lead_params,
                ).fetchone()[0]
            )
            proposals_generated = int(
                conn.execute(f"SELECT COUNT(*) FROM proposals WHERE {created_filter}", date_created_params).fetchone()[0]
            )
            pending_approvals = int(
                conn.execute("SELECT COUNT(*) FROM approval_queue WHERE status = 'pending'").fetchone()[0]
            )
            active_projects = int(
                conn.execute("SELECT COUNT(*) FROM projects WHERE status IN ('planned', 'active', 'in_progress')").fetchone()[0]
            )
            completed_projects = int(
                conn.execute("SELECT COUNT(*) FROM projects WHERE status = 'completed'").fetchone()[0]
            )
            verified_revenue = float(
                conn.execute(
                    f"SELECT COALESCE(SUM(amount), 0) FROM payments WHERE {' AND '.join(pay_where)}",
                    pay_params,
                ).fetchone()[0]
            )
            outstanding_invoices = float(
                conn.execute(
                    "SELECT COALESCE(SUM(CASE WHEN amount > paid_amount THEN amount - paid_amount ELSE 0 END), 0) "
                    "FROM invoices WHERE status IN ('issued', 'partial', 'overdue')"
                ).fetchone()[0]
            )
            total_expenses = float(
                conn.execute(
                    f"SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE {' AND '.join(exp_where)}",
                    exp_params,
                ).fetchone()[0]
            )

            stage_rows = conn.execute(
                f"SELECT stage, COUNT(*) AS cnt FROM leads WHERE {lead_filter} GROUP BY stage",
                lead_params,
            ).fetchall()
            stage_counts = {s: 0 for s in LEAD_STAGES}
            for r in stage_rows:
                stage_counts[r["stage"]] = int(r["cnt"])

            ind_rows = conn.execute(
                f"SELECT industry, COUNT(*) AS cnt FROM leads WHERE {lead_filter} GROUP BY industry ORDER BY cnt DESC",
                lead_params,
            ).fetchall()
            industry_counts = [{"industry": r["industry"], "count": int(r["cnt"])} for r in ind_rows]

            perf_rows = conn.execute(
                """
                SELECT agent_name,
                       COUNT(*) AS runs,
                       SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS successes,
                       SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failures,
                       COALESCE(SUM(items_processed), 0) AS items_processed,
                       COALESCE(AVG(duration_ms), 0) AS avg_duration_ms
                FROM agent_execution_logs
                GROUP BY agent_name
                ORDER BY agent_name
                """
            ).fetchall()
            agent_performance = [
                {
                    "agent_name": r["agent_name"],
                    "runs": int(r["runs"]),
                    "successes": int(r["successes"] or 0),
                    "failures": int(r["failures"] or 0),
                    "items_processed": int(r["items_processed"] or 0),
                    "avg_duration_ms": round(float(r["avg_duration_ms"] or 0.0), 1),
                }
                for r in perf_rows
            ]

        estimated_profit = round(verified_revenue - total_expenses, 2)
        return {
            "kpis": {
                "total_leads": total_leads,
                "qualified_leads": qualified_leads,
                "proposals_generated": proposals_generated,
                "pending_approvals": pending_approvals,
                "interested_clients": interested_clients,
                "active_projects": active_projects,
                "completed_projects": completed_projects,
                "monthly_revenue": round(verified_revenue, 2),
                "outstanding_invoices": round(outstanding_invoices, 2),
                "expenses": round(total_expenses, 2),
                "estimated_profit": estimated_profit,
                "agent_performance_count": len(agent_performance),
            },
            "charts": {
                "pipeline_stages": [{"stage": s, "count": stage_counts.get(s, 0)} for s in LEAD_STAGES],
                "leads_by_industry": industry_counts,
                "financial_summary": {
                    "verified_revenue": round(verified_revenue, 2),
                    "outstanding_invoices": round(outstanding_invoices, 2),
                    "expenses": round(total_expenses, 2),
                    "estimated_profit": estimated_profit,
                },
                "agent_performance": agent_performance,
            },
        }
