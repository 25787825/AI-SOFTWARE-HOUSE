"""Structured execution logger for all AI Software House agents."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict


def get_logger(name: str = "ai_software_house") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter("[%(asctime)s] [%(levelname)s] %(name)s: %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


class AgentExecutionLogger:
    """Tracks every agent run in agent_execution_logs and standard logs."""

    def __init__(self, db) -> None:
        self.db = db
        self.logger = get_logger("agent_audit")

    def start(self, agent_name: str, job_name: str, metadata: Dict[str, Any] | None = None) -> TupleStart:
        log_id = self.db.start_agent_log(agent_name=agent_name, job_name=job_name, metadata=metadata or {})
        self.logger.info("START agent=%s job=%s log_id=%s", agent_name, job_name, log_id)
        return TupleStart(log_id=log_id, started_monotonic=time.monotonic())

    def finish(
        self,
        handle: "TupleStart",
        agent_name: str,
        job_name: str,
        status: str,
        summary: str = "",
        items_processed: int = 0,
        error_message: str = "",
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        duration_ms = int((time.monotonic() - handle.started_monotonic) * 1000)
        self.db.finish_agent_log(
            log_id=handle.log_id,
            status=status,
            summary=summary,
            items_processed=items_processed,
            duration_ms=duration_ms,
            error_message=error_message,
            metadata=metadata or {},
        )
        self.logger.info(
            "END agent=%s job=%s status=%s items=%s duration_ms=%s",
            agent_name,
            job_name,
            status,
            items_processed,
            duration_ms,
        )


class TupleStart:
    def __init__(self, log_id: int, started_monotonic: float) -> None:
        self.log_id = log_id
        self.started_monotonic = started_monotonic
