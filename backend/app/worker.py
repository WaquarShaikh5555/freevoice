"""Continuous durable clone worker for Vercel Daemons.

The HTTP application and this process intentionally share the same image and
Supabase journal, but not in-memory queue state.  The web function enqueues
clone rows; this process loads MOSS once and executes those rows until it is
stopped.  Daemons have no inbound HTTP traffic, so no Uvicorn server is needed.
"""
from __future__ import annotations

import logging
import signal
import threading
import time

from app.config import settings
from app.inference.model_manager import ModelManager
from app.services.file_store import FileStore
from app.services.supabase_job_store import from_settings
from app.services.synthesis import SynthesisService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("freevoice.worker")


def _wait_for_storage(repository) -> bool:
    """Wait until the journal is reachable without exiting the daemon."""
    while True:
        try:
            repository.ping()
            logger.info("Durable clone storage is ready")
            return True
        except Exception as exc:
            logger.error("Durable clone storage is not ready: %s", type(exc).__name__)
            if _STOP.wait(5.0):
                return False


def _wait_for_model(manager: ModelManager) -> bool:
    """Load once, retrying transient asset/network failures in place."""
    while not _STOP.is_set():
        snapshot = manager.snapshot()
        if snapshot.get("ready"):
            logger.info("MOSS runtime is ready")
            return True
        if snapshot.get("state") == "failed":
            logger.error("MOSS model load failed; retrying: %s", snapshot.get("error"))
            manager.close()
            if _STOP.wait(5.0):
                return False
            continue
        manager.start()
        if manager.wait_ready(timeout=1.0):
            logger.info("MOSS runtime is ready")
            return True
    return False


_STOP = threading.Event()


def _request_stop(_signum, _frame) -> None:
    logger.info("Worker shutdown requested")
    _STOP.set()


def main() -> None:
    repository = from_settings(settings)
    if repository is None:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for the clone worker")

    manager = ModelManager()
    store = FileStore(settings.tmp_dir, settings.job_ttl_seconds, settings.cleanup_interval_seconds)
    # Override the web setting explicitly.  The worker must always consume the
    # durable clone queue, even when the project enables external workers for
    # its HTTP deployment.
    synthesis = SynthesisService(
        manager,
        store,
        job_store=repository,
        external_clone_worker=False,
    )
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    logger.info("FreeVoice clone worker starting")
    store.start()
    try:
        if not _wait_for_storage(repository):
            return
        if not _wait_for_model(manager):
            return
        synthesis.start()
        logger.info("FreeVoice clone worker is consuming durable jobs")
        while not _STOP.wait(1.0):
            pass
    finally:
        # Finish the active inference attempt, but leave queued rows durable
        # for the replacement daemon instead of cancelling them locally.
        synthesis.stop(graceful=True)
        store.stop()
        manager.close()
        logger.info("FreeVoice clone worker stopped")


if __name__ == "__main__":
    main()
