# FreeVoice API

Base URL locally: `http://127.0.0.1:7860` (server-side development only).
Production should use the HTTPS URL of your always-on backend or the same-origin
Cloudflare `/api` proxy. All generation endpoints return a job ID; poll the job
until it reaches `completed` or `failed`.

## GET /health

Returns backend uptime, queue counts, and model readiness. A `200` response can
still be `status: "degraded"` while weights download or after a load failure.
Inspect `model_ready`, `model_state`, and `model_error`.

## GET /capabilities

Returns:

- the 20 verified language codes and display names;
- `language_detection` (automatic from text);
- accepted audio extensions;
- `tts` and `clone` modes;
- actual built-in voices when the model is ready (`voices: []` while loading);
- request/queue limits and `worker_count: 1`.

## GET /voices

Returns the runtime manifest's actual built-in voice entries. It returns `503`
until the model is ready. Voice names are not hardcoded by FreeVoice.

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
manifest. Text is limited to 1,000 characters by default. The response is `202`:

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

Response is `202` with the same job shape as TTS. The reference upload is deleted
after inference or when the job is cancelled/expired.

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
retained only for the configured TTL.

## GET /audio/{id}

Returns the generated WAV as `audio/wav` with inline content disposition. Unknown,
not-yet-ready, and expired audio IDs return `404`; no filesystem path is exposed.

## Errors and limits

- `400`: validation, consent, unknown voice, or generation error with a safe message.
- `422`: malformed/missing request schema fields.
- `429`: bounded queue or per-client active-job limit reached.
- `503`: model is still loading, failed to download, or unavailable.
- `413`: multipart request exceeds the configured upload ceiling.
- `404`: unknown/expired job or audio.

CORS is allowlisted through `CORS_ORIGINS`; credentials are not allowed. Production
should use HTTPS and set the exact frontend origin(s), not a wildcard.
