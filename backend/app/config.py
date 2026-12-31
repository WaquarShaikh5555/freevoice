"""FreeVoice backend configuration (environment-driven).

All limits are operational safeguards for free-tier CPU hosting. They are
configurable via environment variables; see docs/DEPLOYMENT.md.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


@dataclass
class Settings:
    # Model assets (downloaded on first start from Hugging Face).
    model_dir: Path = field(default_factory=lambda: Path(_env_str("MODEL_DIR", str(BACKEND_DIR / "models"))))
    model_repo_tts: str = field(default_factory=lambda: _env_str("MODEL_REPO_TTS", "OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX"))
    model_repo_codec: str = field(default_factory=lambda: _env_str("MODEL_REPO_CODEC", "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX"))
    # MOSS remains the default so multilingual generation and cloning keep
    # their existing behavior. Kokoro is an opt-in English built-in engine.
    tts_engine: str = field(default_factory=lambda: _env_str("TTS_ENGINE", "moss").lower())
    kokoro_model_dir: Path = field(
        default_factory=lambda: Path(
            _env_str(
                "KOKORO_MODEL_DIR",
                str(Path(_env_str("MODEL_DIR", str(BACKEND_DIR / "models"))) / "kokoro"),
            )
        )
    )
    hf_token: str = field(default_factory=lambda: _env_str("HF_TOKEN", ""))
    cpu_threads: int = field(default_factory=lambda: _env_int("CPU_THREADS", 4))
    enable_wetext: bool = field(default_factory=lambda: _env_bool("ENABLE_WETEXT", False))
    # Match the official ONNX demo by leaving the robust normalizer off unless
    # explicitly enabled. It is Chinese-oriented and can append Chinese
    # punctuation to English prompts when WeText is disabled.
    enable_normalize_tts_text: bool = field(
        default_factory=lambda: _env_bool("ENABLE_NORMALIZE_TTS_TEXT", False)
    )

    # Temporary file storage.
    tmp_dir: Path = field(default_factory=lambda: Path(_env_str("TMP_DIR", str(BACKEND_DIR / "tmp"))))
    job_ttl_seconds: int = field(default_factory=lambda: _env_int("JOB_TTL_SECONDS", 3600))
    cleanup_interval_seconds: int = field(default_factory=lambda: _env_int("CLEANUP_INTERVAL_SECONDS", 60))

    # Optional server-side durable journal for clone jobs. Kokoro/TTS does not
    # require these values; the MOSS deployment sets them to keep status and
    # generated WAVs available after a container restart.
    supabase_url: str = field(default_factory=lambda: _env_str("SUPABASE_URL", ""))
    supabase_service_role_key: str = field(default_factory=lambda: _env_str("SUPABASE_SERVICE_ROLE_KEY", ""))
    supabase_job_table: str = field(default_factory=lambda: _env_str("SUPABASE_JOB_TABLE", "freevoice_clone_jobs"))
    # Vercel container functions are request-scoped and may be replaced between
    # requests.  The public clone API can therefore delegate inference to a
    # continuous daemon while retaining local TTS support on the same image.
    external_clone_worker: bool = field(
        default_factory=lambda: _env_bool("FREEVOICE_EXTERNAL_CLONE_WORKER", False)
    )

    # Request limits (free-tier protection).
    max_text_chars: int = field(default_factory=lambda: _env_int("MAX_TEXT_CHARS", 1000))
    max_upload_mb: float = field(default_factory=lambda: _env_float("MAX_UPLOAD_MB", 10.0))
    min_ref_seconds: float = field(default_factory=lambda: _env_float("MIN_REF_SECONDS", 2.0))
    max_ref_seconds: float = field(default_factory=lambda: _env_float("MAX_REF_SECONDS", 60.0))
    max_queue: int = field(default_factory=lambda: _env_int("MAX_QUEUE", 10))
    max_active_per_ip: int = field(default_factory=lambda: _env_int("MAX_ACTIVE_PER_IP", 3))
    max_queue_wait_seconds: int = field(default_factory=lambda: _env_int("MAX_QUEUE_WAIT_SECONDS", 300))
    # Lease used by the continuous durable clone worker. It is renewed while
    # inference is active; stale claims can then be recovered after a crash.
    clone_claim_lease_seconds: int = field(
        default_factory=lambda: max(60, _env_int("CLONE_CLAIM_LEASE_SECONDS", 300))
    )

    # CORS: comma-separated allowed origins.
    cors_origins: list[str] = field(
        default_factory=lambda: [
            origin.strip()
            for origin in _env_str(
                "CORS_ORIGINS",
                "https://voice.eternalz.me",
            ).split(",")
            if origin.strip()
        ]
    )

    port: int = field(default_factory=lambda: _env_int("PORT", 7860))


settings = Settings()
