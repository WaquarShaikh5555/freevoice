from __future__ import annotations

import huggingface_hub

from app.inference.onnx_tts_runtime import _snapshot_download_repo


def test_snapshot_download_uses_supported_local_dir_arguments(tmp_path, monkeypatch):
    calls = []

    def snapshot_download(repo_id, *, local_dir, allow_patterns):
        calls.append(
            {
                "repo_id": repo_id,
                "local_dir": local_dir,
                "allow_patterns": allow_patterns,
            }
        )
        return local_dir

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot_download)

    _snapshot_download_repo(
        repo_id="OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX",
        local_dir=tmp_path / "models",
        allow_patterns=("*.onnx", "*.json"),
    )

    assert calls == [
        {
            "repo_id": "OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX",
            "local_dir": str(tmp_path / "models"),
            "allow_patterns": ["*.onnx", "*.json"],
        }
    ]
