"""FreeVoice FastAPI application.

The API intentionally exposes only the operations needed by the Studio. Model
loading and inference run in background/worker threads; request handlers never
perform synchronous ONNX inference.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from app.config import settings
from app.inference.model_manager import ModelManager
from app.schemas import SUPPORTED_LANGUAGES, CapabilitiesResponse, HealthResponse, JobCreated, JobStatus, TtsRequest, VoiceInfo
from app.services import validation
from app.services.file_store import FileStore
from app.services.job_queue import IdempotencyConflictError, QueueFullError
from app.services.supabase_job_store import from_settings
from app.services.synthesis import GenerationError, SynthesisService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("freevoice")
STARTED_AT = time.time()

manager = ModelManager()
store = FileStore(settings.tmp_dir, settings.job_ttl_seconds, settings.cleanup_interval_seconds)
job_store = from_settings(settings)
synthesis = SynthesisService(manager, store, job_store=job_store)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.start()
    manager.start()
    synthesis.start()
    try:
        yield
    finally:
        synthesis.stop()
        store.stop()
        manager.close()


app = FastAPI(title="FreeVoice API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Idempotency-Key"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if request.url.path == "/generate/clone":
        raw_length = request.headers.get("content-length")
        if raw_length and raw_length.isdigit():
            # Multipart overhead is allowed in addition to the audio bytes.
            if int(raw_length) > int(settings.max_upload_mb * 1024 * 1024) + 1024 * 1024:
                response = JSONResponse(status_code=413, content={"detail": "Upload request is too large."})
                response.headers["X-Content-Type-Options"] = "nosniff"
                return response
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def _client_ip(request: Request) -> str:
    # Do not trust forwarding headers by default; deployments can put a trusted
    # proxy in front of the service if per-IP accounting needs proxy addresses.
    return request.client.host if request.client else "unknown"


def _idempotency_key(request: Request) -> str | None:
    value = request.headers.get("Idempotency-Key")
    if value is None:
        return None
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", value):
        raise HTTPException(
            status_code=400,
            detail="Idempotency-Key must contain 8–128 letters, numbers, underscores, or hyphens.",
        )
    return value


def _as_http_error(exc: GenerationError) -> HTTPException:
    message = str(exc)
    if "not ready" in message.lower() or "model is not ready" in message.lower() or "storage" in message.lower():
        return HTTPException(status_code=503, detail=message)
    return HTTPException(status_code=400, detail=message)


def _job_or_404(job_id: str):
    try:
        parsed = uuid.UUID(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Job not found.") from exc
    job = synthesis.queue.get(parsed.hex)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    snapshot = manager.snapshot()
    return HealthResponse(
        status="ok" if snapshot["ready"] else "degraded",
        model_ready=bool(snapshot["ready"]),
        model_state=snapshot["state"],
        model_error=snapshot["error"],
        backend="fastapi",
        runtime=_manager_value("runtime_name", "MOSS-TTS-Nano ONNX CPU"),
        uptime_seconds=max(0.0, time.time() - STARTED_AT),
        queue=synthesis.queue.status_dict(),
    )


def _manager_value(name: str, default):
    value = getattr(manager, name, default)
    return value() if callable(value) else value


def _voice_info(item: dict) -> VoiceInfo:
    language = item.get("language") or item.get("lang")
    if isinstance(language, (list, tuple)):
        language = ", ".join(str(value) for value in language)
    return VoiceInfo(
        voice=str(item["voice"]),
        language=str(language) if language else None,
        description=str(item.get("description")) if item.get("description") else None,
    )


@app.get("/capabilities", response_model=CapabilitiesResponse)
def capabilities() -> CapabilitiesResponse:
    snapshot = manager.snapshot()
    voices = [_voice_info(item) for item in manager.voices()] if snapshot["ready"] else []
    engine = _manager_value("engine", "moss")
    language_codes = _manager_value("supported_languages", None)
    if language_codes is None:
        language_codes = list(SUPPORTED_LANGUAGES)
    return CapabilitiesResponse(
        model={
            "name": _manager_value("model_name", "OpenMOSS/MOSS-TTS-Nano"),
            "inference": _manager_value("runtime_name", "official ONNX CPU runtime"),
            "engine": engine,
            "state": snapshot["state"],
            "ready": bool(snapshot["ready"]),
            # A dedicated clone API can be ready for submissions even while
            # its request-scoped local model is still loading. The continuous
            # worker owns actual inference and recovery.
            "clone_worker_ready": bool(
                settings.external_clone_worker and getattr(manager, "engine", "moss") == "moss"
            ),
            "error": snapshot["error"],
        },
        languages=[
            {"code": code, "name": SUPPORTED_LANGUAGES[code]}
            for code in language_codes
            if code in SUPPORTED_LANGUAGES
        ],
        language_detection=(
            "English only; the Kokoro voice selects American or British pronunciation"
            if engine == "kokoro"
            else "automatic from text; the selector validates the requested language"
        ),
        audio_formats=sorted(validation.ALLOWED_EXTENSIONS),
        modes=["tts"] if engine == "kokoro" else ["tts", "clone"],
        voices=voices,
        limits={
            "max_text_chars": settings.max_text_chars,
            "max_upload_mb": settings.max_upload_mb,
            "min_reference_seconds": settings.min_ref_seconds,
            "max_reference_seconds": settings.max_ref_seconds,
            "max_queue": settings.max_queue,
            "max_active_per_ip": settings.max_active_per_ip,
            "max_queue_wait_seconds": settings.max_queue_wait_seconds,
            "worker_count": 1,
        },
    )


@app.get("/voices", response_model=list[VoiceInfo])
def voices() -> list[VoiceInfo]:
    snapshot = manager.snapshot()
    if not snapshot["ready"]:
        raise HTTPException(status_code=503, detail=snapshot["error"] or "Model is loading; voices are not available yet.")
    return [_voice_info(item) for item in manager.voices()]


@app.post("/generate/tts", status_code=202, response_model=JobCreated)
def generate_tts(body: TtsRequest, request: Request):
    try:
        job = synthesis.submit_tts(
            text=body.text,
            language=body.language,
            voice=body.voice,
            client_ip=_client_ip(request),
            idempotency_key=_idempotency_key(request),
        )
    except GenerationError as exc:
        raise _as_http_error(exc) from exc
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except QueueFullError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    return synthesis.job_payload(job)


@app.post("/generate/clone", status_code=202, response_model=JobCreated)
async def generate_clone(
    request: Request,
    reference_audio: UploadFile = File(...),
    reference_transcript: str = Form(""),
    text: str = Form(""),
    language: str = Form(""),
    consent: bool = Form(...),
):
    if not consent:
        await reference_audio.close()
        raise HTTPException(
            status_code=400,
            detail="You must confirm that you own this voice or have explicit permission to clone it.",
        )
    name_check = validation.validate_upload_name(reference_audio.filename or "", reference_audio.content_type or "")
    if not name_check.ok:
        await reference_audio.close()
        raise HTTPException(status_code=400, detail=name_check.error)
    max_bytes = int(settings.max_upload_mb * 1024 * 1024)
    data = await reference_audio.read(max_bytes + 1)
    await reference_audio.close()
    size_check = validation.validate_upload_size(len(data))
    if not size_check.ok:
        raise HTTPException(status_code=400, detail=size_check.error)
    reference_path = store.save_upload(data, reference_audio.filename or "reference.wav")
    try:
        job = synthesis.submit_clone(
            text=text,
            language=language,
            reference_path=reference_path,
            reference_transcript=reference_transcript,
            client_ip=_client_ip(request),
            idempotency_key=_idempotency_key(request),
        )
    except GenerationError as exc:
        store.delete(reference_path)
        raise _as_http_error(exc) from exc
    except IdempotencyConflictError as exc:
        store.delete(reference_path)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except QueueFullError as exc:
        store.delete(reference_path)
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except Exception:
        store.delete(reference_path)
        raise
    return synthesis.job_payload(job)


@app.get("/jobs/{job_id}", response_model=JobStatus)
def job_status(job_id: str):
    return synthesis.job_payload(_job_or_404(job_id))


@app.get("/audio/{job_id}")
def generated_audio(job_id: str):
    job = _job_or_404(job_id)
    if job.status.value != "completed":
        raise HTTPException(status_code=404, detail="Audio is not available for this job.")
    headers = {
        "Cache-Control": "private, no-store",
        "Content-Disposition": f'inline; filename="freevoice-{job.job_id}.wav"',
    }
    if job.audio_path and store.exists(Path(job.audio_path)):
        return FileResponse(Path(job.audio_path), media_type="audio/wav", headers=headers)
    if synthesis.job_store is not None:
        audio = synthesis.job_store.audio(job.job_id)
        if audio:
            return Response(content=audio, media_type="audio/wav", headers=headers)
    raise HTTPException(status_code=404, detail="Audio has expired or is unavailable.")
