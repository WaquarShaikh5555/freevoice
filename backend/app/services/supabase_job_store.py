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

# Status polling must not download the temporary reference or generated WAV
# blobs. Recovery explicitly opts into the reference column; audio downloads
# use the dedicated audio() query below.
_JOB_METADATA_COLUMNS = (
    "id,client_ip,created_at,started_at,finished_at,status,language,voice,error,"
    "audio_bytes,duration_seconds,sample_rate,progress_stage,progress_message,"
    "progress_percent,current_chunk,total_chunks,completed_chunks,idempotency_key,"
    "request_fingerprint,target_text,reference_transcript,reference_sha256,"
    "updated_at,expires_at,claim_token,claim_expires_at"
)


class SupabaseJobStoreError(RuntimeError):
    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class CloneClaimLostError(SupabaseJobStoreError):
    """Another worker owns the row now; the stale writer must not update it."""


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

    @staticmethod
    def _timestamp(row: dict[str, Any], key: str) -> Optional[float]:
        value = row.get(key)
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        except ValueError as exc:
            raise SupabaseJobStoreError("Supabase returned an invalid claim timestamp.") from exc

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
        if terminal or job._claims_reset:
            # A terminal row must not remain claimable by a stale worker. A
            # local recovery explicitly releases an expired legacy claim.
            payload.update({"claim_token": None, "claim_expires_at": None})
        elif job.claim_token:
            # Metadata writes and claim heartbeats renew the lease. The
            # conditional UPDATE in update()/heartbeat() protects ownership.
            payload.update({
                "claim_token": job.claim_token,
                "claim_expires_at": self._iso(now + max(60, job.claim_lease_seconds)),
            })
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
            claim_token=row.get("claim_token"),
            claim_expires_at=self._timestamp(row, "claim_expires_at"),
            progress_stage=row.get("progress_stage") or "queued",
            progress_message=row.get("progress_message") or "Waiting for the CPU worker.",
            progress_percent=self._number(row, "progress_percent"),
            current_chunk=self._integer(row, "current_chunk"),
            total_chunks=self._integer(row, "total_chunks"),
            completed_chunks=self._integer(row, "completed_chunks"),
            request=request,
            reference_audio=reference_audio,
        )

    @staticmethod
    def _select(*, include_reference: bool) -> str:
        return _JOB_METADATA_COLUMNS + (",reference_audio" if include_reference else "")

    def ping(self) -> None:
        self._request("GET", f"/rest/v1/{self._table}", query={"select": "id", "limit": "1"})

    def get(self, job_id: str, *, include_reference: bool = True) -> Optional[Job]:
        rows = self._request(
            "GET",
            f"/rest/v1/{self._table}",
            query={"id": f"eq.{job_id}", "select": self._select(include_reference=include_reference), "limit": "1"},
        ) or []
        return self._row_to_job(rows[0]) if rows else None

    def get_metadata(self, job_id: str) -> Optional[Job]:
        """Read status without transferring temporary audio blobs."""
        return self.get(job_id, include_reference=False)

    def find_idempotent(self, client_ip: str, key: str, *, include_reference: bool = True) -> Optional[Job]:
        rows = self._request(
            "GET",
            f"/rest/v1/{self._table}",
            query={
                "client_ip": f"eq.{client_ip}",
                "idempotency_key": f"eq.{key}",
                "select": self._select(include_reference=include_reference),
                "limit": "1",
            },
        ) or []
        return self._row_to_job(rows[0]) if rows else None

    def find_idempotent_metadata(self, client_ip: str, key: str) -> Optional[Job]:
        return self.find_idempotent(client_ip, key, include_reference=False)

    def list_active(self) -> list[Job]:
        # Filtering in SQL keeps the startup recovery bounded to unfinished
        # jobs. The values are fixed enum members, not user input.
        status = quote("in.(queued,processing)", safe="().,")
        rows = self._request(
            "GET",
            f"/rest/v1/{self._table}",
            query={"status": status, "order": "created_at.asc", "select": self._select(include_reference=True)},
        ) or []
        return [self._row_to_job(row) for row in rows]

    def claim_next(self, worker_token: str, lease_seconds: int) -> Optional[Job]:
        """Atomically claim the oldest queued or expired processing row.

        The database function uses ``FOR UPDATE SKIP LOCKED`` so two daemon
        instances cannot execute the same row. A processing row without a
        lease is recoverable only after the legacy lease interval has elapsed.
        """
        if not worker_token:
            raise ValueError("A worker claim token is required")
        rows = self._request(
            "POST",
            "/rest/v1/rpc/claim_freevoice_clone_job",
            payload={
                "p_worker_token": worker_token,
                "p_lease_seconds": max(60, int(lease_seconds)),
                "p_now": time.time(),
            },
            prefer="return=representation",
            timeout=max(self._timeout, 60.0),
        ) or []
        if not rows:
            return None
        claimed = self._row_to_job(rows[0])
        claimed.claim_lease_seconds = max(60, int(lease_seconds))
        return claimed

    def heartbeat(self, job: Job, lease_seconds: int) -> None:
        """Renew one claimed row without rewriting its request or audio."""
        if not job.claim_token:
            return
        expires_at = time.time() + max(60, int(lease_seconds))
        with job._claim_lock:
            rows = self._request(
                "PATCH",
                f"/rest/v1/{self._table}",
                payload={
                    "claim_expires_at": self._iso(expires_at),
                    "updated_at": time.time(),
                },
                query={
                    "id": f"eq.{job.job_id}",
                    "claim_token": f"eq.{job.claim_token}",
                    "select": "id",
                },
                prefer="return=representation",
            ) or []
            if not rows:
                raise CloneClaimLostError("The durable clone claim was lost.")
            job.claim_expires_at = expires_at

    def worker_heartbeat(
        self,
        worker_id: str,
        *,
        state: str,
        model_ready: bool,
        error: Optional[str] = None,
    ) -> None:
        """Publish liveness for the API without exposing infrastructure details."""
        now = time.time()
        self._request(
            "POST",
            "/rest/v1/freevoice_clone_worker_status",
            payload={
                "id": worker_id,
                "heartbeat_at": now,
                "state": state,
                "model_ready": bool(model_ready),
                "error": error,
                "updated_at": now,
            },
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def worker_ready(self, max_age_seconds: float = 20.0) -> bool:
        """Return true only for a fresh heartbeat from a ready daemon."""
        rows = self._request(
            "GET",
            "/rest/v1/freevoice_clone_worker_status",
            query={
                "state": "eq.ready",
                "model_ready": "eq.true",
                "heartbeat_at": f"gt.{time.time() - max_age_seconds}",
                "select": "id",
                "limit": "1",
            },
        ) or []
        return bool(rows)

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
        terminal = job.status in (JobStatus.COMPLETED, JobStatus.FAILED)
        with job._claim_lock:
            query: dict[str, str] = {"id": f"eq.{job.job_id}", "select": "id"}
            if job.claim_token:
                # A stale worker must never overwrite a newer claim or a
                # terminal row written by its replacement.
                query["claim_token"] = f"eq.{job.claim_token}"
            else:
                # Recovery of a legacy row also needs an ownership check. If
                # a daemon claims it after our read, this update must affect
                # zero rows instead of clearing the new claim unconditionally.
                query["claim_token"] = "is.null"
            rows = self._request(
                "PATCH",
                f"/rest/v1/{self._table}",
                payload=payload,
                query=query,
                prefer="return=representation",
                timeout=max(self._timeout, 60.0) if job.audio_data is not None else self._timeout,
            ) or []
            if not rows:
                raise CloneClaimLostError("The durable clone claim was lost.")
            if job.audio_data is not None:
                # The database now owns a durable copy; do not retain a second
                # large bytes object in the in-memory job.
                job.audio_data = None
            if terminal or job._claims_reset:
                job.claim_token = None
                job.claim_expires_at = None
            job._claims_reset = False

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
