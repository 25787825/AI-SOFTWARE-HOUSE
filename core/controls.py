"""Safety controls: emergency stop switch, agent toggles, and atomic execution locks."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Tuple

from core.config_loader import REPO_ROOT, parse_bool_env


class LockAcquisitionError(RuntimeError):
    """Raised when a duplicate job attempts to run while an active lock is held."""


def get_emergency_stop_path(base_dir: Path | str | None = None) -> Path:
    root = Path(base_dir) if base_dir else REPO_ROOT
    return root / "data" / "EMERGENCY_STOP"


def set_emergency_stop_file(
    enabled: bool,
    reason: str = "Triggered by owner",
    base_dir: Path | str | None = None,
) -> Path:
    """Create or remove the persistent emergency stop sentinel file."""
    sentinel = get_emergency_stop_path(base_dir)
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    if enabled:
        payload = {
            "enabled": True,
            "reason": reason,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        sentinel.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    else:
        if sentinel.exists():
            sentinel.unlink()
    return sentinel


def is_emergency_stop_active(
    config: Dict[str, Any] | None = None,
    base_dir: Path | str | None = None,
) -> Tuple[bool, str]:
    """Check env var, sentinel file, and config flag for emergency stop."""
    env_flag = parse_bool_env("EMERGENCY_STOP")
    if env_flag is True:
        return True, "EMERGENCY_STOP environment variable is enabled"

    sentinel = get_emergency_stop_path(base_dir)
    if sentinel.is_file():
        return True, f"Emergency stop sentinel file exists at {sentinel}"

    if config and bool(config.get("emergency_stop", False)):
        return True, "emergency_stop is enabled in business_config.json"

    return False, "Normal operation"


def is_agent_enabled(agent_name: str, config: Dict[str, Any] | None = None) -> bool:
    """Check whether an independent agent is enabled (env overrides config)."""
    env_override = parse_bool_env(f"AGENT_{agent_name.upper()}_ENABLED")
    if env_override is not None:
        return env_override
    if config:
        agent_cfg = config.get("agents", {}).get(agent_name, {})
        if "enabled" in agent_cfg:
            return bool(agent_cfg["enabled"])
    return True


class ExecutionLock:
    """File-based atomic execution lock preventing duplicate concurrent runs."""

    def __init__(
        self,
        lock_name: str,
        lock_dir: Path | str | None = None,
        ttl_seconds: int = 3600,
    ) -> None:
        safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in lock_name)
        base_lock_dir = Path(lock_dir) if lock_dir else (REPO_ROOT / "data" / "locks")
        base_lock_dir.mkdir(parents=True, exist_ok=True)
        self.lock_name = safe_name
        self.lock_path = base_lock_dir / f"{safe_name}.lock"
        self.ttl_seconds = max(1, int(ttl_seconds))
        self._acquired = False

    def acquire(self) -> None:
        now = time.time()
        if self.lock_path.exists():
            try:
                stat = self.lock_path.stat()
                age = now - stat.st_mtime
                if age > self.ttl_seconds:
                    self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

        metadata = json.dumps(
            {
                "lock_name": self.lock_name,
                "pid": os.getpid(),
                "acquired_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        try:
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, metadata.encode("utf-8"))
            finally:
                os.close(fd)
            self._acquired = True
        except FileExistsError as exc:
            raise LockAcquisitionError(
                f"Job '{self.lock_name}' is already locked ({self.lock_path})."
            ) from exc

    def release(self) -> None:
        if self._acquired:
            try:
                self.lock_path.unlink(missing_ok=True)
            finally:
                self._acquired = False

    def __enter__(self) -> "ExecutionLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()
