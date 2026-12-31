from __future__ import annotations

import time
import uuid
from pathlib import Path

from app.services.file_store import FileStore
from app.services.job_queue import Job, JobStatus
from app.services.synthesis import SynthesisService

from .conftest import FakeManager, FakeRuntime, wav_bytes
from .test_durable_clone import MemoryJobStore


def _external_service(tmp_path: Path, repository: MemoryJobStore) -> SynthesisService:
    return SynthesisService(
        FakeManager(FakeRuntime()),
        FileStore(tmp_path, 3600, 60),
        job_store=repository,
        external_clone_worker=True,
    )


def test_external_clone_is_durable_but_not_executed_by_web_queue(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.synthesis.settings.min_ref_seconds", 0.1)
    monkeypatch.setattr("app.services.synthesis.settings.max_ref_seconds", 60.0)
    repository = MemoryJobStore()
    service = _external_service(tmp_path / "web", repository)
    service.start()
    reference = service.store.save_upload(wav_bytes(), "reference.wav")
    created = service.submit_clone(
        text="External worker target",
        language="en",
        reference_path=reference,
        reference_transcript="This is the reference.",
        client_ip="127.0.0.1",
        idempotency_key="external-worker-key",
    )
    assert created.status == JobStatus.QUEUED
    assert not reference.exists()
    time.sleep(0.15)
    stored = repository.get(created.job_id)
    assert stored is not None
    assert stored.status == JobStatus.QUEUED
    assert stored.started_at is None
    assert stored.work is None
    # A status read must not adopt the row or change its recovery timestamp.
    fetched = service.queue.get(created.job_id)
    assert fetched is not None
    assert fetched.status == JobStatus.QUEUED
    assert fetched.started_at is None
    service.stop()


def test_external_status_read_does_not_reset_processing_job(tmp_path):
    repository = MemoryJobStore()
    job_id = uuid.uuid4().hex
    started_at = time.time() - 50
    repository.create(Job(
        job_id=job_id,
        mode="clone",
        client_ip="127.0.0.1",
        created_at=time.time() - 100,
        started_at=started_at,
        status=JobStatus.PROCESSING,
        language="en",
        request={"text": "Recovered target", "language": "en"},
        reference_audio=wav_bytes(),
    ))
    service = _external_service(tmp_path / "web", repository)
    service.start()
    fetched = service.queue.get(job_id)
    assert fetched is not None
    assert fetched.status == JobStatus.PROCESSING
    assert fetched.started_at == started_at
    assert fetched.work is None
    assert repository.get(job_id).started_at == started_at  # type: ignore[union-attr]
    service.stop()
