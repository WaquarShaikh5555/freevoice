from __future__ import annotations

import threading
import time

import pytest

from app.services.job_queue import IdempotencyConflictError, JobQueue, JobStatus, QueueFullError


def test_queue_is_bounded_and_single_worker():
    queue = JobQueue(max_queue=1, max_active_per_ip=10, worker_fn=lambda job: None)
    release = threading.Event()
    started = threading.Event()

    def work(job):
        started.set()
        release.wait(2)
        job.status = JobStatus.COMPLETED
        job.finished_at = time.time()

    queue._worker_fn = work
    queue.start()
    first = queue.enqueue(mode="tts", client_ip="one", work=lambda: {})
    assert started.wait(1)
    second = queue.enqueue(mode="tts", client_ip="two", work=lambda: {})
    assert second.status == JobStatus.QUEUED
    with pytest.raises(QueueFullError):
        queue.enqueue(mode="tts", client_ip="three", work=lambda: {})
    release.set()
    for _ in range(100):
        if first.status == JobStatus.COMPLETED and second.status == JobStatus.COMPLETED:
            break
        time.sleep(0.02)
    assert first.status == JobStatus.COMPLETED
    assert second.status == JobStatus.COMPLETED
    queue.stop()


def test_job_stats_report_real_fifo_position():
    queue = JobQueue(max_queue=5, max_active_per_ip=10, worker_fn=lambda job: None)
    first = queue.enqueue(mode="tts", client_ip="one", work=lambda: {})
    second = queue.enqueue(mode="tts", client_ip="two", work=lambda: {})
    third = queue.enqueue(mode="tts", client_ip="three", work=lambda: {})
    first.status = JobStatus.PROCESSING
    first.started_at = time.time()

    assert queue.job_stats(first.job_id) == {"queue_position": None, "queue_ahead": 0}
    assert queue.job_stats(second.job_id) == {"queue_position": 2, "queue_ahead": 1}
    assert queue.job_stats(third.job_id) == {"queue_position": 3, "queue_ahead": 2}

    first.status = JobStatus.COMPLETED
    first.finished_at = time.time()
    assert queue.job_stats(second.job_id) == {"queue_position": 1, "queue_ahead": 0}
    queue.stop()


def test_queue_wait_expiry_cleans_up_reference():
    cleaned = threading.Event()
    queue = JobQueue(
        max_queue=5,
        max_active_per_ip=5,
        worker_fn=lambda job: None,
        max_queue_wait_seconds=1,
    )
    job = queue.enqueue(mode="clone", client_ip="one", work=lambda: {}, cleanup=cleaned.set)
    job.created_at -= 2
    job.queue_wait_started_at = job.created_at
    queue.start()
    assert cleaned.wait(2)
    assert job.status == JobStatus.FAILED
    assert "expired" in job.error
    queue.stop()


def test_per_ip_active_limit_does_not_block_other_clients():
    queue = JobQueue(max_queue=5, max_active_per_ip=1, worker_fn=lambda job: None)
    queue.start()
    queue.enqueue(mode="tts", client_ip="same", work=lambda: {})
    with pytest.raises(QueueFullError):
        queue.enqueue(mode="tts", client_ip="same", work=lambda: {})
    queue.enqueue(mode="tts", client_ip="other", work=lambda: {})
    queue.stop()


def test_idempotent_retry_returns_original_job_and_rejects_changed_payload():
    queue = JobQueue(max_queue=1, max_active_per_ip=1, worker_fn=lambda job: None)
    first = queue.enqueue(
        mode="tts",
        client_ip="one",
        work=lambda: {},
        idempotency_key="retry-key-12345",
        request_fingerprint="first-payload",
    )
    retry = queue.enqueue(
        mode="tts",
        client_ip="one",
        work=lambda: {},
        idempotency_key="retry-key-12345",
        request_fingerprint="first-payload",
    )
    assert retry is first
    with pytest.raises(IdempotencyConflictError):
        queue.enqueue(
            mode="tts",
            client_ip="one",
            work=lambda: {},
            idempotency_key="retry-key-12345",
            request_fingerprint="different-payload",
        )
    assert len(queue._jobs) == 1
    queue.stop()
