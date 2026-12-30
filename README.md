# FreeVoice

FreeVoice is an open-source, free-to-run AI voice studio: standard text to speech
and zero-shot voice cloning using the official **OpenMOSS/MOSS-TTS-Nano ONNX CPU**
implementation. The frontend is Next.js + TypeScript + Tailwind CSS; the backend
is Python + FastAPI. No paid inference API, subscription, API credit, or commercial
TTS service is used.

> **Verification status (2026-12-29):** the backend tests, frontend typecheck, and
> static production build pass. The authoring sandbox could not download binary
> weights from Hugging Face because outbound TLS to `huggingface.co` was blocked.
> Real TTS/cloning inference and a public deployment therefore remain to be
> verified on a network with Hugging Face access. See `docs/TESTING.md`; this
> repository does not claim a live deployment or fake a successful model test.

## Features

- Real MOSS-TTS-Nano inference through the official ONNX Runtime CPU path.
- Built-in voices loaded from the official model manifest (`GET /voices`).
- Zero-shot cloning from an uploaded or browser-recorded reference recording.
- Browser microphone recording converted to WAV for backend readability.
- Audio preview and WAV download after a completed generation job.
- Twenty language codes from the official model-card metadata, including Hebrew
  (`he`) and Hungarian (`hu`). Hindi is not supported.
- Dark, responsive studio interface for desktop and Android screens.
- Bounded single-worker queue, per-client limits, request validation, consent
  confirmation, random temporary files, and automatic cleanup.
- Cloudflare Pages frontend and backend container deployment configurations for
  an always-on CPU machine or VM.

## Architecture

```text
Browser
  -> Cloudflare Pages static frontend
  -> same-origin /api proxy (or local Next.js rewrite)
  -> FastAPI backend on an always-on CPU machine or VM
  -> official MOSS-TTS-Nano ONNX runtime, loaded once
  -> queued generation -> temporary WAV -> browser player/download
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for model integration, queue,
privacy, and control boundaries. The backend is independently replaceable through
the HTTP API in [docs/API.md](docs/API.md).

## Project structure

```text
frontend/                 Next.js static frontend and Cloudflare Function
  app/                    Studio, TTS, cloning, and About routes
  components/             Studio, recorder, navigation, audio player
  lib/                    API client and browser WAV utilities
  functions/api/          same-origin production API proxy
backend/                  FastAPI service and official vendored runtime
  app/inference/          MOSS ONNX runtime + model lifecycle manager
  app/services/           queue, validation, temporary files, synthesis
  tests/                  automated backend tests
  scripts/smoke_inference.py  real-model TTS/cloning smoke command
docs/                     architecture, API, deployment, licenses, testing
deployment/               Optional deployment metadata
.github/workflows/        CI for backend tests and frontend builds
Dockerfile                repository-root backend container entrypoint
```

## Quick start

### Backend

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
# First startup downloads official weights into MODEL_DIR.
MODEL_DIR="$PWD/models" TMP_DIR="$PWD/tmp" \
  .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 7860
```

The backend intentionally starts in a degraded state if weights cannot download;
`/health` explains the failure. Generation is disabled until `model_ready` is true.
If that happens, see [Model download troubleshooting](docs/DEPLOYMENT.md#model-download-troubleshooting)
for the exact Hugging Face commands and the official ModelScope alternative.

### Frontend

```bash
cd frontend
npm ci
cp .env.example .env.local
npm run dev
```

Open the Next.js URL. The browser calls relative `/api` paths; Next.js proxies
them to `BACKEND_INTERNAL_URL` on the server. For a static production build:

```bash
npm run build
```

### Real inference smoke test

On a machine with Hugging Face access:

```bash
cd backend
.venv/bin/python scripts/smoke_inference.py --mode both \
  --reference-audio /path/to/authorized-reference.wav \
  --reference-transcript "Exact words spoken in the reference"
```

The command uses the real model, writes real WAVs under `backend/tmp/smoke`, and
checks that each output is non-empty and readable. It does not use test audio or
a mock generator.

## API summary

- `GET /health` — backend/model readiness and queue information.
- `GET /capabilities` — verified languages, formats, modes, limits, and voices.
- `GET /voices` — actual built-in voice manifest entries.
- `POST /generate/tts` — JSON `{text, language, voice}`; returns a job ID.
- `POST /generate/clone` — multipart reference audio, transcript, target text,
  language, and required consent; returns a job ID.
- `GET /jobs/{id}` — queued/processing/completed/failed status.
- `GET /audio/{id}` — generated WAV for preview/download.

Full request/response examples and error codes are in [docs/API.md](docs/API.md).

## Configuration

Backend environment variables are documented in `backend/.env.example` and
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Important defaults:

- `MAX_TEXT_CHARS=1000`
- `MAX_UPLOAD_MB=10`
- reference duration `2–60` seconds
- `MAX_QUEUE=10`, one inference worker
- `MAX_ACTIVE_PER_IP=3`
- `MAX_QUEUE_WAIT_SECONDS=300`
- `JOB_TTL_SECONDS=3600`
- `ENABLE_WETEXT=false` (optional platform-sensitive normalizer)
- `CORS_ORIGINS=https://voice.eternalz.me`

Frontend variables are in `frontend/.env.example`. Never commit `.env` files,
`HF_TOKEN`, model weights, generated audio, or temporary uploads.

## Deployment

Follow [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for exact steps:

1. Run the backend on an always-on CPU machine or VM and verify `/health`.
   Hugging Face Docker Spaces are not a free option; current Hugging Face
   documentation requires a paid plan to create them.
2. Create a Cloudflare Pages project with root `frontend`, build `npm run build`,
   output `out`, and server-side `BACKEND_URL` set to the HTTPS backend URL.
3. Optionally add your custom domain in Pages **Custom domains**. Copy the exact
   DNS records supplied by Cloudflare into your DNS provider; do not invent
   values or claim the domain is live before verification.

CPU inference can be slow. The first startup downloads about 763 MB decimal of
official ONNX weight storage. The backend must remain running; a static frontend
or serverless function cannot provide inference by itself. You can use your own
machine or VM—no Hugging Face Space subscription is required by this code.

## Privacy and responsible cloning

Reference recordings are temporary, randomly named, protected while queued or in
use, and deleted after inference/cancellation or expiry. Generated WAVs also
expire. The API does not expose filesystem paths. Cloning requires a checkbox
confirming ownership or explicit permission; it is not proof of identity and must
not be used for deceptive impersonation.

## Licenses

The source and vendored MOSS runtime are Apache-2.0; see `LICENSE` and
`backend/app/inference/UPSTREAM_LICENSE.txt`. The ONNX TTS, audio-tokenizer, and
main model repositories have explicit Apache-2.0 Hugging Face metadata. Dependency
and artifact provenance is documented in [docs/MODEL_LICENSES.md](docs/MODEL_LICENSES.md).
Weights are downloaded at runtime and are not committed.

## Tests

```bash
cd backend && .venv/bin/pytest -q
cd ../frontend && npm run typecheck && npm run build
```

The current automated result is **16 backend tests passed**, plus successful
frontend typecheck/build. API tests use a labelled test double only to test HTTP
behavior; they are not represented as real inference evidence. See
[docs/TESTING.md](docs/TESTING.md) for the remaining real-model and device checks.
