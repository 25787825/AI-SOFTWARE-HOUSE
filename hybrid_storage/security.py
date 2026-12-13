"""Security primitives: RBAC, site isolation, medical/PHI gate, rate limiting, and secret redaction."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, Optional, Set


VALID_ROLES = {"owner", "admin", "staff", "consumer", "sync_agent"}


class HybridStorageError(Exception):
    """Base exception for hybrid storage domain errors."""


class AuthorizationError(HybridStorageError):
    """Raised when caller lacks authentication or role authorization."""


class SiteIsolationError(AuthorizationError):
    """Raised on cross-website access attempts."""


class MedicalAccessDeniedError(AuthorizationError):
    """Raised when medical/PHI records are accessed without permission + MFA."""


class RateLimitExceededError(HybridStorageError):
    """Raised when an actor exceeds configured request rate limits."""


class ValidationError(HybridStorageError):
    """Raised when uploaded file metadata, size, MIME, or magic bytes fail validation."""


class PathSecurityError(HybridStorageError):
    """Raised on path traversal, UNC paths, reserved filenames, or root escapes."""


class DuplicateMediaError(HybridStorageError):
    """Raised when a duplicate active SHA-256 file is uploaded for the same website."""


class RetentionProtectedError(HybridStorageError):
    """Raised when automatic or unauthorized deletion is attempted."""


@dataclass(frozen=True)
class AccessContext:
    """Authenticated request context enforced at the application and database boundary."""

    profile_id: str
    site_id: str
    role: str
    permissions: Set[str] = field(default_factory=set)
    mfa_verified: bool = False
    ip_address: str = "127.0.0.1"
    user_agent: str = "internal"
    is_authenticated: bool = True

    def has_permission(self, permission_key: str) -> bool:
        return permission_key in self.permissions


class AuthorizationService:
    """Enforces website-level data isolation, RBAC, own-record isolation, and medical gates."""

    @staticmethod
    def require_authenticated(ctx: Optional[AccessContext]) -> AccessContext:
        if ctx is None or not ctx.is_authenticated or not ctx.profile_id:
            raise AuthorizationError("Authentication required.")
        if ctx.role not in VALID_ROLES:
            raise AuthorizationError(f"Unsupported role: {ctx.role}")
        return ctx

    @classmethod
    def require_site_access(cls, ctx: Optional[AccessContext], target_site_id: str) -> AccessContext:
        actor = cls.require_authenticated(ctx)
        if actor.role in {"owner", "sync_agent"}:
            return actor
        if not actor.site_id or actor.site_id != target_site_id:
            raise SiteIsolationError(
                f"Cross-site access denied: actor site '{actor.site_id}' cannot access '{target_site_id}'."
            )
        return actor

    @classmethod
    def assert_customer_read(cls, ctx: Optional[AccessContext], customer_row: Dict[str, Any]) -> None:
        actor = cls.require_site_access(ctx, str(customer_row["site_id"]))
        if actor.role == "consumer" and customer_row.get("user_profile_id") != actor.profile_id:
            raise AuthorizationError("Consumers can only access their own customer record.")
        if customer_row.get("contains_phi"):
            cls.assert_medical_access(actor, required_permission="medical.read")

    @classmethod
    def assert_customer_write(
        cls,
        ctx: Optional[AccessContext],
        target_site_id: str,
        user_profile_id: Optional[str],
        contains_phi: bool = False,
    ) -> None:
        actor = cls.require_site_access(ctx, target_site_id)
        if actor.role == "consumer":
            if user_profile_id != actor.profile_id:
                raise AuthorizationError("Consumers can only register or update their own customer profile.")
        elif actor.role not in {"owner", "admin", "staff"}:
            raise AuthorizationError(f"Role '{actor.role}' cannot create or modify customer records.")
        if contains_phi:
            cls.assert_medical_access(actor, required_permission="medical.write")

    @classmethod
    def assert_media_read(cls, ctx: Optional[AccessContext], media_row: Dict[str, Any], customer_row: Optional[Dict[str, Any]] = None) -> None:
        actor = cls.require_site_access(ctx, str(media_row["site_id"]))
        if actor.role == "consumer":
            owns_upload = media_row.get("uploaded_by") == actor.profile_id
            owns_customer = bool(customer_row and customer_row.get("user_profile_id") == actor.profile_id)
            if not (owns_upload or owns_customer):
                raise AuthorizationError("Consumers can only access their own authorized media files.")
        elif actor.role not in {"owner", "admin", "staff", "sync_agent"}:
            raise AuthorizationError(f"Role '{actor.role}' cannot read media records.")

        if media_row.get("is_sensitive_medical") and actor.role not in {"owner", "sync_agent"}:
            cls.assert_medical_access(actor, required_permission="medical.read")

    @classmethod
    def assert_media_upload(
        cls,
        ctx: Optional[AccessContext],
        target_site_id: str,
        customer_row: Optional[Dict[str, Any]] = None,
        is_sensitive_medical: bool = False,
    ) -> None:
        actor = cls.require_site_access(ctx, target_site_id)
        if actor.role == "sync_agent":
            raise AuthorizationError("Sync agent cannot initiate primary user photo uploads.")
        if actor.role == "consumer" and customer_row is not None:
            if customer_row.get("user_profile_id") != actor.profile_id:
                raise AuthorizationError("Consumers cannot upload photos to another consumer's record.")
        if is_sensitive_medical or (customer_row and customer_row.get("contains_phi")):
            cls.assert_medical_access(actor, required_permission="medical.write")

    @classmethod
    def assert_medical_access(cls, actor: AccessContext, required_permission: str) -> None:
        if actor.role == "owner":
            return
        if not actor.mfa_verified:
            raise MedicalAccessDeniedError(
                "Sensitive medical/PHI records require MFA-verified authentication (aal2)."
            )
        if not actor.has_permission(required_permission):
            raise MedicalAccessDeniedError(
                f"Sensitive medical/PHI access denied: missing permission '{required_permission}'."
            )


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter keyed by actor/IP/action."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(1, int(window_seconds))
        self._buckets: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def check_and_consume(self, key: str, now: Optional[float] = None) -> int:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_seconds
        with self._lock:
            dq = self._buckets.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                raise RateLimitExceededError(
                    f"Rate limit exceeded for '{key}' ({self.max_requests} requests per {self.window_seconds}s)."
                )
            dq.append(ts)
            return self.max_requests - len(dq)


_JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_URI_CRED_PATTERN = re.compile(r"(postgres(?:ql)?://[^:\s]+:)([^@\s]+)(@)")
_TOKEN_PARAM_PATTERN = re.compile(r"([?&](?:token|apikey|key|sig|password)=)([^&\s]+)", re.IGNORECASE)
_KEY_VAL_PATTERN = re.compile(
    r"((?:service_role_key|SUPABASE_SERVICE_ROLE_KEY|apikey|authorization|password|secret)\s*[:=]\s*['\"]?)([^\s'\",;]+)",
    re.IGNORECASE,
)


def redact_secrets(value: Any) -> Any:
    """Recursively redact JWTs, service-role keys, signed URL tokens, and DB passwords."""
    if isinstance(value, str):
        out = _JWT_PATTERN.sub("[REDACTED_JWT]", value)
        out = _URI_CRED_PATTERN.sub(r"\1[REDACTED_PASSWORD]\3", out)
        out = _TOKEN_PARAM_PATTERN.sub(r"\1[REDACTED_TOKEN]", out)
        out = _KEY_VAL_PATTERN.sub(r"\1[REDACTED_SECRET]", out)
        return out
    if isinstance(value, dict):
        redacted: Dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).lower()
            if any(tok in key_lower for tok in ("service_role", "password", "secret", "private_key", "apikey")):
                redacted[k] = "[REDACTED_SECRET]"
            else:
                redacted[k] = redact_secrets(v)
        return redacted
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    return value


class SecretRedactingFilter(logging.Filter):
    """Logging filter preventing service-role keys or signed tokens from entering logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(redact_secrets(a) for a in record.args)
            elif isinstance(record.args, dict):
                record.args = redact_secrets(record.args)
        return True


class LocalSessionTokenManager:
    """Issues and verifies HMAC-SHA256 bearer tokens for the local media streaming API."""

    def __init__(self, secret: Optional[str] = None) -> None:
        raw_secret = (secret or os.environ.get("LOCAL_MEDIA_SIGNING_SECRET", "")).strip()
        self._secret: bytes = raw_secret.encode("utf-8") if raw_secret else secrets.token_bytes(32)

    def issue_token(self, ctx: AccessContext, ttl_seconds: int = 300) -> str:
        now = int(time.time())
        payload = {
            "profile_id": ctx.profile_id,
            "site_id": ctx.site_id,
            "role": ctx.role,
            "permissions": sorted(ctx.permissions),
            "mfa_verified": bool(ctx.mfa_verified),
            "iat": now,
            "exp": now + max(1, int(ttl_seconds)),
        }
        body_b64 = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).decode("ascii").rstrip("=")
        sig = hmac.new(self._secret, body_b64.encode("ascii"), hashlib.sha256).digest()
        sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
        return f"{body_b64}.{sig_b64}"

    def verify_token(
        self,
        token: str,
        ip_address: str = "127.0.0.1",
        user_agent: str = "browser",
    ) -> AccessContext:
        if not token or "." not in token:
            raise AuthorizationError("Malformed or missing authentication token.")
        parts = token.strip().split(".")
        if len(parts) != 2:
            raise AuthorizationError("Invalid bearer token structure.")
        body_b64, sig_b64 = parts
        expected_sig = hmac.new(self._secret, body_b64.encode("ascii"), hashlib.sha256).digest()
        expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
        if not hmac.compare_digest(sig_b64, expected_b64):
            raise AuthorizationError("Invalid bearer token signature.")

        padded = body_b64 + "=" * (-len(body_b64) % 4)
        try:
            payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except Exception as exc:
            raise AuthorizationError("Corrupted bearer token payload.") from exc

        exp = int(payload.get("exp") or 0)
        if int(time.time()) > exp:
            raise AuthorizationError("Bearer token has expired.")

        profile_id = str(payload.get("profile_id") or "").strip()
        role = str(payload.get("role") or "").strip()
        if not profile_id or role not in VALID_ROLES:
            raise AuthorizationError("Bearer token lacks valid profile or role.")

        return AccessContext(
            profile_id=profile_id,
            site_id=str(payload.get("site_id") or "").strip(),
            role=role,
            permissions={str(p) for p in (payload.get("permissions") or [])},
            mfa_verified=bool(payload.get("mfa_verified", False)),
            ip_address=ip_address,
            user_agent=user_agent,
            is_authenticated=True,
        )
