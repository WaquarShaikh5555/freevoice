# FreeVoice API

Base URL locally: `http://127.0.0.1:7860` (server-side development only).
Production should use the HTTPS URL of your always-on backend or the same-origin
Cloudflare `/api` proxy. All generation endpoints return a job ID; poll the job
until it reaches `completed` or `failed`.

The hybrid frontend deployment uses two server-side routes while keeping browser
URLs same-origin:

- `/api/*` proxies ordinary TTS, health, capabilities, and built-in voices to the
  Kokoro backend.
- `/api/moss/*` proxies the dedicated MOSS cloning backend. Clone submission,
  clone-job polling, and clone-audio playback all use this prefix. Configure the
  corresponding server-side `CLONE_BACKEND_INTERNAL_URL` or
  `CLONE_BACKEND_URL`; do not put backend credentials in browser code.

## GET /health

Returns backend uptime, queue counts, and model readiness. A `200` response can
still be `status: "degraded"` while weights download or after a load failure.
Inspect `model_ready`, `model_state`, and `model_error`.

## GET /capabilities

Returns the selected engine's metadata and capabilities:

- `model.engine` is `moss` or `kokoro`, with model/inference names and readiness;
- MOSS exposes its 20 verified language codes and `tts` + `clone` modes;
- Kokoro exposes only `en` and `tts` mode, with 28 built-in voices;
- `language_detection` describes text detection for MOSS or voice-selected
  American/British English for Kokoro;
- accepted audio extensions;
- actual built-in voices when the model is ready (`voices: []` while loading);
- request/queue limits and `worker_count: 1`.

## GET /voices

Returns the selected runtime's actual built-in voice entries. It returns `503`
until the model is ready. MOSS uses its official manifest; Kokoro returns its 28
verified English preset IDs. Voice names are not silently substituted for a
clone request.

## POST /generate/tts

JSON body:

```json
{
  "text": "Hello from FreeVoice.",
  "language": "en",
  "voice": "Junhao"
}
```

Use a voice returned by `/voices`; `Junhao` is only an example from the official
MOSS manifest. With `TTS_ENGINE=kokoro`, use an ID such as `af_heart` or
`bf_emma`, and `language` must be `en`. Text is limited to 1,000 characters by
default. The browser sends an `Idempotency-Key` header (8–128 letters, numbers,
underscores, or hyphens). Repeating the same key and logical request returns the
original job instead of creating a duplicate; reusing it with a different
payload returns `409`. The response is `202`:

```json
{"job_id": "<random-id>", "status": "queued", "mode": "tts"}
```

## POST /generate/clone

Multipart form fields:

| Field | Required | Meaning |
| --- | --- | --- |
| `reference_audio` | yes | WAV/FLAC/OGG/MP3 upload, maximum 10 MB by default (microphone recordings are converted to WAV in the browser) |
| `reference_transcript` | yes | non-empty transcript of the reference recording |
| `text` | yes | target text, maximum 1,000 characters |
| `language` | yes | one of the 20 supported codes |
| `consent` | yes | must be `true` |

The consent field means the caller owns the voice or has explicit permission to
clone it. It is not proof of identity and does not authorize deceptive
impersonation. Reference duration defaults to 2–60 seconds. Invalid types,
unreadable audio, empty text/transcript, unsupported languages, and missing
consent are rejected.

Cloning is available only with `TTS_ENGINE=moss`. With Kokoro selected, this
endpoint returns `400` with an explanation and does not run preset-voice TTS or
retain the uploaded reference. In the hybrid deployment, the clone page loads
capabilities from `/api/moss/capabilities` and submits to
`/api/moss/generate/clone`; it does not ask Kokoro to clone a voice. If the clone
backend is unavailable, the clone form is disabled while ordinary Kokoro TTS
remains available.

Response is `202` with the same job shape as TTS. The current backend code
supports `Idempotency-Key` retry rules, including a fingerprint of the reference
audio and form fields; a duplicate upload is removed when the original job is
returned. The reference upload is deleted after inference or when the job is
cancelled/expired. When the optional Supabase journal is configured, the
reference blob is also cleared at terminal state; completed WAV bytes remain
available through `/audio/{id}` until the configured TTL.

**Existing hybrid MOSS service limitation:** the current `api.eternalz.me`
MOSS deployment is an older service and did not honor the idempotency key in
testing; a repeated clone request returned a new job. Clone retry
deduplication and the newer progress metadata are therefore not guaranteed on
that service. Kokoro TTS through `/api` retains the current idempotency behavior.
A current MOSS backend deployment is needed before claiming equivalent clone
retry behavior.

## GET /jobs/{id}

Example completed payload:

```json
{
  "job_id": "<random-id>",
  "status": "completed",
  "mode": "tts",
  "language": "en",
  "voice": "Junhao",
  "audio_url": "/audio/<random-id>",
  "duration_seconds": 2.4,
  "sample_rate": 48000,
  "error": null
}
```

Statuses are `queued`, `processing`, `completed`, and `failed`. Job metadata is
retained only for the configured TTL. Timing, queue, and progress fields are
real backend values or `null`; clients must display unavailable values explicitly
and must not invent an ETA. With durable clone storage, a completed job and its
WAV can be recovered after a backend restart. An unknown/expired job returns
`404`; the browser stops polling and offers a new generation rather than claiming
the job is still running.

## GET /audio/{id}

Returns the generated WAV as `audio/wav` with inline content disposition. Unknown,
not-yet-ready, and expired audio IDs return `404`; no filesystem path is exposed.

## Errors and limits

- `400`: validation, consent, unknown voice, or generation error with a safe message.
- `422`: malformed/missing request schema fields.
- `409`: an idempotency key was reused with a different request payload.
- `429`: bounded queue or per-client active-job limit reached.
- `503`: model is still loading, failed to download, or unavailable.
- `413`: multipart request exceeds the configured upload ceiling.
- `404`: unknown/expired job or audio.

CORS is allowlisted through `CORS_ORIGINS`; credentials are not allowed. Production
should use HTTPS and set the exact frontend origin(s), not a wildcard.
