"""
RQ worker entrypoint for asynchronous F2 Study jobs.

Run in production/staging via:
    python -m backend.workers.study_worker
"""

from __future__ import annotations

import logging
import os
import sys

from rq import SimpleWorker, Worker

from backend.core.config import settings
from backend.providers.study_queue import (
    STUDY_QUEUE_NAME,
    build_worker_redis_connection,
    get_default_study_queue,
)
from backend.services.f2_study_job_service import reconcile_study_jobs

logger = logging.getLogger(__name__)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    if not settings.redis_url or not settings.redis_url.strip():
        logger.error("REDIS_URL is empty; study_worker cannot start without Redis.")
        return 1

    queue_adapter = get_default_study_queue()
    summary = reconcile_study_jobs(queue=queue_adapter)
    logger.info("Study worker boot reconcile summary: %s", summary)

    conn = build_worker_redis_connection(settings.redis_url.strip())
    worker_cls = SimpleWorker if os.name == "nt" else Worker
    worker = worker_cls([STUDY_QUEUE_NAME], connection=conn)
    logger.info(
        "Starting %s listening on queue=%r (rq_job_timeout=%ss, lease=%ss, ollama_timeout=%ss)",
        worker_cls.__name__,
        STUDY_QUEUE_NAME,
        settings.rq_job_timeout_seconds,
        settings.study_job_lease_seconds,
        settings.ollama_study_timeout_seconds,
    )
    worker.work(with_scheduler=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
