"""Continuous durable clone worker for Vercel Daemons.

The HTTP application and this process intentionally share the same image and
Supabase journal, but not in-memory queue state. The web function enqueues
clone rows; this process claims them atomically and executes those rows until
it is stopped. Daemons have no inbound HTTP traffic, so no Uvicorn server is
needed.
"""
from __future__ import annotations

import logging
import signal
import threading
import uuid

from app.config import settings
from app.inference.model_manager import ModelManager
from app.services.file_store import FileStore
from app.services.supabase_job_store import from_settings
from app.services.synthesis import SynthesisService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("freevoice.worker")

_STOP = threading.Event()


def _wait_for_storage(repository) -> bool:
    """Wait until the journal is reachable without exiting the daemon."""
    while not _STOP.is_set():
        try:
            repository.ping()
            logger.info("Durable clone storage is ready")
            return True
        except Exception as exc:
            logger.error("Durable clone storage is not ready: %s", type(exc).__name__)
            if _STOP.wait(5.0):
                return False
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
        # ModelManager.start() starts a fresh thread after a failed loader has
        # exited. Do not merely clear its ready event: that would leave the
        # failed state in place and prevent every subsequent retry.
        manager.start()
        if manager.wait_ready(timeout=1.0):
            logger.info("MOSS runtime is ready")
            return True
        if _STOP.wait(5.0):
            return False
    return False


def _request_stop(_signum, _frame) -> None:
    logger.info("Worker shutdown requested")
    _STOP.set()


class _WorkerHeartbeat:
    """Report process liveness and actual model readiness to the web API."""

    def __init__(self, repository, worker_id: str, manager: ModelManager) -> None:
        self.repository = repository
        self.worker_id = worker_id
        self.manager = manager
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="freevoice-worker-heartbeat",
            daemon=True,
        )

    def report(
        self,
        *,
        state: str | None = None,
        model_ready: bool | None = None,
    ) -> None:
        snapshot = self.manager.snapshot()
        self.repository.worker_heartbeat(
            self.worker_id,
            state=state or str(snapshot.get("state") or "unknown"),
            model_ready=bool(snapshot.get("ready")) if model_ready is None else model_ready,
            error=None if state == "stopped" else snapshot.get("error"),
        )

    def _run(self) -> None:
        while not self._stop.wait(5.0):
            try:
                self.report()
            except Exception as exc:
                # A temporary Supabase outage must not kill the inference
                # process. The API will simply stop considering it ready.
                logger.error("Worker heartbeat failed: %s", type(exc).__name__)

    def start(self) -> None:
        try:
            self.report()
        except Exception as exc:
            logger.error("Initial worker heartbeat failed: %s", type(exc).__name__)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)
        try:
            self.report(state="stopped", model_ready=False)
        except Exception as exc:
            logger.error("Final worker heartbeat failed: %s", type(exc).__name__)


def main() -> None:
    repository = from_settings(settings)
    if repository is None:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for the clone worker")

    worker_id = uuid.uuid4().hex
    manager = ModelManager()
    store = FileStore(settings.tmp_dir, settings.job_ttl_seconds, settings.cleanup_interval_seconds)
    # Override the web setting explicitly. The worker must always consume the
    # durable clone queue, even when the project enables external workers for
    # its HTTP deployment.
    synthesis = SynthesisService(
        manager,
        store,
        job_store=repository,
        external_clone_worker=False,
    )
    heartbeat = _WorkerHeartbeat(repository, worker_id, manager)
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    logger.info("FreeVoice clone worker starting")
    store.start()
    heartbeat_started = False
    try:
        if not _wait_for_storage(repository):
            return
        synthesis.storage_available = True
        heartbeat.start()
        heartbeat_started = True
        if not _wait_for_model(manager):
            return
        try:
            heartbeat.report()
        except Exception as exc:
            logger.error("Ready worker heartbeat failed: %s", type(exc).__name__)
        logger.info("FreeVoice clone worker is consuming durable jobs")
        while not _STOP.is_set():
            try:
                job = repository.claim_next(
                    worker_id,
                    settings.clone_claim_lease_seconds,
                )
            except Exception as exc:
                logger.error("Could not claim a durable clone job: %s", type(exc).__name__)
                _STOP.wait(5.0)
                continue
            if job is None:
                _STOP.wait(1.0)
                continue
            logger.info("Claimed durable clone job %s", job.job_id)
            try:
                synthesis.run_claimed(job)
            except Exception:
                # Do not mark a row failed without owning its claim. Its lease
                # will expire and a replacement daemon can recover it.
                logger.exception("Claimed clone job %s failed outside synthesis", job.job_id)
    finally:
        # Finish the active inference attempt, but leave queued rows durable
        # for the replacement daemon instead of cancelling them locally.
        if heartbeat_started:
            heartbeat.stop()
        synthesis.stop(graceful=True)
        store.stop()
        manager.close()
        logger.info("FreeVoice clone worker stopped")


if __name__ == "__main__":
    main()
