from __future__ import annotations

import io
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services.file_store import FileStore
from app.services.synthesis import SynthesisService
import app.main as main


def wav_bytes(duration_seconds: float = 0.4, sample_rate: int = 48000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        frames = int(sample_rate * duration_seconds)
        wav.writeframes(b"\x00\x00" * frames)
    return output.getvalue()


class FakeRuntime:
    """Test double only. Production code never uses this class."""

    engine = "moss"
    supported_languages = None

    def __init__(self) -> None:
        self.last_reference_path = None
        self.last_prompt_text = None
        self.last_synthesis_kwargs = None

    def list_builtin_voices(self):
        return [{"voice": "TestVoice", "language": "en", "description": "API test voice"}]

    def synthesize(self, *, output_audio_path, prompt_audio_path=None, prompt_text="", **kwargs):
        self.last_reference_path = prompt_audio_path
        self.last_prompt_text = prompt_text
        self.last_synthesis_kwargs = kwargs
        path = Path(output_audio_path)
        path.write_bytes(wav_bytes())
        return {"audio_path": str(path), "sample_rate": 48000}


class FakeManager:
    def __init__(self, runtime: FakeRuntime) -> None:
        self.runtime = runtime

    def start(self):
        return None

    def close(self):
        return None

    def get_runtime(self):
        return self.runtime

    def snapshot(self):
        return {"state": "ready", "ready": True, "error": None, "loaded_at": 1.0}

    @property
    def engine(self):
        return getattr(self.runtime, "engine", "moss")

    @property
    def model_name(self):
        return "hexgrad/Kokoro-82M" if self.engine == "kokoro" else "OpenMOSS/MOSS-TTS-Nano"

    @property
    def runtime_name(self):
        return "Kokoro-82M ONNX CPU" if self.engine == "kokoro" else "MOSS-TTS-Nano ONNX CPU"

    def supported_languages(self):
        return getattr(self.runtime, "supported_languages", None)

    def voices(self):
        return self.runtime.list_builtin_voices()


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "tmp_dir", tmp_path)
    monkeypatch.setattr(settings, "job_ttl_seconds", 3600)
    monkeypatch.setattr(settings, "cleanup_interval_seconds", 60)
    monkeypatch.setattr(settings, "enable_normalize_tts_text", False)
    monkeypatch.setattr(settings, "max_text_chars", 1000)
    monkeypatch.setattr(settings, "max_upload_mb", 10.0)
    monkeypatch.setattr(settings, "min_ref_seconds", 0.1)
    monkeypatch.setattr(settings, "max_ref_seconds", 60.0)
    monkeypatch.setattr(settings, "max_queue", 10)
    monkeypatch.setattr(settings, "max_active_per_ip", 3)
    runtime = FakeRuntime()
    manager = FakeManager(runtime)
    store = FileStore(tmp_path, 3600, 60)
    service = SynthesisService(manager, store)
    monkeypatch.setattr(main, "manager", manager)
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "synthesis", service)
    with TestClient(main.app) as client:
        yield client, runtime, store, tmp_path
