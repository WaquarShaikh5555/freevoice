"""API schemas and the verified list of model-supported languages.

The 20 languages below come from the official Hugging Face model-card language
metadata for OpenMOSS/MOSS-TTS-Nano. The source README table omits Hebrew (he),
so the model-card metadata is used as the verified source of truth. Hindi is
intentionally NOT included: it is not in that metadata.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

# code -> display name. Order follows the model-card metadata, with Hebrew
# inserted before Hungarian to match the source table's language grouping.
SUPPORTED_LANGUAGES: dict[str, str] = {
    "zh": "Chinese",
    "en": "English",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "ja": "Japanese",
    "it": "Italian",
    "he": "Hebrew",
    "hu": "Hungarian",
    "ko": "Korean",
    "ru": "Russian",
    "fa": "Persian (Farsi)",
    "ar": "Arabic",
    "pl": "Polish",
    "pt": "Portuguese",
    "cs": "Czech",
    "da": "Danish",
    "sv": "Swedish",
    "el": "Greek",
    "tr": "Turkish",
}


class TtsRequest(BaseModel):
    text: str = Field(..., min_length=1)
    voice: str = Field(..., min_length=1)
    language: str = Field(..., min_length=2, max_length=5)


class JobStatus(BaseModel):
    job_id: str
    status: str
    mode: str
    language: str | None = None
    voice: str | None = None
    created_at: float
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None
    audio_url: str | None = None
    duration_seconds: float | None = None
    sample_rate: int | None = None
    # Queue metadata is measured by the server. Position is the active FIFO
    # position; queue_ahead includes the job currently using the worker.
    queue_position: int | None = None
    queue_ahead: int | None = None
    elapsed_seconds: float | None = None
    processing_seconds: float | None = None
    audio_bytes: int | None = None
    # Real inference metadata. ``progress_percent`` is null when the runtime
    # cannot provide a meaningful percentage (for example, while saving WAV).
    progress_stage: str = "queued"
    progress_message: str = "Waiting for the CPU worker."
    progress_percent: float | None = 0.0
    current_chunk: int | None = None
    total_chunks: int | None = None
    completed_chunks: int | None = None


class JobCreated(JobStatus):
    """Creation responses now include the same real job metadata as polls."""


class VoiceInfo(BaseModel):
    voice: str
    language: str | None = None
    description: str | None = None


class HealthResponse(BaseModel):
    status: str
    model_ready: bool
    model_state: str
    model_error: str | None = None
    clone_worker_ready: bool | None = None
    backend: str
    runtime: str
    uptime_seconds: float
    queue: dict


class CapabilitiesResponse(BaseModel):
    model: dict
    languages: list[dict]
    language_detection: str
    audio_formats: list[str]
    modes: list[str]
    voices: list[VoiceInfo]
    limits: dict
