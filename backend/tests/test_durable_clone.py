from __future__ import annotations

import copy
import threading
import time
import uuid
from pathlib import Path

from app.services.file_store import FileStore
from app.services.job_queue import IdempotencyConflictError, Job, JobStatus
from app.services.supabase_job_store import CloneClaimLostError
from app.services.synthesis import SynthesisService
import app.main as main

from .conftest import FakeManager, FakeRuntime, wav_bytes
from .test_api import wait_for_job


def _copy_job(job: Job) -> Job:
    cloned = copy.copy(job)
    cloned._progress_lock = threading.Lock()
    cloned._claim_lock = threading.Lock()
    cloned.work = None
    cloned.cleanup = None
    cloned.audio_data = None
    cloned.request = dict(job.request) if job.request is not None else None
    return cloned


class MemoryJobStore:
    """In-memory test double for the service-role repository contract."""

    def __init__(self) -> None:
        self.rows: dict[str, Job] = {}
        self.references: dict[str, bytes | None] = {}
        self.audio_blobs: dict[str, bytes] = {}
        self.worker_heartbeats: dict[str, dict] = {}
        self.worker_is_ready = True
        self._lock = threading.RLock()

    def ping(self) -> None:
        return None

    def worker_ready(self, max_age_seconds: float = 20.0) -> bool:
        if not self.worker_is_ready:
            return False
        cutoff = time.time() - max_age_seconds
        return any(
            item.get("state") == "ready"
            and item.get("model_ready") is True
            and float(item.get("heartbeat_at") or 0) >= cutoff
            for item in self.worker_heartbeats.values()
        ) or not self.worker_heartbeats

    def worker_heartbeat(self, worker_id: str, *, state: str, model_ready: bool, error=None) -> None:
        now = time.time()
        self.worker_heartbeats[worker_id] = {
            "state": state,
            "model_ready": model_ready,
            "error": error,
            "heartbeat_at": now,
        }

    def create(self, job: Job) -> Job | None:
        if job.idempotency_key:
            for existing in self.rows.values():
                if existing.client_ip == job.client_ip and existing.idempotency_key == job.idempotency_key:
                    if existing.request_fingerprint != job.request_fingerprint:
                        raise IdempotencyConflictError("different request")
                    return _copy_job(existing)
        if job.job_id in self.rows:
            return _copy_job(self.rows[job.job_id])
        self.rows[job.job_id] = _copy_job(job)
        self.references[job.job_id] = job.reference_audio
        if job.audio_data is not None:
            self.audio_blobs[job.job_id] = job.audio_data
        return None

    def update(self, job: Job) -> None:
        with self._lock:
            current = self.rows.get(job.job_id)
            if current is None or current.claim_token != job.claim_token:
                raise CloneClaimLostError("claim lost")
            stored = _copy_job(job)
            active = job.status in (JobStatus.QUEUED, JobStatus.PROCESSING)
            stored.reference_audio = self.references.get(job.job_id) if active else None
            stored.claim_token = None if not active or job._claims_reset else job.claim_token
            stored.claim_expires_at = None if not active or job._claims_reset else job.claim_expires_at
            self.rows[job.job_id] = stored
            if active:
                self.references[job.job_id] = stored.reference_audio
            else:
                self.references[job.job_id] = None
            if job.audio_data is not None:
                self.audio_blobs[job.job_id] = job.audio_data
                job.audio_data = None
            if not active or job._claims_reset:
                job.claim_token = None
                job.claim_expires_at = None
            job._claims_reset = False

    def get(self, job_id: str) -> Job | None:
        job = self.rows.get(job_id)
        if job is None:
            return None
        cloned = _copy_job(job)
        if job.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
            cloned.reference_audio = self.references.get(job_id)
        return cloned

    def find_idempotent(self, client_ip: str, key: str) -> Job | None:
        for job in self.rows.values():
            if job.client_ip == client_ip and job.idempotency_key == key:
                return self.get(job.job_id)
        return None

    def list_active(self) -> list[Job]:
        return [self.get(job_id) for job_id, job in self.rows.items() if job.status in (JobStatus.QUEUED, JobStatus.PROCESSING)]  # type: ignore[misc]

    def claim_next(self, worker_token: str, lease_seconds: int) -> Job | None:
        with self._lock:
            now = time.time()
            candidates = [
                job for job in self.rows.values()
                if job.status in (JobStatus.QUEUED, JobStatus.PROCESSING)
                and (
                    job.status == JobStatus.QUEUED
                    and (
                        job.claim_token is None
                        or job.claim_expires_at is None
                        or job.claim_expires_at <= now
                    )
                    or job.status == JobStatus.PROCESSING
                    and (
                        job.claim_expires_at is not None and job.claim_expires_at <= now
                        or job.claim_expires_at is None
                        and (job.started_at is None or job.started_at <= now - lease_seconds)
                    )
                )
            ]
            if not candidates:
                return None
            claimed = min(candidates, key=lambda item: item.created_at)
            claimed.status = JobStatus.PROCESSING
            claimed.started_at = now
            claimed.finished_at = None
            claimed.error = None
            claimed.claim_token = worker_token
            claimed.claim_expires_at = now + lease_seconds
            claimed.claim_lease_seconds = lease_seconds
            claimed.progress_stage = "preparing"
            claimed.progress_message = "Starting speech generation."
            claimed.progress_percent = 0.0
            return self.get(claimed.job_id)

    def heartbeat(self, job: Job, lease_seconds: int) -> None:
        with self._lock:
            current = self.rows.get(job.job_id)
            if current is None or current.claim_token != job.claim_token:
                raise CloneClaimLostError("claim lost")
            job.claim_expires_at = time.time() + lease_seconds
            current.claim_expires_at = job.claim_expires_at

    def audio(self, job_id: str) -> bytes | None:
        return self.audio_blobs.get(job_id)

    def prune(self, cutoff: float) -> None:
        return None


def _service(tmp_path: Path, repository: MemoryJobStore) -> tuple[SynthesisService, FakeRuntime]:
    runtime = FakeRuntime()
    manager = FakeManager(runtime)
    store = FileStore(tmp_path, 3600, 60)
    return SynthesisService(manager, store, job_store=repository), runtime


def _wait_for_status(service: SynthesisService, job_id: str, timeout: float = 3.0) -> Job:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = service.queue.get(job_id)
        if job is not None and job.status in (JobStatus.COMPLETED, JobStatus.FAILED):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish")


def _submit(service: SynthesisService, reference: Path, key: str = "durable-retry-12345") -> Job:
    return service.submit_clone(
        text="New target speech",
        language="en",
        reference_path=reference,
        reference_transcript="This is the reference.",
        client_ip="127.0.0.1",
        idempotency_key=key,
    )


def test_completed_clone_and_audio_survive_a_new_service(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.synthesis.settings.min_ref_seconds", 0.1)
    monkeypatch.setattr("app.services.synthesis.settings.max_ref_seconds", 60.0)
    repository = MemoryJobStore()
    first, _ = _service(tmp_path / "first", repository)
    first.start()
    reference = tmp_path / "reference.wav"
    reference.write_bytes(wav_bytes())
    created = _submit(first, reference)
    completed = _wait_for_status(first, created.job_id)
    assert completed.status == JobStatus.COMPLETED
    expected_audio = repository.audio(created.job_id)
    assert expected_audio and expected_audio.startswith(b"RIFF")
    first.stop()

    second, _ = _service(tmp_path / "second", repository)
    restored = second.queue.get(created.job_id)
    assert restored is not None
    assert restored.status == JobStatus.COMPLETED
    payload = second.job_payload(restored)
    assert payload["audio_url"] == f"/audio/{created.job_id}"
    assert payload["audio_bytes"] == len(expected_audio)
    assert repository.audio(created.job_id) == expected_audio
    second.stop()


def test_interrupted_clone_is_recovered_from_temporary_reference(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.synthesis.settings.min_ref_seconds", 0.1)
    monkeypatch.setattr("app.services.synthesis.settings.max_ref_seconds", 60.0)
    repository = MemoryJobStore()
    job_id = uuid.uuid4().hex
    reference = wav_bytes()
    repository.create(Job(
        job_id=job_id,
        mode="clone",
        client_ip="127.0.0.1",
        # Recovery must not immediately expire an old in-flight job merely
        # because its original queue wait crossed the configured timeout.
        created_at=time.time() - 400,
        language="en",
        status=JobStatus.PROCESSING,
        started_at=time.time() - 1,
        request={
            "text": "Recovered target speech",
            "language": "en",
            "reference_transcript": "This is the reference.",
            "reference_sha256": "synthetic-test-hash",
        },
        reference_audio=reference,
        request_fingerprint="synthetic-test-fingerprint",
    ))
    service, runtime = _service(tmp_path / "recovered", repository)
    service.start()
    completed = _wait_for_status(service, job_id)
    assert completed.status == JobStatus.COMPLETED, completed.error
    assert runtime.last_prompt_text == "This is the reference."
    assert repository.audio(job_id).startswith(b"RIFF")  # type: ignore[union-attr]
    assert repository.references[job_id] is None
    service.stop()


def test_durable_idempotency_retry_does_not_create_a_second_job(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.synthesis.settings.min_ref_seconds", 0.1)
    monkeypatch.setattr("app.services.synthesis.settings.max_ref_seconds", 60.0)
    repository = MemoryJobStore()
    first, _ = _service(tmp_path / "first", repository)
    first.start()
    reference = tmp_path / "reference.wav"
    reference.write_bytes(wav_bytes())
    created = _submit(first, reference)
    _wait_for_status(first, created.job_id)
    first.stop()

    second, _ = _service(tmp_path / "second", repository)
    retry_reference = tmp_path / "retry.wav"
    retry_reference.write_bytes(wav_bytes())
    retried = _submit(second, retry_reference)
    assert retried.job_id == created.job_id
    assert len(repository.rows) == 1
    second.stop()


def test_changed_payload_cannot_reuse_durable_key(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.synthesis.settings.min_ref_seconds", 0.1)
    monkeypatch.setattr("app.services.synthesis.settings.max_ref_seconds", 60.0)
    repository = MemoryJobStore()
    service, _ = _service(tmp_path / "service", repository)
    service.start()
    reference = tmp_path / "reference.wav"
    reference.write_bytes(wav_bytes())
    created = _submit(service, reference)
    _wait_for_status(service, created.job_id)
    reference.write_bytes(wav_bytes())
    try:
        service.submit_clone(
            text="Different target speech",
            language="en",
            reference_path=reference,
            reference_transcript="This is the reference.",
            client_ip="127.0.0.1",
            idempotency_key="durable-retry-12345",
        )
    except IdempotencyConflictError:
        pass
    else:
        raise AssertionError("changed payload was accepted")
    assert len(repository.rows) == 1
    service.stop()


def test_audio_endpoint_falls_back_to_durable_blob(api):
    client, _, _, _ = api
    service = main.synthesis
    repository = MemoryJobStore()
    service.job_store = repository
    created = client.post(
        "/generate/clone",
        data={
            "reference_transcript": "This is the reference.",
            "text": "Durable audio response",
            "language": "en",
            "consent": "true",
        },
        files={"reference_audio": ("ref.wav", wav_bytes(), "audio/wav")},
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]
    wait_for_job(client, job_id)
    local_audio = client.get(f"/audio/{job_id}")
    assert local_audio.status_code == 200
    repository.audio_blobs[job_id] = local_audio.content
    job = service.queue.get(job_id)
    assert job is not None
    job.audio_path = None
    job.audio_bytes = len(local_audio.content)

    recovered = client.get(f"/audio/{job_id}")
    assert recovered.status_code == 200
    assert recovered.content == local_audio.content
    assert recovered.headers["content-type"].startswith("audio/wav")
