"""Durable, private persistence for temporary voice-clone jobs.

The inference service remains the only writer. Supabase Postgres is used as a
small job journal and temporary WAV/reference blob store; row level security is
enabled in the migration and there are deliberately no public policies. The
service-role key is server-side only.

This module uses the Supabase REST API directly so the inference container does
not need a second Python HTTP dependency. All blob values are base64 text in
Postgres; reference blobs are removed on terminal jobs and generated WAVs are
removed after the configured retention period.
"""
from __future__ import annotations

import base64
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from app.services.job_queue import IdempotencyConflictError, Job, JobStatus

logger = logging.getLogger("freevoice.supabase_jobs")


class SupabaseJobStoreError(RuntimeError):
    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SupabaseCloneStore:
    """A service-role-only repository for clone job rows.

    ``create`` returns an existing job when a concurrent idempotent request
    wins the unique-key race. Callers must compare its fingerprint and use the
    returned job rather than starting a second inference worker.
    """

    def __init__(
        self,
        *,
        url: str,
        service_role_key: str,
        table: str = "freevoice_clone_jobs",
        ttl_seconds: int = 3600,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not url.strip() or not service_role_key.strip():
            raise ValueError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
        if not table.replace("_", "").isalnum():
            raise ValueError("Invalid Supabase job table name")
        self._url = url.rstrip("/")
        self._key = service_role_key.strip()
        self._table = table
        self._ttl = max(60, int(ttl_seconds))
        self._timeout = max(5.0, float(timeout_seconds))

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        headers = {
            "apikey": self._key,
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json",
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[dict[str, Any]] = None,
        query: Optional[dict[str, str]] = None,
        prefer: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        url = f"{self._url}{path}"
        if query:
            url += "?" + urlencode(query)
        data = None
        headers = self._headers(json_body=payload is not None)
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if prefer:
            headers["Prefer"] = prefer
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=timeout or self._timeout) as response:
                raw = response.read()
                if not raw:
                    return None
                return json.loads(raw)
        except HTTPError as exc:
            # Do not include response bodies in logs/errors: they can contain
            # request values or infrastructure details.
            raise SupabaseJobStoreError(
                f"Supabase request failed with HTTP {exc.code}.",
                status_code=exc.code,
            ) from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise SupabaseJobStoreError("Supabase could not be reached or returned invalid JSON.") from exc

    @staticmethod
    def _iso(timestamp: float) -> str:
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()

    @staticmethod
    def _b64(data: Optional[bytes]) -> Optional[str]:
        return base64.b64encode(data).decode("ascii") if data is not None else None

    @staticmethod
    def _unb64(value: Optional[str]) -> Optional[bytes]:
        if value is None:
            return None
        try:
            return base64.b64decode(value, validate=True)
        except (ValueError, TypeError) as exc:
            raise SupabaseJobStoreError("Supabase returned invalid temporary audio data.") from exc

    @staticmethod
    def _number(row: dict[str, Any], key: str) -> Optional[float]:
        value = row.get(key)
        return float(value) if value is not None else None

    @staticmethod
    def _integer(row: dict[str, Any], key: str) -> Optional[int]:
        value = row.get(key)
        return int(value) if value is not None else None

    def _metadata(self, job: Job, *, include_request: bool = False) -> dict[str, Any]:
        request = job.request or {}
        now = time.time()
        terminal = job.status in (JobStatus.COMPLETED, JobStatus.FAILED)
        payload: dict[str, Any] = {
            "client_ip": job.client_ip,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "status": job.status.value,
            "language": job.language,
            "voice": job.voice,
            "error": job.error,
            "audio_bytes": job.audio_bytes,
            "duration_seconds": job.duration_seconds,
            "sample_rate": job.sample_rate,
            "progress_stage": job.progress_stage,
            "progress_message": job.progress_message,
            "progress_percent": job.progress_percent,
            "current_chunk": job.current_chunk,
            "total_chunks": job.total_chunks,
            "completed_chunks": job.completed_chunks,
            "idempotency_key": job.idempotency_key,
            "request_fingerprint": job.request_fingerprint,
            "updated_at": now,
            # Active rows are never pruned by expires_at. Terminal rows use
            # their real finish time, so retries cannot extend retention.
            "expires_at": self._iso((job.finished_at or now) + self._ttl),
        }
        if include_request:
            payload.update({
                "target_text": request.get("text"),
                "reference_transcript": request.get("reference_transcript"),
                "reference_sha256": request.get("reference_sha256"),
                "reference_audio": self._b64(job.reference_audio),
            })
        if job.audio_data is not None:
            payload["audio_data"] = self._b64(job.audio_data)
        if terminal and include_request is False:
            # A terminal row no longer needs the reference or target prompt.
            # Keep the fingerprint for safe idempotent retries.
            payload.update({
                "target_text": None,
                "reference_transcript": None,
                "reference_sha256": None,
                "reference_audio": None,
            })
        return payload

    def _row_to_job(self, row: dict[str, Any]) -> Job:
        status = JobStatus(str(row["status"]))
        active = status in (JobStatus.QUEUED, JobStatus.PROCESSING)
        request = None
        reference_audio = None
        if active:
            request = {
                "text": row.get("target_text") or "",
                "language": row.get("language"),
                "reference_transcript": row.get("reference_transcript") or "",
                "reference_sha256": row.get("reference_sha256"),
            }
            reference_audio = self._unb64(row.get("reference_audio"))
        return Job(
            job_id=str(row["id"]),
            mode="clone",
            client_ip=str(row.get("client_ip") or "unknown"),
            created_at=float(row["created_at"]),
            started_at=self._number(row, "started_at"),
            finished_at=self._number(row, "finished_at"),
            status=status,
            language=row.get("language"),
            voice=row.get("voice"),
            error=row.get("error"),
            audio_bytes=self._integer(row, "audio_bytes"),
            duration_seconds=self._number(row, "duration_seconds"),
            sample_rate=self._integer(row, "sample_rate"),
            idempotency_key=row.get("idempotency_key"),
            request_fingerprint=row.get("request_fingerprint"),
            progress_stage=row.get("progress_stage") or "queued",
            progress_message=row.get("progress_message") or "Waiting for the CPU worker.",
            progress_percent=self._number(row, "progress_percent"),
            current_chunk=self._integer(row, "current_chunk"),
            total_chunks=self._integer(row, "total_chunks"),
            completed_chunks=self._integer(row, "completed_chunks"),
            request=request,
            reference_audio=reference_audio,
        )

    def ping(self) -> None:
        self._request("GET", f"/rest/v1/{self._table}", query={"select": "id", "limit": "1"})

    def get(self, job_id: str) -> Optional[Job]:
        rows = self._request(
            "GET",
            f"/rest/v1/{self._table}",
            query={"id": f"eq.{job_id}", "select": "*", "limit": "1"},
        ) or []
        return self._row_to_job(rows[0]) if rows else None

    def find_idempotent(self, client_ip: str, key: str) -> Optional[Job]:
        rows = self._request(
            "GET",
            f"/rest/v1/{self._table}",
            query={
                "client_ip": f"eq.{client_ip}",
                "idempotency_key": f"eq.{key}",
                "select": "*",
                "limit": "1",
            },
        ) or []
        return self._row_to_job(rows[0]) if rows else None

    def list_active(self) -> list[Job]:
        # Filtering in SQL keeps the startup recovery bounded to unfinished
        # jobs. The values are fixed enum members, not user input.
        status = quote("in.(queued,processing)", safe="().,")
        rows = self._request(
            "GET",
            f"/rest/v1/{self._table}",
            query={"status": status, "order": "created_at.asc", "select": "*"},
        ) or []
        return [self._row_to_job(row) for row in rows]

    def create(self, job: Job) -> Optional[Job]:
        """Insert a job, or return the winner of an idempotency race."""
        payload = {"id": job.job_id, **self._metadata(job, include_request=True)}
        try:
            self._request(
                "POST",
                f"/rest/v1/{self._table}",
                payload=payload,
                prefer="return=representation",
                timeout=max(self._timeout, 60.0),
            )
            return None
        except SupabaseJobStoreError as exc:
            if exc.status_code != 409:
                raise
        # A unique idempotency key or an extremely unlikely UUID collision
        # won the race. Never start a second job in that case.
        existing = None
        if job.idempotency_key:
            existing = self.find_idempotent(job.client_ip, job.idempotency_key)
        if existing is None:
            existing = self.get(job.job_id)
        if existing is None:
            raise SupabaseJobStoreError("Supabase rejected the clone job insert.")
        if existing.request_fingerprint != job.request_fingerprint:
            raise IdempotencyConflictError(
                "This idempotency key was already used for a different request. "
                "Use a new key for a new generation."
            )
        return existing

    def update(self, job: Job) -> None:
        payload = self._metadata(job)
        self._request(
            "PATCH",
            f"/rest/v1/{self._table}",
            payload=payload,
            query={"id": f"eq.{job.job_id}"},
            prefer="return=minimal",
            timeout=max(self._timeout, 60.0) if job.audio_data is not None else self._timeout,
        )
        if job.audio_data is not None:
            # The database now owns a durable copy; do not retain a second
            # large bytes object in the in-memory job.
            job.audio_data = None

    def audio(self, job_id: str) -> Optional[bytes]:
        rows = self._request(
            "GET",
            f"/rest/v1/{self._table}",
            query={"id": f"eq.{job_id}", "select": "audio_data", "limit": "1"},
        ) or []
        if not rows:
            return None
        return self._unb64(rows[0].get("audio_data"))

    def prune(self, cutoff: float) -> None:
        self._request(
            "DELETE",
            f"/rest/v1/{self._table}",
            query={
                "expires_at": f"lt.{self._iso(cutoff)}",
                "status": quote("in.(completed,failed)", safe="().,"),
            },
            prefer="return=minimal",
        )


def from_settings(settings: Any) -> Optional[SupabaseCloneStore]:
    """Build the optional store without making Supabase a local-test dependency."""
    url = getattr(settings, "supabase_url", "")
    key = getattr(settings, "supabase_service_role_key", "")
    if not url or not key:
        return None
    return SupabaseCloneStore(
        url=url,
        service_role_key=key,
        table=getattr(settings, "supabase_job_table", "freevoice_clone_jobs"),
        ttl_seconds=getattr(settings, "job_ttl_seconds", 3600),
    )
