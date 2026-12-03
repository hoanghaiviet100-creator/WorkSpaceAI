"""
Redis + RQ queue adapter for asynchronous F2 Study generation jobs.

Lives strictly outside `backend/algorithms/` so deterministic R2 algorithms
remain 100% pure Python stdlib. When `REDIS_URL` is empty (`DisabledStudyQueue`),
F2 routes preserve synchronous execution so CI and local tests without Redis
remain unchanged.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Protocol

from redis import Redis
from redis.exceptions import RedisError
from rq import Queue, Worker
from rq.exceptions import NoSuchJobError
from rq.job import Job

from backend.core.config import settings

logger = logging.getLogger(__name__)

STUDY_QUEUE_NAME = "study"


class StudyQueueUnavailableError(RuntimeError):
    """Raised when Redis/RQ cannot be reached or refuses writes."""


class StudyQueueProtocol(Protocol):
    def is_enabled(self) -> bool: ...
    def is_healthy(self) -> bool: ...
    def health(self) -> dict[str, Any]: ...
    def enqueue_study_job(self, workspace_id: str, job_id: str) -> str: ...


class DisabledStudyQueue:
    """No-op queue used when `REDIS_URL` is empty (sync fallback mode)."""

    def is_enabled(self) -> bool:
        return False

    def is_healthy(self) -> bool:
        return False

    def health(self) -> dict[str, Any]:
        return {
            "mode": "sync_disabled",
            "redis_ok": False,
            "worker_alive": False,
            "active_workers": 0,
            "queued_jobs": 0,
        }

    def enqueue_study_job(self, workspace_id: str, job_id: str) -> str:
        raise StudyQueueUnavailableError("Study queue is disabled because REDIS_URL is empty.")


def build_redis_connection(redis_url: str) -> Redis:
    """Creates a Redis client with short socket timeouts suitable for health/enqueue checks."""
    return Redis.from_url(
        redis_url,
        socket_connect_timeout=2.0,
        socket_timeout=5.0,
    )


def build_worker_redis_connection(redis_url: str) -> Redis:
    """Creates a Redis client without a short read timeout for long-lived RQ BLPOP loops."""
    return Redis.from_url(
        redis_url,
        socket_connect_timeout=5.0,
        socket_timeout=None,
        socket_keepalive=True,
    )


class RQStudyQueue:
    """RQ-backed queue targeting an internal `noeviction` Redis instance."""

    def __init__(
        self,
        redis_url: str,
        *,
        queue_name: str = STUDY_QUEUE_NAME,
        job_timeout_seconds: int | None = None,
    ) -> None:
        self.redis_url = redis_url.strip()
        self.queue_name = queue_name
        self.job_timeout_seconds = int(
            job_timeout_seconds if job_timeout_seconds is not None else settings.rq_job_timeout_seconds
        )

    def is_enabled(self) -> bool:
        return bool(self.redis_url)

    def _connection(self) -> Redis:
        if not self.redis_url:
            raise StudyQueueUnavailableError("REDIS_URL is not configured.")
        return build_redis_connection(self.redis_url)

    def is_healthy(self) -> bool:
        try:
            conn = self._connection()
            return bool(conn.ping())
        except (RedisError, OSError):
            return False

    def health(self) -> dict[str, Any]:
        if not self.redis_url:
            return DisabledStudyQueue().health()
        try:
            conn = self._connection()
            if not conn.ping():
                return {
                    "mode": "rq_redis",
                    "redis_ok": False,
                    "worker_alive": False,
                    "active_workers": 0,
                    "queued_jobs": 0,
                }
            q = Queue(self.queue_name, connection=conn)
            workers = [
                w for w in Worker.all(connection=conn)
                if self.queue_name in w.queue_names()
            ]
            active_workers = len(workers)
            return {
                "mode": "rq_redis",
                "redis_ok": True,
                "worker_alive": active_workers > 0,
                "active_workers": active_workers,
                "queued_jobs": len(q),
            }
        except (RedisError, OSError) as exc:
            logger.warning("Study Redis health check failed: %s", exc)
            return {
                "mode": "rq_redis",
                "redis_ok": False,
                "worker_alive": False,
                "active_workers": 0,
                "queued_jobs": 0,
            }

    def enqueue_study_job(self, workspace_id: str, job_id: str) -> str:
        """
        Idempotently enqueues a Study job onto RQ.

        Uses deterministic `rq_job_id` while the job is already queued/started/deferred/scheduled
        so repeated reconciler sweeps do not push duplicate work into Redis. If an older
        attempt ended in `failed`/`stopped`/`canceled`/`finished` while SQLite reclaimed the
        job to `PENDING`, the stale RQ job record is cleared before re-enqueueing.
        """
        rq_job_id = re.sub(r"[^A-Za-z0-9_-]", "_", f"study_{workspace_id}_{job_id}")
        try:
            conn = self._connection()
            try:
                existing = Job.fetch(rq_job_id, connection=conn)
            except NoSuchJobError:
                existing = None

            if existing is not None:
                status = str(existing.get_status(refresh=True) or "")
                if status in ("created", "queued", "started", "deferred", "scheduled"):
                    return rq_job_id
                existing.delete(remove_from_queue=True)

            q = Queue(self.queue_name, connection=conn)
            q.enqueue(
                "backend.providers.study_queue.execute_study_job_task",
                workspace_id,
                job_id,
                job_id=rq_job_id,
                job_timeout=self.job_timeout_seconds,
                result_ttl=300,
                failure_ttl=3600,
            )
            return rq_job_id
        except (RedisError, OSError) as exc:
            raise StudyQueueUnavailableError(
                f"Failed to enqueue study job {job_id}: {exc}"
            ) from exc


def get_default_study_queue() -> StudyQueueProtocol:
    """Returns RQStudyQueue when `REDIS_URL` is configured, else DisabledStudyQueue."""
    if settings.redis_url and settings.redis_url.strip():
        return RQStudyQueue(
            settings.redis_url,
            job_timeout_seconds=settings.rq_job_timeout_seconds,
        )
    return DisabledStudyQueue()


def execute_study_job_task(workspace_id: str, job_id: str) -> None:
    """RQ worker entrypoint delegating to `f2_study_job_service.execute_study_job`."""
    from backend.services.f2_study_job_service import execute_study_job

    execute_study_job(workspace_id, job_id)
