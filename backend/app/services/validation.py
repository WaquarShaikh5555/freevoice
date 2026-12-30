"""Strict input validation for uploads, text and reference audio.

These checks protect the resource-limited CPU backend from abusive input. The reference
audio requirements reflect what MOSS-TTS-Nano can actually consume: it resamples
to 48 kHz and downmixes/upmixes to its channel count. We use soundfile to read
WAV, FLAC, OGG, and MP3 (the decoders verified in the backend environment) and
reject anything that cannot be decoded.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import soundfile as sf

from app.config import settings
from app.schemas import SUPPORTED_LANGUAGES

# Keep this list aligned with the actual SoundFile/libsndfile decoders used by
# the reference loader. Microphone WebM/MP4 recordings are converted to WAV in
# the browser before upload; they are not advertised as direct backend formats.
ALLOWED_EXTENSIONS = {".wav", ".flac", ".ogg", ".mp3"}

_CLEAN_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass
class TextCheck:
    ok: bool
    error: str | None = None


def validate_language(language: str) -> TextCheck:
    if language not in SUPPORTED_LANGUAGES:
        return TextCheck(
            ok=False,
            error=(
                f"Unsupported language '{language}'. "
                f"Supported: {', '.join(sorted(SUPPORTED_LANGUAGES))}. "
                "Hindi is not supported by this model."
            ),
        )
    return TextCheck(ok=True)


def validate_text(text: str, *, max_chars: int | None = None) -> TextCheck:
    max_chars = max_chars or settings.max_text_chars
    if not text or not text.strip():
        return TextCheck(ok=False, error="Text must not be empty.")
    if len(text) > max_chars:
        return TextCheck(ok=False, error=f"Text is too long (max {max_chars} characters).")
    if _CLEAN_RE.search(text):
        return TextCheck(ok=False, error="Text contains invalid control characters.")
    return TextCheck(ok=True)


def validate_reference_transcript(transcript: str) -> TextCheck:
    if not transcript or not transcript.strip():
        return TextCheck(ok=False, error="Reference transcript must not be empty.")
    if len(transcript) > settings.max_text_chars:
        return TextCheck(ok=False, error="Reference transcript is too long.")
    return TextCheck(ok=True)


def validate_upload_size(size_bytes: int) -> TextCheck:
    limit = int(settings.max_upload_mb * 1024 * 1024)
    if size_bytes <= 0:
        return TextCheck(ok=False, error="Uploaded file is empty.")
    if size_bytes > limit:
        return TextCheck(ok=False, error=f"Upload too large (max {settings.max_upload_mb:.0f} MB).")
    return TextCheck(ok=True)


def validate_upload_name(filename: str, content_type: str = "") -> TextCheck:
    extension = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    allowed_types = {
        "audio/wav", "audio/x-wav", "audio/wave", "audio/flac", "audio/ogg",
        "audio/mpeg", "application/ogg",
    }
    if extension not in ALLOWED_EXTENSIONS and content_type.lower() not in allowed_types:
        return TextCheck(ok=False, error="Unsupported audio type. Use WAV, FLAC, OGG, or MP3.")
    return TextCheck(ok=True)


def validate_reference_audio(path: str) -> TextCheck:
    """Decode the audio and enforce duration + readability constraints."""
    try:
        info = sf.info(path)
    except Exception as exc:
        return TextCheck(ok=False, error=f"Cannot read audio file: {exc}")
    duration = float(getattr(info, "duration", 0.0) or 0.0)
    if duration <= 0:
        return TextCheck(ok=False, error="Audio file has no detectable duration.")
    if duration < settings.min_ref_seconds:
        return TextCheck(ok=False, error=f"Reference audio is too short (min {settings.min_ref_seconds:.0f}s).")
    if duration > settings.max_ref_seconds:
        return TextCheck(ok=False, error=f"Reference audio is too long (max {settings.max_ref_seconds:.0f}s).")
    return TextCheck(ok=True)
