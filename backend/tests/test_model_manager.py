from __future__ import annotations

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
