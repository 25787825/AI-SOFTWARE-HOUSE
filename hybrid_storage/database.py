"""Hybrid Supabase PostgreSQL + SQLite database layer for multi-site media storage."""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from hybrid_storage.security import (
    AccessContext,
    AuthorizationError,
    AuthorizationService,
    DuplicateMediaError,
    RetentionProtectedError,
    redact_secrets,
)


PACKAGE_DIR = Path(__file__).resolve().parent
MIGRATIONS_DIR = PACKAGE_DIR.parent / "supabase" / "migrations"
SQLITE_SCHEMA_PATH = PACKAGE_DIR / "schema_sqlite.sql"


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def _normalize_row(row: Any) -> Dict[str, Any]:
    if row is None:
        return {}
    out: Dict[str, Any] = {}
    for k, v in dict(row).items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, uuid.UUID):
            out[k] = str(v)
        else:
            out[k] = v
    return out


def _translate_qmarks(sql: str) -> str:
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
    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    def fetchone(self) -> Optional[Dict[str, Any]]:
        row = self._cursor.fetchone()
        return _normalize_row(row) if row is not None else None

    def fetchall(self) -> List[Dict[str, Any]]:
        return [_normalize_row(r) for r in self._cursor.fetchall()]


class _PgConnectionAdapter:
    def __init__(self, conn: Any, driver_name: str) -> None:
        self._conn = conn
        self._driver_name = driver_name

    def _new_cursor(self) -> Any:
        if self._driver_name == "psycopg2":
            import psycopg2.extras  # type: ignore

            return self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        return self._conn.cursor()

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> _PgCursorAdapter:
        pg_sql = _translate_qmarks(sql).strip()
        cur = self._new_cursor()
        cur.execute(pg_sql, params)
        return _PgCursorAdapter(cur)

    def executescript(self, sql_script: str) -> None:
        cur = self._conn.cursor()
        cur.execute(sql_script)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


class HybridStorageDatabase:
    """Unified database layer for Supabase PostgreSQL and local SQLite parity."""

    REQUIRED_TABLES = [
        "sites",
        "user_profiles",
        "customers",
        "media_files",
        "media_sync_jobs",
        "upload_logs",
        "user_permissions",
        "audit_logs",
        "sync_agent_heartbeats",
        "backup_runs",
    ]
    RLS_ROLE_CANDIDATES: Tuple[str, ...] = ("hybrid_rls_user", "authenticated")

    def __init__(
        self,
        db_path: Path | str | None = None,
        database_url: str | None = None,
        strict_postgres: bool = False,
    ) -> None:
        env_url = (
            os.environ.get("SUPABASE_DB_URL", "").strip()
            or os.environ.get("DATABASE_URL", "").strip()
        )
        self.database_url = (database_url if database_url is not None else env_url).strip()
        self.db_path = str(
            db_path or os.environ.get("HYBRID_SQLITE_DB_PATH") or "data/hybrid_storage.db"
        )
        self.strict_postgres = strict_postgres
        self.backend = "sqlite"
        self.live_postgres_connected = False
        self.status_detail = "Using local SQLite hybrid storage database."
        self._pg_driver: Any = None
        self._pg_driver_name = ""
        self._memory_conn: Optional[sqlite3.Connection] = None

        if self.database_url.startswith(("postgres://", "postgresql://")):
            self._probe_postgres()

        if self.backend == "sqlite" and self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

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
            self.status_detail = "PostgreSQL driver not installed; falling back to SQLite."
            if self.strict_postgres:
                raise RuntimeError(self.status_detail)
            return

        try:
            conn = driver.connect(self.database_url, connect_timeout=5)
            conn.close()
            self._pg_driver = driver
            self._pg_driver_name = driver_name
            self.backend = "postgresql"
            self.live_postgres_connected = True
            self.status_detail = f"Connected to Supabase/PostgreSQL via {driver_name}."
        except Exception as exc:
            self.status_detail = f"PostgreSQL unavailable ({redact_secrets(str(exc))}); falling back to SQLite."
            if self.strict_postgres:
                raise RuntimeError(self.status_detail) from exc

    def _current_role_bypasses_rls(self, adapter: _PgConnectionAdapter) -> bool:
        row = adapter.execute(
            "SELECT (rolsuper OR rolbypassrls) AS bypasses FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        return bool(row and row.get("bypasses"))

    def _resolve_rls_role(self, adapter: _PgConnectionAdapter) -> Optional[str]:
        placeholders = ", ".join(["?"] * len(self.RLS_ROLE_CANDIDATES))
        rows = adapter.execute(
            f"SELECT rolname FROM pg_roles WHERE rolname IN ({placeholders}) AND NOT rolsuper AND NOT rolbypassrls",
            self.RLS_ROLE_CANDIDATES,
        ).fetchall()
        available = {str(r["rolname"]) for r in rows}
        for candidate in self.RLS_ROLE_CANDIDATES:
            if candidate in available:
                return candidate
        return None

    def is_rls_enforced_for_role(self, role_name: str = "hybrid_rls_user") -> bool:
        """Return True on PostgreSQL when role_name exists with NOSUPERUSER and NOBYPASSRLS."""
        if self.backend != "postgresql" or role_name not in self.RLS_ROLE_CANDIDATES:
            return False
        with self._connect(set_owner_context=False, enforce_rls=False) as conn:
            row = conn.execute(
                "SELECT (NOT rolsuper AND NOT rolbypassrls) AS enforced FROM pg_roles WHERE rolname = ?",
                (role_name,),
            ).fetchone()
        return bool(row and row.get("enforced"))

    @contextmanager
    def _connect(
        self,
        set_owner_context: bool = True,
        access_context: Optional[AccessContext] = None,
        enforce_rls: Optional[bool] = None,
    ) -> Iterable[Any]:
        if self.backend == "postgresql" and self._pg_driver is not None:
            if self._pg_driver_name == "psycopg":
                from psycopg.rows import dict_row  # type: ignore

                raw_conn = self._pg_driver.connect(self.database_url, row_factory=dict_row)
            else:
                raw_conn = self._pg_driver.connect(self.database_url)
            adapter = _PgConnectionAdapter(raw_conn, self._pg_driver_name)
            try:
                should_enforce_rls = (
                    access_context is not None
                    or enforce_rls is True
                    or (enforce_rls is None and not set_owner_context)
                )
                if should_enforce_rls:
                    if self._current_role_bypasses_rls(adapter):
                        rls_role = self._resolve_rls_role(adapter)
                        if rls_role is None:
                            raise AuthorizationError(
                                "Cannot enforce PostgreSQL RLS: session role bypasses RLS and no NOBYPASSRLS runtime role is available."
                            )
                        # rls_role is strictly allowlisted from RLS_ROLE_CANDIDATES
                        adapter.execute(f"SET LOCAL ROLE {rls_role}")
                    if access_context is not None:
                        adapter.execute("SELECT set_config('app.current_role', ?, true)", (access_context.role,))
                        adapter.execute("SELECT set_config('app.current_site_id', ?, true)", (access_context.site_id or "",))
                        adapter.execute("SELECT set_config('app.current_profile_id', ?, true)", (access_context.profile_id or "",))
                        adapter.execute(
                            "SELECT set_config('app.mfa_verified', ?, true)",
                            ("true" if access_context.mfa_verified else "false",),
                        )
                elif set_owner_context:
                    adapter.execute("SELECT set_config('app.current_role', 'owner', true)")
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
                self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._memory_conn.row_factory = sqlite3.Row
                self._memory_conn.execute("PRAGMA foreign_keys = ON;")
            yield self._memory_conn
            self._memory_conn.commit()
            return

        conn = sqlite3.connect(self.db_path, check_same_thread=False)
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

    @contextmanager
    def rls_session(self, ctx: AccessContext) -> Iterable[Any]:
        """Open a transaction scoped to the authenticated AccessContext with PostgreSQL RLS enforced."""
        actor = AuthorizationService.require_authenticated(ctx)
        with self._connect(set_owner_context=False, access_context=actor, enforce_rls=True) as conn:
            yield conn

    def apply_migrations(self) -> List[str]:
        """Apply SQL migrations idempotently for PostgreSQL or SQLite."""
        applied: List[str] = []
        if self.backend == "postgresql":
            migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
            with self._connect(set_owner_context=False, enforce_rls=False) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS hybrid_schema_migrations (
                        filename TEXT PRIMARY KEY,
                        applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                rows = conn.execute("SELECT filename FROM hybrid_schema_migrations").fetchall()
                already = {r["filename"] for r in rows}
                for mig in migration_files:
                    if mig.name in already:
                        continue
                    sql_text = mig.read_text(encoding="utf-8")
                    conn.executescript(sql_text)
                    conn.execute(
                        "INSERT INTO hybrid_schema_migrations (filename) VALUES (?)",
                        (mig.name,),
                    )
                    applied.append(mig.name)
            return applied

        schema_sql = SQLITE_SCHEMA_PATH.read_text(encoding="utf-8")
        with self._connect() as conn:
            conn.executescript(schema_sql)
        self._seed_default_sites_sqlite()
        applied.append(SQLITE_SCHEMA_PATH.name)
        return applied

    def _seed_default_sites_sqlite(self) -> None:
        defaults = [
            (
                "desi-hood-cars",
                "Desi Hood Cars",
                "https://desi-hood-cars.vercel.app",
                "25787825/desi-hood-cars",
                "Car Selling Website",
                "desi-hood-cars",
                0,
            ),
            (
                "shining-stars-pre-school",
                "Shining Stars Pre School",
                "https://shining-stars-pre-school.vercel.app",
                "25787825/shining-stars-pre-school",
                "School Website",
                "shining-stars-pre-school",
                0,
            ),
        ]
        now = utc_now_iso()
        with self._connect() as conn:
            for slug, name, domain, repo, site_type, folder, medical in defaults:
                existing = conn.execute("SELECT id FROM sites WHERE slug = ?", (slug,)).fetchone()
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO sites (
                            id, slug, name, domain, repo, site_type, local_folder_name,
                            storage_bucket, delivery_bucket, is_sensitive_medical, retention_days, status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'media-staging', 'media-delivery', ?, 2555, 'active', ?, ?)
                        """,
                        (str(uuid.uuid4()), slug, name, domain, repo, site_type, folder, medical, now, now),
                    )

    def get_connection_status(self) -> Dict[str, Any]:
        present: List[str] = []
        with self._connect() as conn:
            if self.backend == "postgresql":
                rows = conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                ).fetchall()
                existing = {r["table_name"] for r in rows}
            else:
                rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                existing = {r["name"] for r in rows}
            present = [t for t in self.REQUIRED_TABLES if t in existing]
        return {
            "backend": self.backend,
            "live_postgres_connected": self.live_postgres_connected,
            "detail": self.status_detail,
            "tables_present": present,
            "all_tables_present": len(present) == len(self.REQUIRED_TABLES),
        }

    # ------------------------------------------------------------------
    # Sites, Profiles, Permissions
    # ------------------------------------------------------------------
    def register_site(
        self,
        slug: str,
        name: str,
        site_type: str,
        domain: str = "",
        repo: str = "",
        local_folder_name: Optional[str] = None,
        is_sensitive_medical: bool = False,
        retention_days: int = 2555,
    ) -> Dict[str, Any]:
        folder = local_folder_name or slug
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM sites WHERE slug = ?", (slug,)).fetchone()
            if existing:
                return _normalize_row(existing)
            site_id = str(uuid.uuid4())
            med_val: Any = bool(is_sensitive_medical) if self.backend == "postgresql" else int(bool(is_sensitive_medical))
            conn.execute(
                """
                INSERT INTO sites (
                    id, slug, name, domain, repo, site_type, local_folder_name,
                    is_sensitive_medical, retention_days, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (site_id, slug, name, domain, repo, site_type, folder, med_val, retention_days, now, now),
            )
            row = conn.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone()
            return _normalize_row(row)

    def get_site_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sites WHERE slug = ?", (slug,)).fetchone()
            return _normalize_row(row) if row else None

    def get_site(self, site_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone()
            return _normalize_row(row) if row else None

    def list_sites(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM sites ORDER BY slug ASC").fetchall()
            return [_normalize_row(r) for r in rows]

    def list_visible_sites(self, ctx: AccessContext) -> List[Dict[str, Any]]:
        """List websites visible to the authenticated actor under strict website isolation."""
        actor = AuthorizationService.require_authenticated(ctx)
        if self.backend == "postgresql":
            with self.rls_session(actor) as conn:
                rows = conn.execute("SELECT * FROM sites ORDER BY slug ASC").fetchall()
                return [_normalize_row(r) for r in rows]
        with self._connect() as conn:
            if actor.role in ("owner", "sync_agent"):
                rows = conn.execute("SELECT * FROM sites ORDER BY slug ASC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sites WHERE id = ? ORDER BY slug ASC",
                    (actor.site_id,),
                ).fetchall()
            return [_normalize_row(r) for r in rows]

    def create_user_profile(
        self,
        site_id: str,
        email: str,
        full_name: str,
        role: str = "consumer",
        auth_user_id: Optional[str] = None,
        mfa_verified: bool = False,
        phone: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        profile_id = str(uuid.uuid4())
        auth_uid = auth_user_id or str(uuid.uuid4())
        mfa_val: Any = bool(mfa_verified) if self.backend == "postgresql" else int(bool(mfa_verified))
        active_val: Any = True if self.backend == "postgresql" else 1
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_profiles (
                    id, auth_user_id, site_id, email, full_name, phone, role,
                    is_active, mfa_verified, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (profile_id, auth_uid, site_id, email, full_name, phone, role, active_val, mfa_val, now, now),
            )
            row = conn.execute("SELECT * FROM user_profiles WHERE id = ?", (profile_id,)).fetchone()
            return _normalize_row(row)

    def grant_permission(
        self,
        site_id: str,
        user_profile_id: str,
        permission_key: str,
        resource_scope: str = "own",
        granted_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        perm_id = str(uuid.uuid4())
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT id FROM user_permissions
                WHERE site_id = ? AND user_profile_id = ? AND permission_key = ?
                """,
                (site_id, user_profile_id, permission_key),
            ).fetchone()
            if existing:
                return _normalize_row(existing)
            conn.execute(
                """
                INSERT INTO user_permissions (
                    id, site_id, user_profile_id, permission_key, resource_scope, granted_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (perm_id, site_id, user_profile_id, permission_key, resource_scope, granted_by, now),
            )
            row = conn.execute("SELECT * FROM user_permissions WHERE id = ?", (perm_id,)).fetchone()
            return _normalize_row(row)

    # ------------------------------------------------------------------
    # Consumers / Customers
    # ------------------------------------------------------------------
    def register_customer(
        self,
        ctx: AccessContext,
        site_id: str,
        full_name: str,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        user_profile_id: Optional[str] = None,
        customer_type: str = "consumer",
        contains_phi: bool = False,
        external_ref: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        target_profile = user_profile_id or (ctx.profile_id if ctx.role == "consumer" else None)
        try:
            AuthorizationService.assert_customer_write(ctx, site_id, target_profile, contains_phi=contains_phi)
        except AuthorizationError as exc:
            self.log_audit_event(
                site_id=site_id,
                actor_profile_id=ctx.profile_id,
                actor_role=ctx.role,
                action="customer.create",
                resource_type="customers",
                resource_id=None,
                outcome="denied",
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                details={"reason": str(exc)},
            )
            raise

        now = utc_now_iso()
        customer_id = str(uuid.uuid4())
        phi_val: Any = bool(contains_phi) if self.backend == "postgresql" else int(bool(contains_phi))
        meta_text = json.dumps(metadata or {})
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO customers (
                    id, site_id, user_profile_id, external_ref, full_name, email, phone,
                    customer_type, metadata_json, contains_phi, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    customer_id,
                    site_id,
                    target_profile,
                    external_ref,
                    full_name,
                    email,
                    phone,
                    customer_type,
                    meta_text,
                    phi_val,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        self.log_audit_event(
            site_id=site_id,
            actor_profile_id=ctx.profile_id,
            actor_role=ctx.role,
            action="customer.create",
            resource_type="customers",
            resource_id=customer_id,
            outcome="allowed",
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            details={"contains_phi": contains_phi},
        )
        return _normalize_row(row)

    def get_customer(self, ctx: AccessContext, customer_id: str) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM customers WHERE id = ? AND deleted_at IS NULL",
                (customer_id,),
            ).fetchone()
        if not row:
            raise AuthorizationError("Customer record not found or access denied.")
        customer = _normalize_row(row)
        try:
            AuthorizationService.assert_customer_read(ctx, customer)
        except AuthorizationError as exc:
            self.log_audit_event(
                site_id=customer["site_id"],
                actor_profile_id=ctx.profile_id,
                actor_role=ctx.role,
                action="customer.read",
                resource_type="customers",
                resource_id=customer_id,
                outcome="denied",
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                details={"reason": str(exc)},
            )
            raise
        if customer.get("contains_phi"):
            self.log_audit_event(
                site_id=customer["site_id"],
                actor_profile_id=ctx.profile_id,
                actor_role=ctx.role,
                action="customer.read_phi",
                resource_type="customers",
                resource_id=customer_id,
                outcome="allowed",
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
        return customer

    def list_customers(self, ctx: AccessContext, site_id: Optional[str] = None) -> List[Dict[str, Any]]:
        actor = AuthorizationService.require_authenticated(ctx)
        target_site = site_id or actor.site_id
        AuthorizationService.require_site_access(actor, target_site)
        with self._connect() as conn:
            if actor.role == "consumer":
                rows = conn.execute(
                    """
                    SELECT * FROM customers
                    WHERE site_id = ? AND user_profile_id = ? AND deleted_at IS NULL
                    ORDER BY created_at DESC
                    """,
                    (target_site, actor.profile_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM customers
                    WHERE site_id = ? AND deleted_at IS NULL
                    ORDER BY created_at DESC
                    """,
                    (target_site,),
                ).fetchall()
        results: List[Dict[str, Any]] = []
        for raw in rows:
            item = _normalize_row(raw)
            try:
                AuthorizationService.assert_customer_read(actor, item)
                results.append(item)
            except AuthorizationError:
                continue
        return results

    # ------------------------------------------------------------------
    # Media Files & Sync Jobs
    # ------------------------------------------------------------------
    def find_media_by_checksum(self, site_id: str, sha256_checksum: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM media_files
                WHERE site_id = ? AND sha256_checksum = ? AND deleted_at IS NULL
                LIMIT 1
                """,
                (site_id, sha256_checksum.lower()),
            ).fetchone()
            return _normalize_row(row) if row else None

    def create_media_record(
        self,
        site_id: str,
        customer_id: Optional[str],
        uploaded_by: Optional[str],
        original_filename: str,
        stored_filename: str,
        mime_type: str,
        file_size_bytes: int,
        sha256_checksum: str,
        source_mode: str,
        storage_status: str,
        cloud_staging_path: Optional[str] = None,
        cloud_delivery_path: Optional[str] = None,
        local_relative_path: Optional[str] = None,
        is_sensitive_medical: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        existing = self.find_media_by_checksum(site_id, sha256_checksum)
        if existing:
            raise DuplicateMediaError(
                f"Duplicate photo detected for site '{site_id}' with SHA-256 {sha256_checksum}."
            )
        now = utc_now_iso()
        media_id = str(uuid.uuid4())
        med_val: Any = bool(is_sensitive_medical) if self.backend == "postgresql" else int(bool(is_sensitive_medical))
        block_val: Any = True if self.backend == "postgresql" else 1
        local_ver = now if local_relative_path else None
        cloud_ver = now if cloud_delivery_path else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO media_files (
                    id, site_id, customer_id, uploaded_by, original_filename, stored_filename,
                    mime_type, file_size_bytes, sha256_checksum, source_mode, storage_status,
                    cloud_staging_path, cloud_delivery_path, local_relative_path,
                    local_verified_at, cloud_verified_at, is_sensitive_medical, auto_delete_blocked,
                    metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    media_id,
                    site_id,
                    customer_id,
                    uploaded_by,
                    original_filename,
                    stored_filename,
                    mime_type,
                    int(file_size_bytes),
                    sha256_checksum.lower(),
                    source_mode,
                    storage_status,
                    cloud_staging_path,
                    cloud_delivery_path,
                    local_relative_path,
                    local_ver,
                    cloud_ver,
                    med_val,
                    block_val,
                    json.dumps(metadata or {}),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM media_files WHERE id = ?", (media_id,)).fetchone()
            return _normalize_row(row)

    def get_media_record(self, ctx: AccessContext, media_file_id: str) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT m.*, s.slug AS site_slug, s.local_folder_name
                FROM media_files m
                JOIN sites s ON s.id = m.site_id
                WHERE m.id = ? AND m.deleted_at IS NULL
                """,
                (media_file_id,),
            ).fetchone()
            if not row:
                raise AuthorizationError("Media file not found or access denied.")
            media = _normalize_row(row)
            cust = None
            if media.get("customer_id"):
                c_row = conn.execute("SELECT * FROM customers WHERE id = ?", (media["customer_id"],)).fetchone()
                cust = _normalize_row(c_row) if c_row else None

        try:
            AuthorizationService.assert_media_read(ctx, media, cust)
        except AuthorizationError as exc:
            self.log_audit_event(
                site_id=media["site_id"],
                actor_profile_id=ctx.profile_id,
                actor_role=ctx.role,
                action="media.read",
                resource_type="media_files",
                resource_id=media_file_id,
                outcome="denied",
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                details={"reason": str(exc)},
            )
            raise
        return media

    def get_media_record_internal(self, media_file_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT m.*, s.slug AS site_slug, s.local_folder_name
                FROM media_files m
                JOIN sites s ON s.id = m.site_id
                WHERE m.id = ? AND m.deleted_at IS NULL
                """,
                (media_file_id,),
            ).fetchone()
            return _normalize_row(row) if row else None

    def create_sync_job(
        self,
        site_id: str,
        media_file_id: str,
        direction: str = "cloud_to_local",
        priority: int = 100,
        max_attempts: int = 5,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        job_id = str(uuid.uuid4())
        chk_val: Any = False if self.backend == "postgresql" else 0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO media_sync_jobs (
                    id, site_id, media_file_id, direction, status, priority,
                    attempt_count, max_attempts, next_retry_at, checksum_verified,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'pending', ?, 0, ?, ?, ?, ?, ?)
                """,
                (job_id, site_id, media_file_id, direction, priority, max_attempts, now, chk_val, now, now),
            )
            row = conn.execute("SELECT * FROM media_sync_jobs WHERE id = ?", (job_id,)).fetchone()
            return _normalize_row(row)

    def claim_pending_sync_jobs(
        self,
        agent_id: str,
        limit: int = 10,
        site_slug: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        now = utc_now_iso()
        claimed: List[Dict[str, Any]] = []
        with self._connect() as conn:
            params: List[Any] = [now]
            site_filter = ""
            if site_slug:
                site_filter = "AND s.slug = ?"
                params.append(site_slug)
            params.append(int(limit))
            rows = conn.execute(
                f"""
                SELECT j.*, s.slug AS site_slug, s.local_folder_name,
                       m.stored_filename, m.original_filename, m.sha256_checksum,
                       m.cloud_staging_path, m.cloud_delivery_path, m.local_relative_path,
                       m.file_size_bytes, m.mime_type
                FROM media_sync_jobs j
                JOIN sites s ON s.id = j.site_id
                JOIN media_files m ON m.id = j.media_file_id
                WHERE j.direction = 'cloud_to_local'
                  AND j.status IN ('pending', 'failed')
                  AND j.attempt_count < j.max_attempts
                  AND j.next_retry_at <= ?
                  AND m.deleted_at IS NULL
                  {site_filter}
                ORDER BY j.priority ASC, j.created_at ASC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()

            for raw in rows:
                job = _normalize_row(raw)
                cur_attempt = int(job["attempt_count"]) + 1
                conn.execute(
                    """
                    UPDATE media_sync_jobs
                    SET status = 'claimed',
                        attempt_count = ?,
                        claimed_by_agent = ?,
                        claimed_at = ?,
                        updated_at = ?
                    WHERE id = ? AND status IN ('pending', 'failed')
                    """,
                    (cur_attempt, agent_id, now, now, job["id"]),
                )
                job["attempt_count"] = cur_attempt
                job["status"] = "claimed"
                job["claimed_by_agent"] = agent_id
                claimed.append(job)
        return claimed

    def mark_sync_job_completed(
        self,
        job_id: str,
        media_file_id: str,
        local_relative_path: str,
        agent_id: str,
    ) -> None:
        now = utc_now_iso()
        chk_true: Any = True if self.backend == "postgresql" else 1
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE media_sync_jobs
                SET status = 'completed',
                    checksum_verified = ?,
                    claimed_by_agent = ?,
                    completed_at = ?,
                    last_error = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (chk_true, agent_id, now, now, job_id),
            )
            conn.execute(
                """
                UPDATE media_files
                SET storage_status = 'synced',
                    local_relative_path = ?,
                    local_verified_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (local_relative_path, now, now, media_file_id),
            )

    def mark_sync_job_failed(
        self,
        job_id: str,
        media_file_id: str,
        error_message: str,
        retry_delay_seconds: int = 30,
    ) -> str:
        now_dt = utc_now()
        now = now_dt.isoformat()
        safe_err = redact_secrets(error_message)[:1000]
        with self._connect() as conn:
            row = conn.execute("SELECT attempt_count, max_attempts FROM media_sync_jobs WHERE id = ?", (job_id,)).fetchone()
            attempts = int(row["attempt_count"]) if row else 1
            max_attempts = int(row["max_attempts"]) if row else 5
            is_dead = attempts >= max_attempts
            new_status = "dead_letter" if is_dead else "failed"
            backoff_seconds = retry_delay_seconds * (2 ** max(0, attempts - 1))
            next_retry = (now_dt + timedelta(seconds=backoff_seconds)).isoformat()
            conn.execute(
                """
                UPDATE media_sync_jobs
                SET status = ?,
                    last_error = ?,
                    next_retry_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_status, safe_err, next_retry, now, job_id),
            )
            if is_dead:
                conn.execute(
                    "UPDATE media_files SET storage_status = 'sync_failed', updated_at = ? WHERE id = ?",
                    (now, media_file_id),
                )
        return new_status

    def update_media_cloud_paths(
        self,
        media_file_id: str,
        cloud_staging_path: Optional[str] = None,
        cloud_delivery_path: Optional[str] = None,
        storage_status: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media_files WHERE id = ?", (media_file_id,)).fetchone()
            if not row:
                return
            current = _normalize_row(row)
            conn.execute(
                """
                UPDATE media_files
                SET cloud_staging_path = ?,
                    cloud_delivery_path = ?,
                    cloud_verified_at = ?,
                    storage_status = COALESCE(?, storage_status),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    cloud_staging_path or current.get("cloud_staging_path"),
                    cloud_delivery_path or current.get("cloud_delivery_path"),
                    now,
                    storage_status,
                    now,
                    media_file_id,
                ),
            )

    def request_retention_soft_delete(
        self,
        ctx: AccessContext,
        media_file_id: str,
        reason: str,
        allow_override: bool = False,
    ) -> Dict[str, Any]:
        actor = AuthorizationService.require_authenticated(ctx)
        media = self.get_media_record_internal(media_file_id)
        if not media:
            raise AuthorizationError("Media file not found.")
        AuthorizationService.require_site_access(actor, media["site_id"])

        if actor.role not in {"owner", "admin"}:
            raise RetentionProtectedError("Only owner or site admin can initiate retention soft-deletion.")
        if bool(media.get("auto_delete_blocked", True)) and not allow_override:
            raise RetentionProtectedError(
                "Automatic or unconfirmed deletion is blocked by retention protection (auto_delete_blocked=true)."
            )
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE media_files SET deleted_at = ?, storage_status = 'archived', updated_at = ? WHERE id = ?",
                (now, now, media_file_id),
            )
        self.log_audit_event(
            site_id=media["site_id"],
            actor_profile_id=actor.profile_id,
            actor_role=actor.role,
            action="media.retention_soft_delete",
            resource_type="media_files",
            resource_id=media_file_id,
            outcome="allowed",
            ip_address=actor.ip_address,
            user_agent=actor.user_agent,
            details={"reason": reason},
        )
        return {"id": media_file_id, "deleted_at": now, "status": "archived"}

    # ------------------------------------------------------------------
    # Logs, Heartbeats, Backups, Dashboard Metrics
    # ------------------------------------------------------------------
    def _resolve_existing_profile_id(
        self,
        conn: Any,
        actor_profile_id: Optional[str],
        details: Dict[str, Any],
    ) -> Tuple[Optional[str], Dict[str, Any]]:
        if not actor_profile_id:
            return None, details
        exists = conn.execute(
            "SELECT id FROM user_profiles WHERE id = ? LIMIT 1",
            (actor_profile_id,),
        ).fetchone()
        if exists:
            return actor_profile_id, details
        enriched = dict(details)
        enriched["claimed_actor_profile_id"] = actor_profile_id
        return None, enriched

    def log_upload_event(
        self,
        site_id: str,
        source_mode: str,
        event_type: str,
        status: str,
        media_file_id: Optional[str] = None,
        actor_profile_id: Optional[str] = None,
        client_ip: Optional[str] = None,
        file_size_bytes: Optional[int] = None,
        sha256_checksum: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> str:
        now = utc_now_iso()
        log_id = str(uuid.uuid4())
        with self._connect() as conn:
            safe_actor_id, merged_details = self._resolve_existing_profile_id(
                conn, actor_profile_id, dict(details or {})
            )
            safe_details = json.dumps(redact_secrets(merged_details))
            conn.execute(
                """
                INSERT INTO upload_logs (
                    id, site_id, media_file_id, actor_profile_id, source_mode, event_type,
                    status, client_ip, file_size_bytes, sha256_checksum, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    site_id,
                    media_file_id,
                    safe_actor_id,
                    source_mode,
                    event_type,
                    status,
                    client_ip,
                    file_size_bytes,
                    sha256_checksum,
                    safe_details,
                    now,
                ),
            )
        return log_id

    def log_audit_event(
        self,
        action: str,
        resource_type: str,
        outcome: str,
        site_id: Optional[str] = None,
        actor_profile_id: Optional[str] = None,
        actor_role: Optional[str] = None,
        resource_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> str:
        now = utc_now_iso()
        audit_id = str(uuid.uuid4())
        with self._connect() as conn:
            safe_actor_id, merged_details = self._resolve_existing_profile_id(
                conn, actor_profile_id, dict(details or {})
            )
            safe_details = json.dumps(redact_secrets(merged_details))
            conn.execute(
                """
                INSERT INTO audit_logs (
                    id, site_id, actor_profile_id, actor_role, action, resource_type,
                    resource_id, outcome, ip_address, user_agent, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    site_id,
                    safe_actor_id,
                    actor_role,
                    action,
                    resource_type,
                    resource_id,
                    outcome,
                    ip_address,
                    user_agent,
                    safe_details,
                    now,
                ),
            )
        return audit_id

    def upsert_agent_heartbeat(
        self,
        agent_id: str,
        hostname: str,
        status: str,
        poll_interval_seconds: int,
        last_sync_at: Optional[str] = None,
        pending_jobs_seen: int = 0,
        local_storage_bytes: int = 0,
        disk_free_bytes: int = 0,
        last_error: Optional[str] = None,
        version: str = "1.0.0",
    ) -> None:
        now = utc_now_iso()
        safe_err = redact_secrets(last_error) if last_error else None
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, last_sync_at FROM sync_agent_heartbeats WHERE agent_id = ?",
                (agent_id,),
            ).fetchone()
            if existing:
                keep_sync = last_sync_at or existing["last_sync_at"]
                conn.execute(
                    """
                    UPDATE sync_agent_heartbeats
                    SET hostname = ?, status = ?, poll_interval_seconds = ?, last_poll_at = ?,
                        last_sync_at = ?, pending_jobs_seen = ?, local_storage_bytes = ?,
                        disk_free_bytes = ?, last_error = ?, version = ?, updated_at = ?
                    WHERE agent_id = ?
                    """,
                    (
                        hostname,
                        status,
                        poll_interval_seconds,
                        now,
                        keep_sync,
                        pending_jobs_seen,
                        local_storage_bytes,
                        disk_free_bytes,
                        safe_err,
                        version,
                        now,
                        agent_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO sync_agent_heartbeats (
                        id, agent_id, hostname, status, poll_interval_seconds, last_poll_at,
                        last_sync_at, pending_jobs_seen, local_storage_bytes, disk_free_bytes,
                        last_error, version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        agent_id,
                        hostname,
                        status,
                        poll_interval_seconds,
                        now,
                        last_sync_at,
                        pending_jobs_seen,
                        local_storage_bytes,
                        disk_free_bytes,
                        safe_err,
                        version,
                        now,
                        now,
                    ),
                )

    def create_backup_run(
        self,
        backup_type: str,
        backup_location: str,
        site_id: Optional[str] = None,
    ) -> str:
        now = utc_now_iso()
        run_id = str(uuid.uuid4())
        rec_false: Any = False if self.backend == "postgresql" else 0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO backup_runs (
                    id, site_id, backup_type, status, backup_location, file_count,
                    total_bytes, recovery_verified, started_at, created_at
                ) VALUES (?, ?, ?, 'running', ?, 0, 0, ?, ?, ?)
                """,
                (run_id, site_id, backup_type, backup_location, rec_false, now, now),
            )
        return run_id

    def complete_backup_run(
        self,
        run_id: str,
        status: str,
        file_count: int = 0,
        total_bytes: int = 0,
        manifest_sha256: Optional[str] = None,
        recovery_verified: bool = False,
        error_message: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        ver_val: Any = bool(recovery_verified) if self.backend == "postgresql" else int(bool(recovery_verified))
        verified_at = now if recovery_verified else None
        safe_err = redact_secrets(error_message) if error_message else None
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE backup_runs
                SET status = ?, file_count = ?, total_bytes = ?, manifest_sha256 = ?,
                    recovery_verified = ?, verified_at = ?, error_message = ?, completed_at = ?
                WHERE id = ?
                """,
                (status, file_count, total_bytes, manifest_sha256, ver_val, verified_at, safe_err, now, run_id),
            )

    def list_backup_runs(self, site_id: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if site_id:
                rows = conn.execute(
                    "SELECT * FROM backup_runs WHERE site_id = ? ORDER BY created_at DESC LIMIT ?",
                    (site_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM backup_runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [_normalize_row(r) for r in rows]

    def export_all_tables_snapshot(self) -> Dict[str, List[Dict[str, Any]]]:
        """Export all 10 hybrid storage tables as JSON-serializable lists for DB backup."""
        snapshot: Dict[str, List[Dict[str, Any]]] = {}
        with self._connect() as conn:
            for tbl in self.REQUIRED_TABLES:
                rows = conn.execute(f"SELECT * FROM {tbl}").fetchall()
                snapshot[tbl] = [_normalize_row(r) for r in rows]
        return snapshot

    def get_storage_dashboard_metrics(
        self,
        site_slug: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        stale_agent_seconds: int = 180,
    ) -> Dict[str, Any]:
        site_id_filter: Optional[str] = None
        if site_slug:
            site = self.get_site_by_slug(site_slug)
            site_id_filter = site["id"] if site else "__nonexistent__"

        def build_where(alias: str = "", include_deleted: bool = False) -> Tuple[str, List[Any]]:
            prefix = f"{alias}." if alias else ""
            clauses: List[str] = []
            params: List[Any] = []
            if not include_deleted:
                clauses.append(f"{prefix}deleted_at IS NULL")
            if site_id_filter:
                clauses.append(f"{prefix}site_id = ?")
                params.append(site_id_filter)
            if start_date:
                clauses.append(f"substr(CAST({prefix}created_at AS TEXT), 1, 10) >= ?")
                params.append(start_date[:10])
            if end_date:
                clauses.append(f"substr(CAST({prefix}created_at AS TEXT), 1, 10) <= ?")
                params.append(end_date[:10])
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            return where_sql, params

        with self._connect() as conn:
            cust_where, cust_params = build_where()
            total_consumers = int(
                conn.execute(f"SELECT COUNT(*) AS cnt FROM customers {cust_where}", tuple(cust_params)).fetchone()["cnt"]
            )

            media_where, media_params = build_where()
            media_agg = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_photos,
                    COALESCE(SUM(CASE WHEN local_relative_path IS NOT NULL THEN file_size_bytes ELSE 0 END), 0) AS local_bytes,
                    COALESCE(SUM(CASE WHEN cloud_delivery_path IS NOT NULL OR cloud_staging_path IS NOT NULL THEN file_size_bytes ELSE 0 END), 0) AS cloud_bytes,
                    COALESCE(SUM(CASE WHEN storage_status = 'synced' THEN 1 ELSE 0 END), 0) AS synced_photos
                FROM media_files
                {media_where}
                """,
                tuple(media_params),
            ).fetchone()

            job_where, job_params = build_where(include_deleted=True)
            pending_sync_jobs = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*) AS cnt FROM media_sync_jobs
                    {job_where + (" AND " if job_where else "WHERE ")}status IN ('pending', 'claimed', 'downloading', 'verifying', 'failed')
                    """,
                    tuple(job_params),
                ).fetchone()["cnt"]
            )

            last_sync_row = conn.execute(
                f"""
                SELECT MAX(completed_at) AS last_sync FROM media_sync_jobs
                {job_where + (" AND " if job_where else "WHERE ")}status = 'completed'
                """,
                tuple(job_params),
            ).fetchone()

            log_where, log_params = build_where(include_deleted=True)
            failed_uploads = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*) AS cnt FROM upload_logs
                    {log_where + (" AND " if log_where else "WHERE ")}status IN ('failed', 'rejected')
                    """,
                    tuple(log_params),
                ).fetchone()["cnt"]
            )

            hb_row = conn.execute(
                "SELECT * FROM sync_agent_heartbeats ORDER BY last_poll_at DESC LIMIT 1"
            ).fetchone()
            agent_status = "offline"
            agent_detail: Optional[Dict[str, Any]] = None
            if hb_row:
                agent_detail = _normalize_row(hb_row)
                raw_status = str(agent_detail.get("status", "offline"))
                last_poll_str = str(agent_detail.get("last_poll_at") or "")
                is_fresh = False
                if last_poll_str:
                    try:
                        lp = datetime.fromisoformat(last_poll_str.replace("Z", "+00:00"))
                        if lp.tzinfo is None:
                            lp = lp.replace(tzinfo=timezone.utc)
                        is_fresh = (utc_now() - lp).total_seconds() <= stale_agent_seconds
                    except ValueError:
                        is_fresh = False
                agent_status = raw_status if (raw_status == "online" and is_fresh) else "offline"

            backup_rows = conn.execute(
                "SELECT * FROM backup_runs ORDER BY created_at DESC LIMIT 10"
            ).fetchall()
            backups = [_normalize_row(r) for r in backup_rows]
            latest_backup = backups[0] if backups else None
            verified_backup = next((b for b in backups if b.get("recovery_verified")), None)

            recent_jobs_rows = conn.execute(
                f"""
                SELECT j.id, s.slug AS site_slug, m.original_filename, j.direction, j.status,
                       j.attempt_count, j.checksum_verified, j.last_error, j.completed_at, j.created_at
                FROM media_sync_jobs j
                JOIN sites s ON s.id = j.site_id
                JOIN media_files m ON m.id = j.media_file_id
                {build_where('j', include_deleted=True)[0]}
                ORDER BY j.created_at DESC
                LIMIT 25
                """,
                tuple(build_where("j", include_deleted=True)[1]),
            ).fetchall()

            recent_media_rows = conn.execute(
                f"""
                SELECT m.id, s.slug AS site_slug, m.original_filename, m.mime_type, m.file_size_bytes,
                       m.source_mode, m.storage_status, m.is_sensitive_medical, m.created_at
                FROM media_files m
                JOIN sites s ON s.id = m.site_id
                {build_where('m')[0]}
                ORDER BY m.created_at DESC
                LIMIT 25
                """,
                tuple(build_where("m")[1]),
            ).fetchall()

            sites_rows = conn.execute("SELECT id, slug, name, domain, site_type, status FROM sites ORDER BY slug ASC").fetchall()

        return {
            "filters": {
                "site_slug": site_slug,
                "start_date": start_date,
                "end_date": end_date,
            },
            "kpis": {
                "total_consumers": total_consumers,
                "total_uploaded_photos": int(media_agg["total_photos"]),
                "local_storage_bytes": int(media_agg["local_bytes"]),
                "cloud_storage_bytes": int(media_agg["cloud_bytes"]),
                "pending_sync_jobs": pending_sync_jobs,
                "synced_photos": int(media_agg["synced_photos"]),
                "failed_uploads": failed_uploads,
                "last_successful_sync": last_sync_row["last_sync"] if last_sync_row else None,
                "windows_agent_status": agent_status,
                "backup_status": latest_backup["status"] if latest_backup else "not_run",
            },
            "agent_heartbeat": agent_detail,
            "latest_backup": latest_backup,
            "latest_verified_recovery": verified_backup,
            "sites": [_normalize_row(s) for s in sites_rows],
            "recent_sync_jobs": [_normalize_row(j) for j in recent_jobs_rows],
            "recent_media": [_normalize_row(m) for m in recent_media_rows],
            "recent_backups": backups,
        }
