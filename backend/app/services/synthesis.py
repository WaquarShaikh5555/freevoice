"""Queued synthesis jobs for the selected MOSS or Kokoro runtime.

No placeholder audio is produced here. Every successful job calls the selected
ONNX runtime and verifies that its output is a non-empty WAV file.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from pathlib import Path
from typing import Optional

import soundfile as sf

from app.config import settings
from app.progress import progress_scope, report_progress
from app.inference.model_manager import ModelManager, ModelUnavailable
from app.services.file_store import FileStore
from app.services.job_queue import Job, JobQueue, JobStatus
from app.services.supabase_job_store import (
    CloneClaimLostError,
    SupabaseCloneStore,
    SupabaseJobStoreError,
)
from app.services import validation

logger = logging.getLogger("freevoice.synthesis")


class GenerationError(RuntimeError):
    """An error whose message is safe to return to a client."""


def _request_fingerprint(payload: dict) -> str:
    """Hash the logical request without including temporary file paths."""
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class SynthesisService:
    def __init__(
        self,
        manager: ModelManager,
        store: FileStore,
        job_store: Optional[SupabaseCloneStore] = None,
        external_clone_worker: Optional[bool] = None,
    ) -> None:
        self.manager = manager
        self.store = store
        self.job_store = job_store
        self.external_clone_worker = (
            settings.external_clone_worker if external_clone_worker is None else external_clone_worker
        )
        self.storage_available = job_store is None
        self.queue = JobQueue(
            max_queue=settings.max_queue,
            max_active_per_ip=settings.max_active_per_ip,
            worker_fn=self._run_job,
            retention_seconds=settings.job_ttl_seconds,
            max_queue_wait_seconds=settings.max_queue_wait_seconds,
            persistence=job_store,
            job_loader=self._restore_job,
            external_modes={"clone"} if self.external_clone_worker else set(),
        )

    def start(self) -> None:
        if self.job_store is not None:
            try:
                self.job_store.ping()
                self.storage_available = True
            except Exception:
                self.storage_available = False
                logger.exception("Durable clone storage is unavailable")
        # In external mode this process is only a durable API façade. Starting
        # the in-memory FIFO here would restore rows owned by the daemon and
        # would recreate the cold-start recovery loop we are trying to avoid.
        if self.external_clone_worker:
            return
        self.queue.start()

    def stop(self, *, graceful: bool = False) -> None:
        self.queue.stop(graceful=graceful)

    def clone_worker_ready(self) -> bool:
        """Check actual daemon liveness, not just deployment configuration."""
        if not self.external_clone_worker:
            return True
        if self.job_store is None:
            return False
        checker = getattr(self.job_store, "worker_ready", None)
        if not callable(checker):
            return False
        try:
            return bool(checker())
        except Exception:
            logger.exception("Could not read continuous clone-worker readiness")
            return False

    def require_ready(self) -> None:
        try:
            self.manager.get_runtime()
        except ModelUnavailable as exc:
            raise GenerationError(f"Model is not ready: {exc}") from exc

    def validate_voice(self, voice: str) -> None:
        self.require_ready()
        runtime = self.manager.get_runtime()
        voices = runtime.list_builtin_voices()
        if not any(str(item.get("voice")) == voice for item in voices):
            raise GenerationError(f"Unknown built-in voice '{voice}'. Choose a voice from /voices.")

    def _ensure_clone_storage(self) -> None:
        if self.job_store is None:
            return
        if self.storage_available:
            return
        try:
            self.job_store.ping()
            self.storage_available = True
        except Exception as exc:
            raise GenerationError(
                "Durable clone storage is unavailable. Please try again later; ordinary TTS is unaffected."
            ) from exc

    def _restore_job(self, job: Job, *, reset: bool = True) -> None:
        """Rebuild a recovered clone from its temporary durable reference.

        ``reset=False`` is used after an atomic database claim: the row is
        already processing and its claim/started timestamps must be retained.
        """
        if job.status not in (JobStatus.QUEUED, JobStatus.PROCESSING):
            return
        request = job.request or {}
        reference = job.reference_audio
        if not request.get("text") or reference is None:
            raise GenerationError("The temporary reference recording is unavailable.")
        path = self.store.save_upload(reference, "reference.wav")
        self.store.protect(path)
        # The database still owns the reference until this job reaches a
        # terminal state. The local copy is only for the ONNX loader.
        job.reference_audio = None

        def work() -> dict:
            wait_ready = getattr(self.manager, "wait_ready", None)
            if callable(wait_ready) and not wait_ready(timeout=settings.max_queue_wait_seconds):
                raise GenerationError(
                    "The model is not ready after the backend restart. Please try again."
                )
            return self._generate(
                text=str(request["text"]),
                language=str(request.get("language") or job.language or "en"),
                voice=None,
                reference_path=path,
                reference_transcript=str(request.get("reference_transcript") or ""),
            )

        job.work = work
        job.cleanup = lambda: (self.store.delete(path), self.store.release(path))
        job.audio_path = None
        job.audio_data = None
        if reset:
            job.status = JobStatus.QUEUED
            job.started_at = None
            job.finished_at = None
            job.error = None
            # Keep the old token until the conditional recovery write
            # succeeds. This prevents a concurrent daemon claim from being
            # overwritten by an unconditional clear.
            job._claims_reset = True
            job.update_progress({
                "stage": "queued",
                "message": "Resuming after a backend restart.",
                "percent": 0.0,
                "current_chunk": 0,
                "total_chunks": None,
                "completed_chunks": 0,
            })

    def submit_tts(
        self,
        *,
        text: str,
        language: str,
        voice: str,
        client_ip: str,
        idempotency_key: Optional[str] = None,
    ) -> Job:
        if self.external_clone_worker:
            raise GenerationError(
                "This deployment delegates cloning to a continuous worker. "
                "Use the ordinary TTS backend for built-in voices."
            )
        language_check = validation.validate_language(language)
        if not language_check.ok:
            raise GenerationError(language_check.error or "Unsupported language.")
        text_check = validation.validate_text(text)
        if not text_check.ok:
            raise GenerationError(text_check.error or "Invalid text.")
        self.validate_voice(voice)
        runtime = self.manager.get_runtime()
        supported_languages = getattr(runtime, "supported_languages", None)
        if supported_languages is not None and language not in supported_languages:
            supported = ", ".join(sorted(supported_languages))
            raise GenerationError(f"The selected TTS engine supports only: {supported}.")

        def work() -> dict:
            return self._generate(
                text=text,
                language=language,
                voice=voice,
                reference_path=None,
                reference_transcript="",
            )

        request_fingerprint = _request_fingerprint(
            {"text": text, "language": language, "voice": voice}
        )
        return self.queue.enqueue(
            mode="tts",
            client_ip=client_ip,
            work=work,
            language=language,
            voice=voice,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
        )

    def submit_clone(
        self,
        *,
        text: str,
        language: str,
        reference_path: Path,
        reference_transcript: str,
        client_ip: str,
        idempotency_key: Optional[str] = None,
    ) -> Job:
        # Protect the upload from the expiry reaper while it waits in the queue.
        self.store.protect(reference_path)
        queued = False
        try:
            # Reject an unsupported engine before inspecting the reference so
            # a clone request can never be interpreted as a preset-voice TTS
            # request or hidden behind an unrelated audio validation error.
            if getattr(self.manager, "engine", "moss") == "kokoro":
                raise GenerationError(
                    "Voice cloning requires TTS_ENGINE=moss. "
                    "Kokoro provides built-in English voices only."
                )
            language_check = validation.validate_language(language)
            if not language_check.ok:
                raise GenerationError(language_check.error or "Unsupported language.")
            text_check = validation.validate_text(text)
            if not text_check.ok:
                raise GenerationError(text_check.error or "Invalid text.")
            transcript_check = validation.validate_reference_transcript(reference_transcript)
            if not transcript_check.ok:
                raise GenerationError(transcript_check.error or "Invalid reference transcript.")
            audio_check = validation.validate_reference_audio(str(reference_path))
            if not audio_check.ok:
                raise GenerationError(audio_check.error or "Invalid reference audio.")
            try:
                reference_bytes = reference_path.read_bytes()
                reference_hash = hashlib.sha256(reference_bytes).hexdigest()
            except OSError as exc:
                raise GenerationError("Reference audio could not be read.") from exc
            self._ensure_clone_storage()
            request_fingerprint = _request_fingerprint(
                {
                    "text": text,
                    "language": language,
                    "reference_transcript": reference_transcript,
                    "reference_sha256": reference_hash,
                }
            )
            if self.external_clone_worker:
                if self.job_store is None:
                    raise GenerationError(
                        "The external clone worker requires durable job storage."
                    )
                if not self.clone_worker_ready():
                    raise GenerationError(
                        "The continuous clone worker is not ready. Please try again shortly."
                    )
                # The web function does not need to load the model. Its
                # continuous worker performs this check after loading MOSS.
                if getattr(self.manager, "engine", "moss") != "moss":
                    raise GenerationError(
                        "Voice cloning requires TTS_ENGINE=moss. "
                        "Kokoro provides built-in English voices only."
                    )
            else:
                self.require_ready()
                runtime = self.manager.get_runtime()
                if getattr(runtime, "engine", "moss") != "moss":
                    raise GenerationError(
                        "Voice cloning requires TTS_ENGINE=moss. "
                        "Kokoro provides built-in English voices only."
                    )

            def work() -> dict:
                return self._generate(
                    text=text,
                    language=language,
                    voice=None,
                    reference_path=reference_path,
                    reference_transcript=reference_transcript,
                )

            durable_request = {
                "text": text,
                "language": language,
                "reference_transcript": reference_transcript,
                "reference_sha256": reference_hash,
            }
            try:
                job = self.queue.enqueue(
                    mode="clone",
                    client_ip=client_ip,
                    work=work,
                    language=language,
                    cleanup=lambda: self.store.delete(reference_path),
                    idempotency_key=idempotency_key,
                    request_fingerprint=request_fingerprint,
                    request=durable_request if self.job_store is not None else None,
                    reference_audio=reference_bytes if self.job_store is not None else None,
                )
            except SupabaseJobStoreError as exc:
                raise GenerationError(
                    "Durable clone storage could not save this request. Please try again later."
                ) from exc
            if self.external_clone_worker or job.work is not work:
                # The durable row owns the reference. The web process must not
                # leave a second temporary copy behind, and an idempotent retry
                # must remove the newly uploaded unused reference as before.
                self.store.delete(reference_path)
                self.store.release(reference_path)
            queued = True
            return job
        finally:
            if not queued:
                # Validation, readiness, and queue failures must not leave a
                # reference recording behind.
                self.store.delete(reference_path)
                self.store.release(reference_path)

    def _generate(
        self,
        *,
        text: str,
        language: str,
        voice: Optional[str],
        reference_path: Optional[Path],
        reference_transcript: str,
    ) -> dict:
        runtime = self.manager.get_runtime()
        report_progress(
            stage="preparing",
            message=(
                "Preparing the reference recording and target text."
                if reference_path is not None
                else "Preparing the text for speech."
            ),
            percent=0.0,
            current_chunk=0,
            total_chunks=None,
            completed_chunks=0,
        )
        output_path = self.store.new_wav_path()
        output_paths = {output_path}
        self.store.protect(output_path)
        try:
            supported_languages = getattr(runtime, "supported_languages", None)
            if supported_languages is not None and language not in supported_languages:
                supported = ", ".join(sorted(supported_languages))
                raise GenerationError(f"The selected TTS engine supports only: {supported}.")
            if reference_path is not None and getattr(runtime, "engine", "moss") != "moss":
                raise GenerationError("The selected engine does not support voice cloning.")
            synthesis_options = {
                "text": text,
                "voice": voice,
                "prompt_audio_path": str(reference_path) if reference_path else None,
                "output_audio_path": output_path,
                "prompt_text": reference_transcript or "",
                # Clone references and generated utterances can be long. The
                # incremental codec decoder bounds attention memory instead of
                # materializing the full utterance in one ONNX call.
                "streaming": reference_path is not None,
                "enable_wetext": settings.enable_wetext,
                "enable_normalize_tts_text": settings.enable_normalize_tts_text,
            }
            if getattr(runtime, "engine", "moss") == "kokoro":
                # MOSS detects language from the text. Kokoro is English-only
                # and uses the voice ID to select American or British G2P.
                synthesis_options["language"] = language
            result = runtime.synthesize(**synthesis_options)
            report_progress(
                stage="saving",
                message="Saving and verifying the generated audio file.",
                percent=None,
            )
            generated_path = Path(result.get("audio_path") or output_path)
            if generated_path != output_path:
                # The official runtime normally honors output_audio_path. Keep
                # the store confined to its random temporary directory.
                if not self.store.exists(generated_path):
                    raise GenerationError("The model did not produce an audio file.")
                output_path = generated_path
                output_paths.add(generated_path)
                self.store.protect(generated_path)
            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise GenerationError("The model returned empty audio.")
            info = sf.info(str(output_path))
            if int(info.frames) <= 0 or float(info.duration) <= 0:
                raise GenerationError("The model returned an invalid audio file.")
            self.store.register(output_path)
            return {
                "audio_path": str(output_path),
                "duration_seconds": float(info.duration),
                "sample_rate": int(info.samplerate),
            }
        except GenerationError:
            for path in output_paths:
                self.store.delete(path)
            raise
        except ValueError as exc:
            for path in output_paths:
                self.store.delete(path)
            raise GenerationError(str(exc)) from exc
        except FileNotFoundError as exc:
            for path in output_paths:
                self.store.delete(path)
            raise GenerationError("Reference audio could not be read.") from exc
        except Exception as exc:
            for path in output_paths:
                self.store.delete(path)
            logger.exception("ONNX synthesis failed")
            raise GenerationError("Speech generation failed. Please try again.") from exc
        finally:
            for path in output_paths:
                self.store.release(path)
            # Reference recordings are temporary and are never kept after the
            # inference attempt, including failed attempts.
            if reference_path is not None:
                self.store.delete(reference_path)
                self.store.release(reference_path)

    def run_claimed(self, job: Job) -> None:
        """Execute one row already claimed by the continuous worker.

        This path deliberately bypasses ``JobQueue.start()``: the daemon polls
        for claims itself, while the request-scoped web process never adopts
        executable work for durable rows.
        """
        if self.job_store is None or not job.claim_token:
            raise ValueError("A durable clone claim is required")
        heartbeat = getattr(self.job_store, "heartbeat", None)
        if not callable(heartbeat):
            raise RuntimeError("The durable store does not support claim heartbeats")
        try:
            self._restore_job(job, reset=False)
        except Exception:
            logger.exception("Could not restore claimed clone job %s", job.job_id)
            job.status = JobStatus.FAILED
            job.error = "The temporary reference recording is unavailable. Please try again."
            job.finished_at = time.time()
            job.update_progress({
                "stage": "failed",
                "message": job.error,
                "percent": None,
            })
            try:
                self.queue.persist(job, force=True)
            except CloneClaimLostError:
                logger.warning("Clone claim %s was lost during recovery", job.job_id)
            except Exception:
                logger.exception("Could not persist failed recovery for %s", job.job_id)
            self.queue._cleanup(job)
            return

        stop_heartbeat = threading.Event()
        claim_lost = threading.Event()

        def renew_claim() -> None:
            interval = max(1.0, job.claim_lease_seconds / 3.0)
            while not stop_heartbeat.wait(interval):
                try:
                    heartbeat(job, job.claim_lease_seconds)
                except CloneClaimLostError:
                    claim_lost.set()
                    logger.warning("Clone claim %s was lost", job.job_id)
                    return
                except Exception:
                    logger.exception("Could not renew clone claim for %s", job.job_id)

        heartbeat_thread = threading.Thread(
            target=renew_claim,
            name=f"freevoice-claim-{job.job_id[:8]}",
            daemon=True,
        )
        heartbeat_thread.start()
        try:
            self._run_job(job)
        finally:
            stop_heartbeat.set()
            heartbeat_thread.join(timeout=2.0)
            self.queue._cleanup(job)
        if claim_lost.is_set():
            logger.warning("Clone job %s finished after its claim was lost", job.job_id)

    def _run_job(self, job: Job) -> None:
        try:
            # The runtime reports through this worker-thread-local channel.
            # Progress writes are best-effort and throttled by the queue; the
            # final status/write is forced below.
            def report(update: dict[str, object]) -> None:
                job.update_progress(update)
                try:
                    self.queue.persist(job)
                except Exception:
                    logger.exception("Could not persist progress for %s", job.job_id)

            with progress_scope(report):
                result = job.work()  # type: ignore[misc]
            audio_path = Path(result["audio_path"])
            job.audio_path = str(audio_path)
            job.audio_bytes = audio_path.stat().st_size
            if self.job_store is not None:
                # Save the actual WAV, not a placeholder or a local path that
                # disappears with the container filesystem.
                job.audio_data = audio_path.read_bytes()
            job.duration_seconds = float(result["duration_seconds"])
            job.sample_rate = int(result["sample_rate"])
            job.status = JobStatus.COMPLETED
        except GenerationError as exc:
            job.status = JobStatus.FAILED
            job.error = str(exc)
        except Exception:
            logger.exception("Unexpected job failure")
            job.status = JobStatus.FAILED
            job.error = "Speech generation failed. Please try again."
        finally:
            job.finished_at = time.time()
            if job.status == JobStatus.COMPLETED:
                job.update_progress({
                    "stage": "completed",
                    "message": "Audio is ready to play or download.",
                    "percent": 100.0,
                })
            else:
                job.update_progress({
                    "stage": "failed",
                    "message": "Generation failed. No audio was produced.",
                    "percent": None,
                })
            try:
                self.queue.persist(job, force=True)
            except CloneClaimLostError:
                # Another daemon owns the row now. Do not turn the local
                # result into a failed write or overwrite the newer claim.
                logger.warning("Final update skipped for unclaimed job %s", job.job_id)
            except Exception:
                logger.exception("Could not save final job state for %s", job.job_id)
                if job.status == JobStatus.COMPLETED:
                    # Never report a completed clone whose only audio copy is
                    # on an ephemeral filesystem. Make the failure explicit.
                    job.status = JobStatus.FAILED
                    job.error = "The generated audio could not be saved. Please try again."
                    job.audio_path = None
                    job.audio_bytes = None
                    job.audio_data = None
                    job.finished_at = time.time()
                    job.update_progress({
                        "stage": "failed",
                        "message": job.error,
                        "percent": None,
                    })
                    try:
                        self.queue.persist(job, force=True)
                    except Exception:
                        logger.exception("Could not persist audio-save failure for %s", job.job_id)

    def job_payload(self, job: Job) -> dict:
        now = time.time()
        queue_stats = self.queue.job_stats(job.job_id)
        progress = job.progress_payload()
        finished = job.status in (JobStatus.COMPLETED, JobStatus.FAILED)
        end = job.finished_at or now
        elapsed = max(0.0, (end if finished else now) - job.created_at)
        processing = None
        if job.started_at is not None and (finished or job.status == JobStatus.PROCESSING):
            processing = max(0.0, end - job.started_at) if finished else max(0.0, now - job.started_at)

        audio_bytes = job.audio_bytes if job.status == JobStatus.COMPLETED else None
        local_audio = False
        if job.status == JobStatus.COMPLETED and job.audio_path:
            try:
                audio_bytes = Path(job.audio_path).stat().st_size
                local_audio = True
            except OSError:
                # The expiry reaper may remove a local copy. A durable clone
                # can still serve its Supabase audio blob in that case.
                pass
        audio_available = job.status == JobStatus.COMPLETED and (
            local_audio or audio_bytes is not None
        )

        return {
            "job_id": job.job_id,
            "status": job.status.value,
            "mode": job.mode,
            "language": job.language,
            "voice": job.voice,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "error": job.error,
            "audio_url": f"/audio/{job.job_id}" if audio_available else None,
            "duration_seconds": job.duration_seconds,
            "sample_rate": job.sample_rate,
            "queue_position": queue_stats.get("queue_position"),
            "queue_ahead": queue_stats.get("queue_ahead"),
            "elapsed_seconds": round(elapsed, 3),
            "processing_seconds": round(processing, 3) if processing is not None else None,
            "audio_bytes": audio_bytes,
            "progress_stage": progress["stage"],
            "progress_message": progress["message"],
            "progress_percent": progress["percent"],
            "current_chunk": progress["current_chunk"],
            "total_chunks": progress["total_chunks"],
            "completed_chunks": progress["completed_chunks"],
        }
