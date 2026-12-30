from __future__ import annotations

import time

import pytest

from app.schemas import SUPPORTED_LANGUAGES
from app.services import validation
from app.services.file_store import FileStore
from .conftest import wav_bytes


def test_model_card_language_catalog_has_twenty_and_excludes_hindi():
    assert len(SUPPORTED_LANGUAGES) == 20
    assert "he" in SUPPORTED_LANGUAGES
    assert "hu" in SUPPORTED_LANGUAGES
    assert "hi" not in SUPPORTED_LANGUAGES
    assert not validation.validate_language("hi").ok
    assert validation.validate_language("he").ok


def test_text_validation_rejects_empty_long_and_control_characters(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "max_text_chars", 20)
    assert not validation.validate_text("  ").ok
    assert not validation.validate_text("x" * 21).ok
    assert not validation.validate_text("bad\x00text").ok
    assert validation.validate_text("hello").ok


def test_upload_name_and_size_validation():
    assert validation.ALLOWED_EXTENSIONS == {".wav", ".flac", ".ogg", ".mp3"}
    assert validation.validate_upload_name("voice.wav", "audio/wav").ok
    assert not validation.validate_upload_name("voice.txt", "text/plain").ok
    assert not validation.validate_upload_size(0).ok


def test_file_store_uses_random_names_and_expires_files(tmp_path):
    store = FileStore(tmp_path, ttl_seconds=1, cleanup_interval=60)
    first = store.save_upload(b"one", "reference.wav")
    second = store.save_upload(b"two", "reference.wav")
    assert first != second
    assert first.parent == tmp_path
    old = time.time() - 10
    import os
    os.utime(first, (old, old))
    store._reap()
    assert not first.exists()
    assert second.exists()


def test_active_file_is_protected_from_expiry(tmp_path):
    store = FileStore(tmp_path, ttl_seconds=1, cleanup_interval=60)
    path = store.save_upload(b"active", "reference.wav")
    store.protect(path)
    old = time.time() - 10
    import os
    os.utime(path, (old, old))
    store._reap()
    assert path.exists()
    store.release(path)
    store._reap()
    assert not path.exists()


def test_torch_free_reference_loader_resamples_and_converts_channels(tmp_path):
    from app.inference.onnx_tts_runtime import OnnxTtsRuntime

    path = tmp_path / "reference-16k.wav"
    path.write_bytes(wav_bytes(0.4, sample_rate=16000))
    runtime = object.__new__(OnnxTtsRuntime)
    runtime.codec_meta = {"codec_config": {"sample_rate": 48000, "channels": 2}}
    loaded = runtime._load_reference_audio(path)
    assert loaded.shape[0] == 1
    assert loaded.shape[1] == 2
    assert loaded.shape[2] == 19200


def test_reference_audio_duration_and_readability(tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "min_ref_seconds", 0.2)
    monkeypatch.setattr(settings, "max_ref_seconds", 2.0)
    short = tmp_path / "short.wav"
    short.write_bytes(wav_bytes(0.05))
    assert not validation.validate_reference_audio(str(short)).ok
    valid = tmp_path / "valid.wav"
    valid.write_bytes(wav_bytes(0.4))
    assert validation.validate_reference_audio(str(valid)).ok
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not audio")
    assert not validation.validate_reference_audio(str(broken)).ok
