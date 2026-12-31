from __future__ import annotations

import io
import time

import soundfile as sf

from app.config import settings

from .conftest import wav_bytes


def wait_for_job(client, job_id: str, timeout: float = 5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/jobs/{job_id}")
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] in {"completed", "failed"}:
            return payload
        time.sleep(0.03)
    raise AssertionError("job did not finish")


def test_health_and_capabilities_are_real_api_responses(api):
    client, _, _, _ = api
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["model_ready"] is True
    capabilities = client.get("/capabilities").json()
    assert len(capabilities["languages"]) == 20
    assert capabilities["voices"][0]["voice"] == "TestVoice"
    assert capabilities["limits"]["worker_count"] == 1


def test_cors_preflight_allows_idempotency_key(api):
    client, _, _, _ = api
    response = client.options(
        "/generate/tts",
        headers={
            "Origin": settings.cors_origins[0],
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, idempotency-key",
        },
    )
    assert response.status_code == 200
    assert "idempotency-key" in response.headers["access-control-allow-headers"].lower()


def test_tts_job_returns_playable_wav_and_download(api):
    client, runtime, _, _ = api
    created = client.post("/generate/tts", json={"text": "Hello from FreeVoice", "language": "en", "voice": "TestVoice"})
    assert created.status_code == 202, created.text
    created_payload = created.json()
    assert created_payload["mode"] == "tts"
    assert created_payload["created_at"] > 0
    assert created_payload["elapsed_seconds"] >= 0
    job = wait_for_job(client, created_payload["job_id"])
    assert job["status"] == "completed", job
    assert job["queue_position"] is None
    assert job["queue_ahead"] is None
    assert job["elapsed_seconds"] >= 0
    assert job["processing_seconds"] >= 0
    assert job["progress_stage"] == "completed"
    assert job["progress_percent"] == 100.0
    assert job["progress_message"]
    # Match the official ONNX demo: robust normalization is opt-in, not an
    # unconditional transformation of English prompts.
    assert runtime.last_synthesis_kwargs["enable_normalize_tts_text"] is False
    audio = client.get(job["audio_url"])
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/wav")
    assert job["audio_bytes"] == len(audio.content)
    info = sf.info(io.BytesIO(audio.content))
    assert info.samplerate == 48000
    assert info.duration > 0


def test_clone_validates_consent_transcript_and_removes_reference(api):
    client, runtime, _, tmp_path = api
    base = {"reference_transcript": "This is the reference.", "text": "New target speech", "language": "en", "consent": "true"}
    denied = client.post("/generate/clone", data={**base, "consent": "false"}, files={"reference_audio": ("ref.wav", wav_bytes(), "audio/wav")})
    assert denied.status_code == 400
    empty_transcript = client.post("/generate/clone", data={**base, "reference_transcript": ""}, files={"reference_audio": ("ref.wav", wav_bytes(), "audio/wav")})
    assert empty_transcript.status_code == 400
    created = client.post("/generate/clone", data=base, files={"reference_audio": ("ref.wav", wav_bytes(), "audio/wav")})
    assert created.status_code == 202, created.text
    assert created.json()["mode"] == "clone"
    job = wait_for_job(client, created.json()["job_id"])
    assert job["status"] == "completed", job
    assert job["mode"] == "clone"
    assert job["voice"] is None
    assert job["audio_bytes"] > 0
    assert runtime.last_prompt_text == "This is the reference."
    assert runtime.last_reference_path
    from pathlib import Path
    assert not Path(runtime.last_reference_path).exists()
    assert len(list(tmp_path.glob("*.wav"))) == 1  # generated output only


def test_invalid_language_upload_and_corrupt_audio_are_rejected(api):
    client, _, _, _ = api
    unsupported = client.post("/generate/tts", json={"text": "hello", "language": "hi", "voice": "TestVoice"})
    assert unsupported.status_code == 400
    bad_type = client.post("/generate/clone", data={"reference_transcript": "words", "text": "target", "language": "en", "consent": "true"}, files={"reference_audio": ("ref.txt", b"text", "text/plain")})
    assert bad_type.status_code == 400
    corrupt = client.post("/generate/clone", data={"reference_transcript": "words", "text": "target", "language": "en", "consent": "true"}, files={"reference_audio": ("ref.wav", b"not audio", "audio/wav")})
    assert corrupt.status_code == 400
    missing = client.post("/generate/tts", json={"text": "hello"})
    assert missing.status_code == 422


def test_kokoro_capabilities_and_tts_routing_are_english_only(api):
    client, runtime, _, _ = api
    runtime.engine = "kokoro"
    runtime.supported_languages = frozenset({"en"})
    capabilities = client.get("/capabilities").json()
    assert capabilities["model"]["engine"] == "kokoro"
    assert capabilities["modes"] == ["tts"]
    assert [item["code"] for item in capabilities["languages"]] == ["en"]

    created = client.post(
        "/generate/tts",
        json={"text": "Hello", "language": "en", "voice": "TestVoice"},
    )
    assert created.status_code == 202, created.text
    job = wait_for_job(client, created.json()["job_id"])
    assert job["status"] == "completed", job
    assert runtime.last_synthesis_kwargs["language"] == "en"

    unsupported = client.post(
        "/generate/tts",
        json={"text": "Hello", "language": "de", "voice": "TestVoice"},
    )
    assert unsupported.status_code == 400


def test_kokoro_clone_request_is_rejected_without_converting_to_preset(api, tmp_path):
    client, runtime, _, _ = api
    runtime.engine = "kokoro"
    runtime.supported_languages = frozenset({"en"})
    response = client.post(
        "/generate/clone",
        data={
            "reference_transcript": "This is the reference.",
            "text": "New target speech",
            "language": "en",
            "consent": "true",
        },
        files={"reference_audio": ("ref.wav", wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 400
    assert "TTS_ENGINE=moss" in response.json()["detail"]
    assert runtime.last_reference_path is None
    assert not list(tmp_path.glob("*.wav"))


def test_unknown_job_and_audio_are_not_found(api):
    client, _, _, _ = api
    assert client.get("/jobs/not-a-job").status_code == 404
    assert client.get("/audio/00000000000000000000000000000000").status_code == 404


def test_idempotent_tts_retry_returns_same_job_and_conflict_is_safe(api):
    client, _, _, _ = api
    headers = {"Idempotency-Key": "retry-key-12345"}
    payload = {"text": "Hello once", "language": "en", "voice": "TestVoice"}
    first = client.post("/generate/tts", json=payload, headers=headers)
    retry = client.post("/generate/tts", json=payload, headers=headers)
    assert first.status_code == 202, first.text
    assert retry.status_code == 202, retry.text
    assert retry.json()["job_id"] == first.json()["job_id"]

    changed = client.post(
        "/generate/tts",
        json={**payload, "text": "A different request"},
        headers=headers,
    )
    assert changed.status_code == 409
    assert "different request" in changed.json()["detail"]
    assert wait_for_job(client, first.json()["job_id"])["status"] == "completed"


def test_idempotent_clone_retry_removes_redundant_upload(api, tmp_path):
    client, _, _, _ = api
    headers = {"Idempotency-Key": "clone-retry-12345"}
    data = {
        "reference_transcript": "This is the reference.",
        "text": "New target speech",
        "language": "en",
        "consent": "true",
    }
    first = client.post(
        "/generate/clone",
        data=data,
        files={"reference_audio": ("ref.wav", wav_bytes(), "audio/wav")},
        headers=headers,
    )
    assert first.status_code == 202, first.text
    assert wait_for_job(client, first.json()["job_id"])["status"] == "completed"
    retry = client.post(
        "/generate/clone",
        data=data,
        files={"reference_audio": ("ref.wav", wav_bytes(), "audio/wav")},
        headers=headers,
    )
    assert retry.status_code == 202, retry.text
    assert retry.json()["job_id"] == first.json()["job_id"]
    # One generated WAV remains; the duplicate reference upload is gone.
    assert len(list(tmp_path.glob("*.wav"))) == 1
