from __future__ import annotations

from app.config import settings
from app.inference.model_manager import ModelManager


def test_public_model_error_does_not_leak_filesystem_paths(monkeypatch):
    manager = ModelManager()
    monkeypatch.setattr(manager, "_assets_present", lambda: False)

    def fail_download():
        raise FileNotFoundError("/private/path/browser_poc_manifest.json")

    monkeypatch.setattr(manager, "_ensure_assets", fail_download)
    manager._load()
    assert manager.state == "failed"
    assert manager.error
    assert "/private/path" not in manager.error
    assert "missing" in manager.error


def test_public_model_error_includes_only_safe_exception_type(monkeypatch):
    manager = ModelManager()
    monkeypatch.setattr(manager, "_assets_present", lambda: True)

    def incompatible_dependency():
        raise TypeError("unexpected keyword argument at /private/path")

    monkeypatch.setattr(manager, "_ensure_assets", incompatible_dependency)
    manager._load()
    assert manager.state == "failed"
    assert manager.error == (
        "The official ONNX model could not be loaded (TypeError). "
        "See the backend logs for details."
    )
    assert "/private/path" not in manager.error
    assert "unexpected keyword" not in manager.error


def test_kokoro_dependency_error_has_actionable_safe_message(monkeypatch):
    monkeypatch.setattr(settings, "tts_engine", "kokoro")
    manager = ModelManager()
    monkeypatch.setattr(manager, "_assets_present", lambda: True)

    def missing_dependencies():
        raise RuntimeError("Kokoro phonemization dependencies are not installed")

    monkeypatch.setattr(manager, "_ensure_assets", missing_dependencies)
    manager._load()
    assert manager.state == "failed"
    assert "requirements-kokoro.txt" in manager.error


def test_invalid_engine_has_safe_configuration_error(monkeypatch):
    monkeypatch.setattr(settings, "tts_engine", "not-an-engine")
    manager = ModelManager()
    manager._load()
    assert manager.state == "failed"
    assert manager.error == "TTS_ENGINE must be either 'moss' or 'kokoro'."
