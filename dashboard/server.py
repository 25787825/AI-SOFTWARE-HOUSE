"""Lightweight HTTP server for the central AI Software House Business Dashboard."""

from __future__ import annotations

import json
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Tuple
from urllib.parse import parse_qs, urlparse

from core.approval import ApprovalGate
from core.config_loader import REPO_ROOT
from dashboard.generator import (
    build_dashboard_payload,
    build_storage_dashboard_section,
    export_report_csv,
    export_report_json,
)
from hybrid_storage.security import (
    AccessContext,
    AuthorizationError,
    LocalSessionTokenManager,
    PathSecurityError,
)


APPROVAL_ACTION_RE = re.compile(r"^/api/approvals/(\d+)/(approve|reject)$")
MEDIA_CONTENT_RE = re.compile(r"^/api/media/([A-Za-z0-9-]+)/content$")


class _DashboardHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        RequestHandlerClass,
        db,
        config: Dict[str, Any],
        base_dir: Path,
        storage_db=None,
        media_display=None,
        token_manager: LocalSessionTokenManager | None = None,
    ) -> None:
        self.db = db
        self.config = config
        self.base_dir = base_dir
        self.dashboard_dir = base_dir / "dashboard"
        self.storage_db = storage_db
        self.media_display = media_display
        self.token_manager = token_manager or LocalSessionTokenManager()
        super().__init__(server_address, RequestHandlerClass)


class DashboardRequestHandler(BaseHTTPRequestHandler):
    """Serves dashboard static files and JSON/CSV API endpoints."""

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status_code: int, content: str, content_type: str, download_name: str | None = None) -> None:
        body = content.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        def q(key: str) -> str | None:
            vals = qs.get(key)
            return vals[0].strip() if vals and vals[0].strip() else None

        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "database": self.server.db.get_connection_status()},
            )
            return

        if path == "/api/dashboard":
            payload = build_dashboard_payload(
                self.server.db,
                self.server.config,
                base_dir=self.server.base_dir,
                start_date=q("start_date"),
                end_date=q("end_date"),
                industry=q("industry"),
                stage=q("stage"),
                storage_db=self.server.storage_db,
                site_slug=q("site_id"),
            )
            self._send_json(HTTPStatus.OK, payload)
            return

        if path == "/api/storage/dashboard":
            storage_payload = build_storage_dashboard_section(
                storage_db=self.server.storage_db,
                base_dir=self.server.base_dir,
                site_slug=q("site_id"),
                start_date=q("start_date"),
                end_date=q("end_date"),
            )
            self._send_json(HTTPStatus.OK, storage_payload)
            return

        media_match = MEDIA_CONTENT_RE.match(path)
        if media_match:
            if self.server.media_display is None:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Local media service not configured."})
                return
            auth_header = (self.headers.get("Authorization") or "").strip()
            if not auth_header.lower().startswith("bearer "):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Bearer authentication token required."})
                return
            token = auth_header[7:].strip()
            try:
                ctx = self.server.token_manager.verify_token(
                    token,
                    ip_address=self.client_address[0] if self.client_address else "127.0.0.1",
                    user_agent=self.headers.get("User-Agent") or "browser",
                )
            except AuthorizationError as exc:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": str(exc)})
                return

            media_id = media_match.group(1)
            try:
                data, mime_type, sha256_hex, safe_filename = self.server.media_display.stream_local_media(ctx, media_id)
            except AuthorizationError as exc:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                return
            except FileNotFoundError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Media file not found."})
                return
            except PathSecurityError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "private, max-age=60")
            self.send_header("ETag", f'"{sha256_hex}"')
            self.send_header("Content-Disposition", f'inline; filename="{safe_filename}"')
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/export":
            report_type = q("type") or "executive"
            fmt = (q("format") or "json").lower()
            if fmt == "csv":
                csv_text = export_report_csv(
                    self.server.db,
                    report_type=report_type,
                    start_date=q("start_date"),
                    end_date=q("end_date"),
                    industry=q("industry"),
                    stage=q("stage"),
                )
                self._send_text(
                    HTTPStatus.OK,
                    csv_text,
                    "text/csv; charset=utf-8",
                    download_name=f"{report_type}_report.csv",
                )
            else:
                json_text = export_report_json(
                    self.server.db,
                    self.server.config,
                    report_type=report_type,
                    base_dir=self.server.base_dir,
                    start_date=q("start_date"),
                    end_date=q("end_date"),
                    industry=q("industry"),
                    stage=q("stage"),
                )
                self._send_text(
                    HTTPStatus.OK,
                    json_text,
                    "application/json; charset=utf-8",
                    download_name=f"{report_type}_report.json",
                )
            return

        # Serve static dashboard files safely
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        target = (self.server.dashboard_dir / rel).resolve()
        if not str(target).startswith(str(self.server.dashboard_dir.resolve())) or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        match = APPROVAL_ACTION_RE.match(parsed.path)
        if not match:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})
            return

        approval_id = int(match.group(1))
        decision = match.group(2)
        length = int(self.headers.get("Content-Length", "0") or 0)
        body_data: Dict[str, Any] = {}
        if length > 0:
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                body_data = json.loads(raw)
            except json.JSONDecodeError:
                body_data = {}

        reviewer = str(body_data.get("reviewed_by") or "Owner")
        notes = str(body_data.get("notes") or "")
        gate = ApprovalGate(self.server.db)
        try:
            if decision == "approve":
                updated = gate.approve(approval_id, reviewed_by=reviewer, notes=notes)
            else:
                updated = gate.reject(approval_id, reviewed_by=reviewer, notes=notes)
            self._send_json(HTTPStatus.OK, {"approval": updated})
        except ValueError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})


def create_server(
    db,
    config: Dict[str, Any],
    host: str = "127.0.0.1",
    port: int = 8080,
    base_dir: Path | str | None = None,
    storage_db=None,
    media_display=None,
    token_manager: LocalSessionTokenManager | None = None,
) -> _DashboardHTTPServer:
    root = Path(base_dir) if base_dir else REPO_ROOT
    return _DashboardHTTPServer(
        (host, port),
        DashboardRequestHandler,
        db=db,
        config=config,
        base_dir=root,
        storage_db=storage_db,
        media_display=media_display,
        token_manager=token_manager,
    )
