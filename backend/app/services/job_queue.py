"""Bounded single-worker job queue with bounded in-memory retention.

Free-tier CPU hosts cannot run concurrent inference safely. This module
serializes all generation work through one worker thread and enforces a
bounded active queue plus per-IP active-job caps.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional, Protocol

logger = logging.getLogger("freevoice.queue")


class JobStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class Job:
    job_id: str
    mode: str  # "tts" or "clone"
    client_ip: str
    created_at: float
    language: Optional[str] = None
    voice: Optional[str] = None
    status: JobStatus = JobStatus.QUEUED
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    audio_path: Optional[str] = None
    duration_seconds: Optional[float] = None
    sample_rate: Optional[int] = None
    work: Optional[Callable[[], dict]] = field(default=None, repr=False)
    cleanup: Optional[Callable[[], None]] = field(default=None, repr=False)
    # Optional client-supplied idempotency identity. It is scoped by client IP
    # and mode by the queue, and is never exposed in public job payloads.
    idempotency_key: Optional[str] = field(default=None, repr=False)
    request_fingerprint: Optional[str] = field(default=None, repr=False)

    # Internal durable-clone data. These fields are never included in public
    # payloads. A restored job gets its executable work callback from the
    # synthesis service; the repository only reconstructs the request data.
    request: Optional[dict[str, Any]] = field(default=None, repr=False)
    reference_audio: Optional[bytes] = field(default=None, repr=False)
    audio_data: Optional[bytes] = field(default=None, repr=False)
    audio_bytes: Optional[int] = None
    _last_persist_at: float = field(default=0.0, repr=False)
    # A recovered job gets a fresh queue-wait window without changing its
    # original creation timestamp. This is intentionally not a public field.
    queue_wait_started_at: Optional[float] = field(default=None, repr=False)
    # Continuous durable workers claim rows with a lease. These values are
    # internal coordination metadata and are never exposed in job payloads.
    claim_token: Optional[str] = field(default=None, repr=False)
    claim_expires_at: Optional[float] = field(default=None, repr=False)
    claim_lease_seconds: int = field(default=300, repr=False)
    _claims_reset: bool = field(default=False, repr=False)
    _claim_lock: Any = field(default_factory=threading.Lock, repr=False)

    # Progress is metadata, not a second source of job status. The worker and
    # HTTP threads can read it while inference is running on the worker.
    progress_stage: str = "queued"
    progress_message: str = "Waiting for the CPU worker."
    progress_percent: Optional[float] = 0.0
    current_chunk: Optional[int] = None
    total_chunks: Optional[int] = None
    completed_chunks: Optional[int] = None
    _progress_lock: Any = field(default_factory=threading.Lock, repr=False)

    def update_progress(self, update: dict[str, object]) -> None:
        """Apply a partial, runtime-supplied progress update safely."""
        fields = {
            "stage": "progress_stage",
            "message": "progress_message",
            "percent": "progress_percent",
            "current_chunk": "current_chunk",
            "total_chunks": "total_chunks",
            "completed_chunks": "completed_chunks",
        }
        with self._progress_lock:
            for key, value in update.items():
                attribute = fields.get(key)
                if attribute is not None:
                    setattr(self, attribute, value)

    def progress_payload(self) -> dict[str, object]:
        with self._progress_lock:
            return {
                "stage": self.progress_stage,
                "message": self.progress_message,
                "percent": self.progress_percent,
                "current_chunk": self.current_chunk,
                "total_chunks": self.total_chunks,
                "completed_chunks": self.completed_chunks,
            }


class JobPersistence(Protocol):
    """Optional durable repository used only for clone jobs."""

    def create(self, job: Job) -> Optional[Job]: ...
    def update(self, job: Job) -> None: ...
    def get(self, job_id: str) -> Optional[Job]: ...
    def find_idempotent(self, client_ip: str, key: str) -> Optional[Job]: ...
    def list_active(self) -> list[Job]: ...
    def audio(self, job_id: str) -> Optional[bytes]: ...
    def prune(self, cutoff: float) -> None: ...


class JobQueue:
    def __init__(
        self,
        *,
        max_queue: int,
        max_active_per_ip: int,
        worker_fn: Callable[[Job], None],
        retention_seconds: int = 3600,
        max_queue_wait_seconds: int = 300,
        persistence: Optional[JobPersistence] = None,
        job_loader: Optional[Callable[[Job], None]] = None,
        external_modes: Optional[set[str]] = None,
    ) -> None:
        self._max_queue = max_queue
        self._max_active_per_ip = max_active_per_ip
        self._worker_fn = worker_fn
        self._retention_seconds = retention_seconds
        self._max_queue_wait_seconds = max_queue_wait_seconds
        self._persistence = persistence
        self._job_loader = job_loader
        # Modes handled by a separate continuous worker must not be restored,
        # expired, or executed by a request-scoped web process.
        self._external_modes = set(external_modes or ())
        self._last_store_prune = 0.0
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._lock = threading.Condition()
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="freevoice-worker", daemon=True)

    def _external(self, job: Job) -> bool:
        return job.mode in self._external_modes

    def start(self) -> None:
        if self._persistence is not None:
            try:
                active_jobs = self._persistence.list_active()
            except Exception:
                # Model/API availability must not be hidden by a storage
                # outage. Clone submission checks storage separately and will
                # refuse to accept a job that cannot be recovered.
                logger.exception("Could not list durable clone jobs")
                active_jobs = []
            for job in active_jobs:
                if self._external(job):
                    # The daemon owns this row. In particular, do not reset
                    # started_at or write a queued recovery state on every
                    # status poll from a fresh web container.
                    continue
                try:
                    self.restore(job)
                except Exception:
                    logger.exception("Could not restore durable clone job %s", job.job_id)
        self._thread.start()

    def persist(self, job: Job, *, force: bool = False) -> None:
        """Persist clone metadata, throttling observational progress writes."""
        if self._persistence is None or job.mode != "clone":
            return
        now = time.time()
        if not force and job._last_persist_at and now - job._last_persist_at < 1.0:
            return
        self._persistence.update(job)
        job._last_persist_at = now

    def restore(self, job: Job) -> Job:
        """Adopt a repository job and reconstruct its executable callback."""
        if self._persistence is None or job.mode != "clone":
            return job
        if self._external(job):
            # The row is already durable; the web process only needs its
            # metadata and must never adopt executable work for it.
            job.reference_audio = None
            return job
        if (
            job.status in (JobStatus.QUEUED, JobStatus.PROCESSING)
            and job.claim_token
            and job.claim_expires_at is not None
            and job.claim_expires_at > time.time()
        ):
            # A continuous daemon owns this fresh lease. A local queue must
            # not adopt and execute the same row during a mixed-mode rollout.
            return job
        with self._lock:
            existing = self._jobs.get(job.job_id)
            if existing is not None:
                return existing
        if job.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
            # The old creation time must remain in the public journal, but it
            # must not immediately consume the replacement worker's wait
            # budget after a cold start or container restart.
            job.queue_wait_started_at = time.time()
        try:
            if self._job_loader is not None:
                self._job_loader(job)
            elif job.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
                raise RuntimeError("No clone job recovery callback is configured")
        except Exception as exc:
            logger.exception("Clone job recovery failed for %s", job.job_id)
            job.status = JobStatus.FAILED
            job.error = "This clone was interrupted and its reference audio is unavailable. Please try again."
            job.finished_at = time.time()
            job.update_progress({
                "stage": "failed",
                "message": job.error,
                "percent": None,
            })
        with self._lock:
            existing = self._jobs.get(job.job_id)
            if existing is not None:
                return existing
            self._jobs[job.job_id] = job
            self._order.append(job.job_id)
            self._lock.notify_all()
        # Recovery changes processing jobs back to queued. Persist that state
        # immediately so another restart cannot lose the recovery decision.
        self.persist(job, force=True)
        return job

    def stop(self, *, graceful: bool = False) -> None:
        callbacks: list[Callable[[], None]] = []
        changed: list[Job] = []
        with self._lock:
            self._stop = True
            if not graceful:
                for job in self._jobs.values():
                    if job.status == JobStatus.QUEUED:
                        job.status = JobStatus.FAILED
                        job.error = "Server shutting down; the job was cancelled."
                        job.finished_at = time.time()
                        job.update_progress({
                            "stage": "failed",
                            "message": "Server shutting down; the job was cancelled.",
                            "percent": None,
                        })
                        changed.append(job)
                        if job.cleanup:
                            callbacks.append(job.cleanup)
            self._lock.notify_all()
        for job in changed:
            try:
                self.persist(job, force=True)
            except Exception:
                logger.exception("Could not persist cancelled job %s", job.job_id)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                logger.exception("queue cleanup failed")
        if graceful and self._thread.is_alive():
            # The worker loop returns after its current inference attempt.
            # Queued durable rows are deliberately left queued for the next
            # daemon instance instead of being cancelled during a rollout.
            self._thread.join()

    def enqueue(
        self,
        *,
        mode: str,
        client_ip: str,
        work: Callable[[], dict],
        language: Optional[str] = None,
        voice: Optional[str] = None,
        cleanup: Optional[Callable[[], None]] = None,
        idempotency_key: Optional[str] = None,
        request_fingerprint: Optional[str] = None,
        request: Optional[dict[str, Any]] = None,
        reference_audio: Optional[bytes] = None,
    ) -> Job:
        if mode in self._external_modes and self._persistence is None:
            raise QueueFullError("This job mode requires durable external-worker storage.")
        # A durable idempotency lookup is required before creating a new row;
        # the in-memory check below remains the fast path during normal life.
        if self._persistence is not None and mode == "clone" and idempotency_key:
            metadata_lookup = getattr(self._persistence, "find_idempotent_metadata", None)
            if mode in self._external_modes and callable(metadata_lookup):
                existing = metadata_lookup(client_ip, idempotency_key)
            else:
                existing = self._persistence.find_idempotent(client_ip, idempotency_key)
            if existing is not None:
                if existing.request_fingerprint != request_fingerprint:
                    raise IdempotencyConflictError(
                        "This idempotency key was already used for a different request. "
                        "Use a new key for a new generation."
                    )
                return self.restore(existing)

        with self._lock:
            if self._stop:
                raise QueueFullError("The server is shutting down. Please try again later.")

            # Check before the active-job limit: a retry of an accepted request
            # must return its original job even when that job is still active.
            if idempotency_key:
                for existing_id in self._order:
                    existing = self._jobs[existing_id]
                    if (
                        existing.client_ip == client_ip
                        and existing.mode == mode
                        and existing.idempotency_key == idempotency_key
                    ):
                        if existing.request_fingerprint != request_fingerprint:
                            raise IdempotencyConflictError(
                                "This idempotency key was already used for a different request. "
                                "Use a new key for a new generation."
                            )
                        return existing

            active_for_ip = sum(
                1
                for jid in self._order
                if self._jobs[jid].client_ip == client_ip
                and self._jobs[jid].status in (JobStatus.QUEUED, JobStatus.PROCESSING)
            )
            if active_for_ip >= self._max_active_per_ip:
                raise QueueFullError(
                    f"Too many active jobs for your address (limit {self._max_active_per_ip}). "
                    "Please wait for your current job to finish."
                )
            queued = sum(1 for jid in self._order if self._jobs[jid].status == JobStatus.QUEUED)
            if queued >= self._max_queue:
                raise QueueFullError(
                    f"The server is busy (queue limit {self._max_queue} reached). Please try again shortly."
                )
            job = Job(
                job_id=uuid.uuid4().hex,
                mode=mode,
                client_ip=client_ip,
                created_at=time.time(),
                queue_wait_started_at=time.time(),
                language=language,
                voice=voice,
                work=work,
                cleanup=cleanup,
                idempotency_key=idempotency_key,
                request_fingerprint=request_fingerprint,
                request=request,
                reference_audio=reference_audio,
            )
            if self._persistence is not None and mode == "clone":
                # Insert before exposing the job to the worker. If another
                # process won the same idempotency key, adopt that job instead.
                existing = self._persistence.create(job)
                if existing is not None:
                    if existing.request_fingerprint != request_fingerprint:
                        raise IdempotencyConflictError(
                            "This idempotency key was already used for a different request. "
                            "Use a new key for a new generation."
                        )
                    return self.restore(existing)
                job._last_persist_at = time.time()
                # The durable row now owns the reference blob. Keeping a second
                # copy in memory is unnecessary, especially for a 10 MB upload.
                job.reference_audio = None
                if mode in self._external_modes:
                    # Do not put an externally owned job in this process's FIFO.
                    # Its worker will recover the row independently.
                    return job
            self._jobs[job.job_id] = job
            self._order.append(job.job_id)
            self._lock.notify_all()
            return job

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                return job
        if self._persistence is not None:
            # The row may have been written by a previous process. Loading it
            # here also makes status/audio URLs survive container restarts.
            metadata_lookup = getattr(self._persistence, "get_metadata", None)
            if self._external_modes and callable(metadata_lookup):
                # External status polls must not transfer the reference blob.
                # The daemon uses the full recovery query when it claims a row.
                job = metadata_lookup(job_id)
            else:
                job = self._persistence.get(job_id)
            if job is not None:
                if self._external(job):
                    job.reference_audio = None
                    return job
                return self.restore(job)
        return None

    def job_stats(self, job_id: str) -> dict:
        """Return real FIFO metadata for one job without exposing client IPs.

        ``queue_position`` is the 1-based active FIFO position, including the
        processing job. ``queue_ahead`` includes that processing job and any
        earlier queued jobs, so it describes how many jobs must finish before
        this one starts. Terminal jobs have no queue position or jobs ahead.
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status not in (JobStatus.QUEUED, JobStatus.PROCESSING):
                return {"queue_position": None, "queue_ahead": None}

            ahead = 0
            for queued_id in self._order:
                if queued_id == job_id:
                    break
                candidate = self._jobs[queued_id]
                if candidate.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
                    ahead += 1
            position = ahead + 1 if job.status == JobStatus.QUEUED else None
            return {"queue_position": position, "queue_ahead": ahead}

    def status_dict(self) -> dict:
        with self._lock:
            return {
                "queued": sum(1 for j in self._jobs.values() if j.status == JobStatus.QUEUED),
                "processing": sum(1 for j in self._jobs.values() if j.status == JobStatus.PROCESSING),
                "max_queue": self._max_queue,
                "max_active_per_ip": self._max_active_per_ip,
            }

    def _next_queued(self) -> Optional[Job]:
        for jid in self._order:
            job = self._jobs[jid]
            if job.status == JobStatus.QUEUED and not self._external(job):
                return job
        return None

    def _prune_locked(self) -> None:
        now = time.time()
        cutoff = now - self._retention_seconds
        if self._persistence is not None and now - self._last_store_prune >= 60.0:
            try:
                self._persistence.prune(cutoff)
                self._last_store_prune = now
            except Exception:
                logger.exception("Could not prune durable clone jobs")
        expired = [
            jid for jid, job in self._jobs.items()
            if job.finished_at is not None and job.finished_at < cutoff
        ]
        if not expired:
            return
        for jid in expired:
            self._jobs.pop(jid, None)
        if expired:
            expired_set = set(expired)
            self._order = [jid for jid in self._order if jid not in expired_set]

    def _expire_locked(self) -> list[Job]:
        if self._max_queue_wait_seconds <= 0:
            return []
        cutoff = time.time() - self._max_queue_wait_seconds
        expired = [
            job for job in self._jobs.values()
            if job.status == JobStatus.QUEUED
            and not self._external(job)
            and (job.queue_wait_started_at or job.created_at) < cutoff
        ]
        for job in expired:
            job.status = JobStatus.FAILED
            job.error = "Queue wait expired before inference started."
            job.finished_at = time.time()
            job.update_progress({
                "stage": "failed",
                "message": "Queue wait expired before inference started.",
                "percent": None,
            })
        return expired

    @staticmethod
    def _cleanup(job: Job) -> None:
        if job.cleanup:
            try:
                job.cleanup()
            except Exception:
                logger.exception("job cleanup failed for %s", job.job_id)

    def _run(self) -> None:
        while True:
            expired: list[Job] = []
            with self._lock:
                if self._stop:
                    return
                self._prune_locked()
                expired = self._expire_locked()
                job = self._next_queued()
                if job is None:
                    self._lock.wait(timeout=1.0)
                else:
                    job.status = JobStatus.PROCESSING
                    job.started_at = time.time()
                    job.update_progress({
                        "stage": "preparing",
                        "message": "Starting speech generation.",
                        "percent": 0.0,
                        "current_chunk": 0,
                        "total_chunks": None,
                        "completed_chunks": 0,
                    })
            for expired_job in expired:
                try:
                    self.persist(expired_job, force=True)
                except Exception:
                    logger.exception("Could not persist expired job %s", expired_job.job_id)
                self._cleanup(expired_job)
            if job is not None:
                try:
                    self.persist(job, force=True)
                except Exception:
                    logger.exception("Could not persist processing job %s", job.job_id)
            if job is None:
                continue
            try:
                self._worker_fn(job)
            except Exception:
                logger.exception("worker crashed for job %s", job.job_id)
                with self._lock:
                    job.status = JobStatus.FAILED
                    job.error = "Internal worker error."
                    job.finished_at = time.time()
                    job.update_progress({
                        "stage": "failed",
                        "message": "Generation failed. No audio was produced.",
                        "percent": None,
                    })
                try:
                    self.persist(job, force=True)
                except Exception:
                    logger.exception("Could not persist failed job %s", job.job_id)
            # Synthesis normally removes its own temporary reference, but
            # recovery can fail before _generate() is entered. Always run the
            # job cleanup on this worker path as well.
            self._cleanup(job)


class QueueFullError(RuntimeError):
    pass


class IdempotencyConflictError(RuntimeError):
    """The same key was reused with a different request payload."""
