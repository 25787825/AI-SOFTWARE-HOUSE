"""Supabase Storage HTTPS client and faithful in-memory test double for private buckets."""

from __future__ import annotations

import hmac
import hashlib
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from hybrid_storage.security import AuthorizationError, ValidationError, redact_secrets


DEFAULT_SIGNED_URL_TTL = 120


@dataclass(frozen=True)
class SignedUrlResult:
    """Short-lived signed URL metadata."""

    url: str
    bucket: str
    object_path: str
    expires_in: int
    expires_at: float


class SupabaseStorageClient:
    """Outbound-HTTPS-only client for private Supabase Storage buckets."""

    def __init__(
        self,
        supabase_url: Optional[str] = None,
        service_role_key: Optional[str] = None,
        timeout_seconds: int = 30,
    ) -> None:
        raw_url = (supabase_url or os.environ.get("SUPABASE_URL", "")).strip().rstrip("/")
        if raw_url and not (
            raw_url.startswith("https://")
            or raw_url.startswith("http://localhost")
            or raw_url.startswith("http://127.0.0.1")
        ):
            raise ValidationError("SUPABASE_URL must use HTTPS (or localhost for local Supabase CLI).")
        self.supabase_url = raw_url
        self._service_role_key = (
            service_role_key if service_role_key is not None else os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
        ).strip()
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        return bool(self.supabase_url and self._service_role_key)

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        if not self.is_configured():
            raise RuntimeError("Supabase Storage client is missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY.")
        headers = {
            "Authorization": f"Bearer {self._service_role_key}",
            "apikey": self._service_role_key,
        }
        if extra:
            headers.update(extra)
        return headers

    def upload_object(
        self,
        bucket: str,
        object_path: str,
        data: bytes,
        content_type: str,
        upsert: bool = False,
    ) -> Dict[str, Any]:
        encoded_path = "/".join(urllib.parse.quote(seg, safe="") for seg in object_path.split("/"))
        url = f"{self.supabase_url}/storage/v1/object/{bucket}/{encoded_path}"
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers=self._headers(
                {
                    "Content-Type": content_type,
                    "x-upsert": "true" if upsert else "false",
                }
            ),
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                return {"bucket": bucket, "path": object_path, "status": resp.status}
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Supabase upload failed ({exc.code}): {redact_secrets(exc.reason)}") from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f"Supabase upload network error: {redact_secrets(str(exc.reason))}") from exc

    def create_signed_download_url(
        self,
        bucket: str,
        object_path: str,
        expires_in: int = DEFAULT_SIGNED_URL_TTL,
        transform: Optional[Dict[str, Any]] = None,
    ) -> SignedUrlResult:
        import json

        ttl = max(15, min(int(expires_in), 900))
        encoded_path = "/".join(urllib.parse.quote(seg, safe="") for seg in object_path.split("/"))
        url = f"{self.supabase_url}/storage/v1/object/sign/{bucket}/{encoded_path}"
        body_obj: Dict[str, Any] = {"expiresIn": ttl}
        if transform:
            body_obj["transform"] = transform
        req = urllib.request.Request(
            url,
            data=json.dumps(body_obj).encode("utf-8"),
            method="POST",
            headers=self._headers({"Content-Type": "application/json"}),
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Signed URL creation failed ({exc.code}): {redact_secrets(exc.reason)}") from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f"Signed URL network error: {redact_secrets(str(exc.reason))}") from exc

        signed_rel = payload.get("signedURL") or payload.get("signedUrl") or ""
        if signed_rel.startswith("http"):
            full_url = signed_rel
        else:
            prefix = "/storage/v1" if not signed_rel.startswith("/storage/v1") else ""
            full_url = f"{self.supabase_url}{prefix}{signed_rel}"
        return SignedUrlResult(
            url=full_url,
            bucket=bucket,
            object_path=object_path,
            expires_in=ttl,
            expires_at=time.time() + ttl,
        )

    def download_from_signed_url(self, signed_url: str) -> bytes:
        if not (
            signed_url.startswith("https://")
            or signed_url.startswith("http://localhost")
            or signed_url.startswith("http://127.0.0.1")
        ):
            raise ValidationError("Signed download URL must use HTTPS.")
        req = urllib.request.Request(signed_url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Signed download failed ({exc.code}): {redact_secrets(exc.reason)}") from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f"Signed download network error: {redact_secrets(str(exc.reason))}") from exc


class InMemorySupabaseStorage:
    """Deterministic private-bucket Supabase Storage implementation for offline testing."""

    def __init__(self, base_url: str = "https://mock-project.supabase.co") -> None:
        self.base_url = base_url.rstrip("/")
        self._signing_secret = b"inmemory-test-signing-secret"
        self._buckets: Dict[str, Dict[str, Tuple[bytes, str]]] = {
            "media-staging": {},
            "media-delivery": {},
        }
        self.offline: bool = False
        self.corrupt_next_download: bool = False
        self.download_count: int = 0

    def is_configured(self) -> bool:
        return True

    def _check_online(self) -> None:
        if self.offline:
            raise ConnectionError("Simulated offline state: unable to reach Supabase Storage over HTTPS.")

    def upload_object(
        self,
        bucket: str,
        object_path: str,
        data: bytes,
        content_type: str,
        upsert: bool = False,
    ) -> Dict[str, Any]:
        self._check_online()
        store = self._buckets.setdefault(bucket, {})
        if object_path in store and not upsert:
            raise FileExistsError(f"Object already exists in private bucket '{bucket}/{object_path}'.")
        store[object_path] = (bytes(data), content_type)
        return {"bucket": bucket, "path": object_path, "status": 200}

    def object_exists(self, bucket: str, object_path: str) -> bool:
        return object_path in self._buckets.get(bucket, {})

    def _sign_token(self, bucket: str, object_path: str, exp: int, transform_tag: str = "") -> str:
        msg = f"{bucket}:{object_path}:{exp}:{transform_tag}".encode("utf-8")
        return hmac.new(self._signing_secret, msg, hashlib.sha256).hexdigest()

    def create_signed_download_url(
        self,
        bucket: str,
        object_path: str,
        expires_in: int = DEFAULT_SIGNED_URL_TTL,
        transform: Optional[Dict[str, Any]] = None,
    ) -> SignedUrlResult:
        self._check_online()
        if not self.object_exists(bucket, object_path):
            raise FileNotFoundError(f"Object '{bucket}/{object_path}' does not exist.")
        ttl = max(1, min(int(expires_in), 900))
        exp = int(time.time()) + ttl
        transform_tag = ""
        query_extra = ""
        if transform:
            w = transform.get("width", "")
            q = transform.get("quality", "")
            transform_tag = f"w={w}&q={q}"
            query_extra = f"&width={w}&quality={q}"
        sig = self._sign_token(bucket, object_path, exp, transform_tag)
        encoded = urllib.parse.quote(object_path, safe="/")
        url = (
            f"{self.base_url}/storage/v1/object/sign/{bucket}/{encoded}"
            f"?token={sig}&exp={exp}{query_extra}"
        )
        return SignedUrlResult(
            url=url,
            bucket=bucket,
            object_path=object_path,
            expires_in=ttl,
            expires_at=float(exp),
        )

    def download_from_signed_url(self, signed_url: str) -> bytes:
        self._check_online()
        parsed = urllib.parse.urlparse(signed_url)
        if parsed.scheme != "https":
            raise ValidationError("Signed URL must use HTTPS.")
        prefix = "/storage/v1/object/sign/"
        if not parsed.path.startswith(prefix):
            raise AuthorizationError("Invalid signed URL path.")
        rest = parsed.path[len(prefix) :]
        bucket, _, raw_obj_path = rest.partition("/")
        object_path = urllib.parse.unquote(raw_obj_path)
        qs = urllib.parse.parse_qs(parsed.query)
        token = (qs.get("token") or [""])[0]
        exp_str = (qs.get("exp") or ["0"])[0]
        exp = int(exp_str)
        if int(time.time()) > exp:
            raise AuthorizationError("Signed URL has expired.")

        w = (qs.get("width") or [""])[0]
        q = (qs.get("quality") or [""])[0]
        transform_tag = f"w={w}&q={q}" if (w or q) else ""
        expected_sig = self._sign_token(bucket, object_path, exp, transform_tag)
        if not hmac.compare_digest(token, expected_sig):
            raise AuthorizationError("Invalid signed URL signature.")

        entry = self._buckets.get(bucket, {}).get(object_path)
        if not entry:
            raise FileNotFoundError(f"Object not found: '{bucket}/{object_path}'.")
        self.download_count += 1
        data = entry[0]
        if self.corrupt_next_download:
            self.corrupt_next_download = False
            return data + b"CORRUPTED"
        return data
