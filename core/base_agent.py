"""Base execution wrapper enforcing emergency stop, agent toggles, locks, and audit logs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict

from core.config_loader import REPO_ROOT, load_business_config
from core.controls import ExecutionLock, LockAcquisitionError, is_agent_enabled, is_emergency_stop_active
from core.logger import AgentExecutionLogger


class BaseBusinessAgent:
    """Common safety & audit lifecycle for independent department agents."""

    agent_name: str = "base_agent"

    def __init__(
        self,
        db,
        config: Dict[str, Any] | None = None,
        base_dir: Path | str | None = None,
    ) -> None:
        self.db = db
        self.base_dir = Path(base_dir) if base_dir else REPO_ROOT
        self.config = config if config is not None else load_business_config(self.base_dir)
        self.audit = AgentExecutionLogger(db)

    def execute_guarded(
        self,
        job_name: str,
        action: Callable[..., Dict[str, Any]],
        *args,
        **kwargs,
    ) -> Dict[str, Any]:
        """Run a department job guarded by emergency stop, toggle, lock, and execution logs."""
        dry_run = bool(kwargs.get("dry_run", False))
        stopped, stop_reason = is_emergency_stop_active(self.config, self.base_dir)
        if stopped:
            if not dry_run:
                handle = self.audit.start(self.agent_name, job_name, {"blocked": True})
                self.audit.finish(
                    handle,
                    self.agent_name,
                    job_name,
                    status="blocked_emergency_stop",
                    summary=stop_reason,
                    items_processed=0,
                )
            return {
                "agent": self.agent_name,
                "job": job_name,
                "status": "blocked_emergency_stop",
                "reason": stop_reason,
                "items_processed": 0,
                "dry_run": dry_run,
            }

        if not is_agent_enabled(self.agent_name, self.config):
            if not dry_run:
                handle = self.audit.start(self.agent_name, job_name, {"disabled": True})
                self.audit.finish(
                    handle,
                    self.agent_name,
                    job_name,
                    status="skipped_disabled",
                    summary=f"Agent '{self.agent_name}' is disabled.",
                    items_processed=0,
                )
            return {
                "agent": self.agent_name,
                "job": job_name,
                "status": "skipped_disabled",
                "reason": f"Agent '{self.agent_name}' is disabled",
                "items_processed": 0,
                "dry_run": dry_run,
            }

        lock_cfg = self.config.get("locks", {})
        lock_dir_cfg = lock_cfg.get("lock_dir", "data/locks")
        lock_dir = Path(lock_dir_cfg)
        if not lock_dir.is_absolute():
            lock_dir = self.base_dir / lock_dir
        ttl_seconds = int(lock_cfg.get("lock_ttl_seconds", 3600))

        handle = None if dry_run else self.audit.start(self.agent_name, job_name)
        try:
            with ExecutionLock(f"{self.agent_name}_{job_name}", lock_dir=lock_dir, ttl_seconds=ttl_seconds):
                result = action(*args, **kwargs) or {}
                items = int(result.get("items_processed", 0))
                summary = str(result.get("summary", "Completed"))
                if handle is not None:
                    self.audit.finish(
                        handle,
                        self.agent_name,
                        job_name,
                        status="completed",
                        summary=summary,
                        items_processed=items,
                        metadata=result,
                    )
                return {
                    "agent": self.agent_name,
                    "job": job_name,
                    "status": "completed",
                    "dry_run": dry_run,
                    **result,
                }
        except LockAcquisitionError as exc:
            if handle is not None:
                self.audit.finish(
                    handle,
                    self.agent_name,
                    job_name,
                    status="skipped_locked",
                    summary=str(exc),
                    error_message=str(exc),
                )
            return {
                "agent": self.agent_name,
                "job": job_name,
                "status": "skipped_locked",
                "reason": str(exc),
                "items_processed": 0,
                "dry_run": dry_run,
            }
        except Exception as exc:
            if handle is not None:
                self.audit.finish(
                    handle,
                    self.agent_name,
                    job_name,
                    status="failed",
                    summary=str(exc),
                    error_message=str(exc),
                )
            raise
                handle,
                self.agent_name,
                job_name,
                status="failed",
                summary=f"Failed: {exc}",
                error_message=str(exc),
            )
            raise
