from __future__ import annotations

import logging
import signal
import time

from .config import get_settings
from .control_plane_repository import claim_next_sync_job
from .control_plane_sync import process_sync_job
from .database import close_pool
from .monitoring import process_job
from .repositories import claim_next_job, touch_heartbeat

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)
_stopping = False


def _stop(signum, _frame) -> None:
    global _stopping
    logger.info("Stopping SupCloud worker after signal %s", signum)
    _stopping = True


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    settings = get_settings()
    logger.info("SupCloud control-plane worker started")
    last_heartbeat = 0.0
    try:
        while not _stopping:
            now = time.monotonic()
            if now - last_heartbeat >= 20:
                try:
                    touch_heartbeat(
                        "worker",
                        "ok",
                        {"poll_seconds": settings.worker_poll_seconds, "capabilities": ["monitoring", "account_sync", "inventory"]},
                    )
                except Exception:
                    logger.exception("Failed to update worker heartbeat")
                last_heartbeat = now

            sync_job = claim_next_sync_job()
            if sync_job:
                logger.info(
                    "Processing sync job id=%s type=%s connection=%s account=%s attempt=%s/%s",
                    sync_job["id"], sync_job["job_type"], sync_job.get("connection_id"), sync_job.get("account_id"),
                    sync_job["attempt_count"], sync_job["max_attempts"],
                )
                process_sync_job(sync_job)
                continue

            job = claim_next_job()
            if not job:
                time.sleep(settings.worker_poll_seconds)
                continue
            logger.info(
                "Processing monitoring job id=%s type=%s account=%s attempt=%s/%s",
                job["id"], job.get("job_type"), job["account_id"], job["attempt_count"], job["max_attempts"],
            )
            process_job(job)
    finally:
        close_pool()
        logger.info("SupCloud worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
