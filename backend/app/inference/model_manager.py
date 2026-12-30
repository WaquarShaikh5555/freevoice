"""Lifecycle manager for the official MOSS-TTS-Nano ONNX runtime.

The model is downloaded once into MODEL_DIR, then a single runtime is shared by
all queued jobs. No generation endpoint ever downloads or constructs a model.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from app.config import settings

logger = logging.getLogger("freevoice.model")


class ModelUnavailable(RuntimeError):
    pass


class ModelManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._runtime = None
        self._state = "unloaded"
        self._error: Optional[str] = None
        self._loaded_at: Optional[float] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def state(self) -> str:
        return self._state

    @property
    def error(self) -> Optional[str]:
        return self._error

    @property
    def loaded_at(self) -> Optional[float]:
        return self._loaded_at

    def start(self) -> None:
        """Start one background load; never block FastAPI startup on downloads."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._state = "loading"
            self._error = None
            self._thread = threading.Thread(target=self._load, name="freevoice-model-load", daemon=True)
            self._thread.start()

    def wait_ready(self, timeout: float = 0.0) -> bool:
        return self._ready.wait(timeout)

    def get_runtime(self):
        if not self._ready.is_set() or self._runtime is None:
            raise ModelUnavailable(self._error or "Model is not ready yet.")
        return self._runtime

    def snapshot(self) -> dict:
        return {
            "state": self._state,
            "ready": self._ready.is_set(),
            "error": self._error,
            "loaded_at": self._loaded_at,
        }

    def _load(self) -> None:
        try:
            self._state = "downloading" if not self._assets_present() else "loading"
            model_dir = self._ensure_assets()
            self._state = "loading"
            # Import lazily so the API can start and report readiness while the
            # relatively large ONNX Runtime model sessions are being created.
            from .onnx_tts_runtime import OnnxTtsRuntime

            runtime = OnnxTtsRuntime(
                model_dir=model_dir,
                thread_count=settings.cpu_threads,
                output_dir=settings.tmp_dir,
                execution_provider="cpu",
            )
            # Warm up the same path used by real requests. This catches missing
            # tokenizer/graphs before the backend reports itself ready.
            runtime.warmup()
            with self._lock:
                self._runtime = runtime
                self._loaded_at = time.time()
                self._state = "ready"
                self._error = None
                self._ready.set()
            logger.info("MOSS-TTS-Nano ONNX runtime ready")
        except Exception as exc:
            logger.exception("Model loading failed")
            with self._lock:
                self._runtime = None
                self._state = "failed"
                # Keep downstream exception text (which can contain signed URLs
                # or local paths) in logs only. Public clients get a safe,
                # actionable category instead.
                error_name = type(exc).__name__
                if "Connect" in error_name or "LocalEntryNotFound" in error_name or "HTTP" in error_name:
                    self._error = "Hugging Face model download failed. Check network access and restart the backend."
                elif isinstance(exc, FileNotFoundError):
                    self._error = "The official ONNX manifest or weights are missing. Check MODEL_DIR and restart the backend."
                else:
                    self._error = "The official ONNX model could not be loaded. See the backend logs for details."
                logger.debug("Model loading exception category: %s", error_name)
                self._ready.clear()

    def _assets_present(self) -> bool:
        try:
            from .onnx_tts_runtime import _find_manifest_path

            return _find_manifest_path(Path(settings.model_dir)) is not None
        except Exception:
            return False

    def _ensure_assets(self) -> Path:
        """Use the upstream downloader, with FreeVoice's repo overrides."""
        from . import onnx_tts_runtime as upstream

        model_dir = Path(settings.model_dir).expanduser().resolve()
        if upstream._find_manifest_path(model_dir) is not None:
            return model_dir

        # The official helper downloads both repositories and normalizes their
        # directory layout. Repo IDs are module constants in upstream, so set
        # them from our explicit configuration before calling it.
        upstream.DEFAULT_BROWSER_ONNX_TTS_REPO_ID = settings.model_repo_tts
        upstream.DEFAULT_BROWSER_ONNX_CODEC_REPO_ID = settings.model_repo_codec
        upstream.DEFAULT_BROWSER_ONNX_TTS_REPO_URL = f"https://huggingface.co/{settings.model_repo_tts}"
        upstream.DEFAULT_BROWSER_ONNX_CODEC_REPO_URL = f"https://huggingface.co/{settings.model_repo_codec}"
        if settings.hf_token:
            # huggingface_hub reads HF_TOKEN; never log or return the token.
            os.environ["HF_TOKEN"] = settings.hf_token
        upstream._download_default_browser_onnx_assets(model_dir)
        if upstream._find_manifest_path(model_dir) is None:
            raise FileNotFoundError(
                f"ONNX assets were downloaded but no browser_poc_manifest.json was found in {model_dir}"
            )
        return model_dir

    def voices(self) -> list[dict]:
        runtime = self.get_runtime()
        return runtime.list_builtin_voices()

    def close(self) -> None:
        # ONNX Runtime sessions are process-lifetime resources. There is no
        # expensive model reload on request, and no action is needed here.
        self._ready.clear()
