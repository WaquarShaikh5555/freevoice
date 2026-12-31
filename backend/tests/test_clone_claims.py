from __future__ import annotations

import base64
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.services.file_store import FileStore
from app.services.job_queue import Job, JobQueue, JobStatus
from app.services.supabase_job_store import CloneClaimLostError, SupabaseCloneStore
from app.services.synthesis import GenerationError, SynthesisService
from app import worker as worker_module

from .conftest import FakeManager, FakeRuntime, wav_bytes
from .test_durable_clone import MemoryJobStore


def _store() -> SupabaseCloneStore:
    return SupabaseCloneStore(url="https://example.supabase.co", service_role_key="test-key")


def _row(job_id: str, *, claim_token: str = "worker-a") -> dict:
    return {
        "id": job_id,
        "client_ip": "127.0.0.1",
        "created_at": time.time() - 10,
        "started_at": time.time() - 5,
        "status": "processing",
        "language": "en",
        "target_text": "Claimed target",
        "reference_transcript": "Claimed reference",
        "reference_audio": base64.b64encode(wav_bytes()).decode("ascii"),
        "claim_token": claim_token,
        "claim_expires_at": datetime.fromtimestamp(time.time() + 60, timezone.utc).isoformat(),
    }


def test_claim_next_uses_database_atomic_rpc():
    store = _store()
    job_id = uuid.uuid4().hex
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return [_row(job_id)]

    store._request = request  # type: ignore[method-assign]
    claimed = store.claim_next("worker-a", 120)

    assert claimed is not None
    assert claimed.status == JobStatus.PROCESSING
    assert claimed.claim_token == "worker-a"
    assert claimed.claim_lease_seconds == 120
    method, path, kwargs = calls[0]
    assert method == "POST"
    assert path == "/rest/v1/rpc/claim_freevoice_clone_job"
    assert kwargs["payload"]["p_worker_token"] == "worker-a"
    assert kwargs["payload"]["p_lease_seconds"] == 120
    assert kwargs["payload"]["p_now"] > 0


def test_stale_writer_is_conditional_and_rejected():
    store = _store()
    job = Job(
        job_id=uuid.uuid4().hex,
        mode="clone",
        client_ip="127.0.0.1",
        created_at=time.time(),
        status=JobStatus.PROCESSING,
        claim_token="worker-a",
        claim_lease_seconds=60,
    )
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return []

    store._request = request  # type: ignore[method-assign]
    with pytest.raises(CloneClaimLostError):
        store.update(job)

    _, _, kwargs = calls[0]
    assert kwargs["query"]["claim_token"] == "eq.worker-a"
    assert kwargs["payload"]["claim_token"] == "worker-a"


def test_worker_readiness_requires_a_fresh_ready_heartbeat():
    store = _store()
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if method == "GET":
            return [{"id": "worker-a"}]
        return None

    store._request = request  # type: ignore[method-assign]
    store.worker_heartbeat("worker-a", state="ready", model_ready=True)
    assert store.worker_ready()
    heartbeat = calls[0][2]["payload"]
    assert heartbeat["state"] == "ready"
    assert heartbeat["model_ready"] is True
    status_query = calls[1][2]["query"]
    assert status_query["state"] == "eq.ready"
    assert status_query["model_ready"] == "eq.true"
    assert float(status_query["heartbeat_at"].split("gt.", 1)[1]) <= time.time()


def test_metadata_read_excludes_temporary_audio_blobs():
    store = _store()
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return []

    store._request = request  # type: ignore[method-assign]
    assert store.get_metadata(uuid.uuid4().hex) is None
    selected = calls[0][2]["query"]["select"]
    assert "reference_audio" not in selected
    assert "audio_data" not in selected
    assert "claim_token" in selected


def test_local_recovery_does_not_adopt_a_fresh_daemon_claim():
    repository = MemoryJobStore()
    job_id = uuid.uuid4().hex
    repository.create(Job(
        job_id=job_id,
        mode="clone",
        client_ip="127.0.0.1",
        created_at=time.time(),
        status=JobStatus.PROCESSING,
        started_at=time.time(),
        claim_token="daemon-a",
        claim_expires_at=time.time() + 300,
        request={"text": "owned by daemon"},
        reference_audio=wav_bytes(),
    ))
    loaded = []
    queue = JobQueue(
        max_queue=5,
        max_active_per_ip=5,
        worker_fn=lambda _job: None,
        persistence=repository,
        job_loader=lambda _job: loaded.append(True),
    )

    restored = queue.restore(repository.get(job_id))  # type: ignore[arg-type]

    assert restored.claim_token == "daemon-a"
    assert loaded == []
    assert queue._jobs == {}


def test_model_wait_restarts_a_failed_loader(monkeypatch):
    class RetryManager:
        def __init__(self):
            self.starts = 0

        def snapshot(self):
            if self.starts == 0:
                return {"state": "failed", "ready": False, "error": "temporary"}
            return {"state": "ready", "ready": True, "error": None}

        def start(self):
            self.starts += 1

        def wait_ready(self, timeout=0.0):
            return self.starts > 0

        def close(self):
            raise AssertionError("a failed loader must be restarted, not just closed")

    monkeypatch.setattr(worker_module, "_STOP", threading.Event())
    manager = RetryManager()
    assert worker_module._wait_for_model(manager)
    assert manager.starts == 1


def test_recovery_write_preserves_claim_ownership_check():
    store = _store()
    job = Job(
        job_id=uuid.uuid4().hex,
        mode="clone",
        client_ip="127.0.0.1",
        created_at=time.time(),
        status=JobStatus.QUEUED,
        claim_token="worker-a",
        _claims_reset=True,
    )
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return [{"id": job.job_id}]

    store._request = request  # type: ignore[method-assign]
    store.update(job)

    _, _, kwargs = calls[0]
    assert kwargs["query"]["claim_token"] == "eq.worker-a"
    assert kwargs["payload"]["claim_token"] is None
    assert job.claim_token is None
    assert not job._claims_reset


def test_unclaimed_recovery_rejects_a_concurrent_daemon_claim():
    store = _store()
    job = Job(
        job_id=uuid.uuid4().hex,
        mode="clone",
        client_ip="127.0.0.1",
        created_at=time.time(),
        status=JobStatus.QUEUED,
        _claims_reset=True,
    )
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return []

    store._request = request  # type: ignore[method-assign]
    with pytest.raises(CloneClaimLostError):
        store.update(job)
    assert calls[0][2]["query"]["claim_token"] == "is.null"


def test_claimed_job_produces_durable_wav(tmp_path):
    repository = MemoryJobStore()
    job_id = uuid.uuid4().hex
    repository.create(Job(
        job_id=job_id,
        mode="clone",
        client_ip="127.0.0.1",
        created_at=time.time() - 20,
        language="en",
        request={
            "text": "Claimed target speech",
            "language": "en",
            "reference_transcript": "This is the reference.",
        },
        reference_audio=wav_bytes(),
    ))
    claimed = repository.claim_next("worker-a", 300)
    assert claimed is not None
    started_at = claimed.started_at
    runtime = FakeRuntime()
    service = SynthesisService(
        FakeManager(runtime),
        FileStore(tmp_path, 3600, 60),
        job_store=repository,
        external_clone_worker=False,
    )

    service.run_claimed(claimed)

    stored = repository.get(job_id)
    assert stored is not None
    assert stored.status == JobStatus.COMPLETED
    assert stored.started_at == started_at
    assert stored.claim_token is None
    assert repository.references[job_id] is None
    assert repository.audio(job_id).startswith(b"RIFF")  # type: ignore[union-attr]
    assert runtime.last_prompt_text == "This is the reference."
    service.stop()


def test_external_submission_requires_ready_worker(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.synthesis.settings.min_ref_seconds", 0.1)
    monkeypatch.setattr("app.services.synthesis.settings.max_ref_seconds", 60.0)
    repository = MemoryJobStore()
    repository.worker_is_ready = False
    service = SynthesisService(
        FakeManager(FakeRuntime()),
        FileStore(tmp_path, 3600, 60),
        job_store=repository,
        external_clone_worker=True,
    )
    service.start()
    reference = service.store.save_upload(wav_bytes(), "reference.wav")

    with pytest.raises(GenerationError, match="continuous clone worker is not ready"):
        service.submit_clone(
            text="Should not be accepted",
            language="en",
            reference_path=reference,
            reference_transcript="This is the reference.",
            client_ip="127.0.0.1",
        )
    assert repository.rows == {}
    assert not reference.exists()
    service.stop()


def test_graceful_stop_leaves_queued_durable_row():
    repository = MemoryJobStore()
    started = threading.Event()
    release = threading.Event()

    def work(_job):
        started.set()
        release.wait(2)

    queue = JobQueue(
        max_queue=5,
        max_active_per_ip=10,
        worker_fn=work,
        persistence=repository,
    )
    queue.start()
    first = queue.enqueue(
        mode="clone",
        client_ip="one",
        work=lambda: {},
        request={"text": "first"},
        reference_audio=wav_bytes(),
    )
    second = queue.enqueue(
        mode="clone",
        client_ip="two",
        work=lambda: {},
        request={"text": "second"},
        reference_audio=wav_bytes(),
    )
    assert started.wait(1)
    stopper = threading.Thread(target=lambda: queue.stop(graceful=True))
    stopper.start()
    release.set()
    stopper.join(2)

    assert not stopper.is_alive()
    assert repository.get(first.job_id) is not None
    assert repository.get(second.job_id).status == JobStatus.QUEUED  # type: ignore[union-attr]
