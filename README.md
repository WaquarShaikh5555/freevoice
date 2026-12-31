# FreeVoice

FreeVoice is an open-source, free-to-run AI voice studio. The default engine is
the official **OpenMOSS/MOSS-TTS-Nano ONNX CPU** implementation for multilingual
text to speech and consent-protected zero-shot cloning. An opt-in local
**Kokoro-82M ONNX** engine provides 28 built-in English voices; it does not clone
voices. The frontend is Next.js + TypeScript + Tailwind CSS; the backend is
Python + FastAPI. No paid inference API, subscription, API credit, or commercial
TTS service is used.

> **Verification status (2026-12-29):** backend tests, frontend typecheck, and
> static production build pass. Real local Kokoro ONNX inference, direct API WAV
> generation, and a same-origin browser job/audio-element playback check passed
> with verified assets. These checks do not establish listening quality, full
> Misaki G2P parity, or voice-cloning readiness. MOSS weights/cloning and an
> external deployed preview remain unverified because the sandbox could not
> download the MOSS binaries from Hugging Face. See `docs/TESTING.md`; no fake
> model result or live-deployment claim is made.

## Features

- Real MOSS-TTS-Nano inference through the official ONNX Runtime CPU path.
- Optional real Kokoro-82M ONNX inference with 28 English built-in voices and
  hash-verified local model/tokenizer/voice assets.
- Built-in voices loaded from the selected runtime (`GET /voices`).
- Zero-shot cloning from an uploaded or browser-recorded reference recording
  when `TTS_ENGINE=moss`; Kokoro clone requests are rejected explicitly.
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
  -> selected MOSS or Kokoro ONNX runtime, loaded once
  -> queued generation -> temporary WAV -> browser player/download

`TTS_ENGINE=moss` (default) exposes multilingual TTS and cloning.
`TTS_ENGINE=kokoro` exposes English built-in TTS only and rejects cloning.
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
  app/inference/          MOSS/Kokoro ONNX runtimes + lifecycle and asset verification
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

### Optional Kokoro engine

Kokoro is opt-in and does not replace the MOSS cloning path. From `backend/`,
install either the minimal eSpeak-fallback dependencies or the full Misaki G2P
dependencies, then select the engine:

```bash
# Minimal local fallback (no spaCy model download):
.venv/bin/pip install -r requirements-kokoro.txt

# Optional full Misaki English G2P; install en_core_web_sm separately first:
.venv/bin/pip install -r requirements-kokoro-full.txt

TTS_ENGINE=kokoro \
KOKORO_MODEL_DIR="$PWD/models/kokoro" \
TMP_DIR="$PWD/tmp" \
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 7860
```

The first Kokoro start downloads and verifies the quantized ONNX model, tokenizer,
and all 28 voice tensors. Set `KOKORO_MODEL_DIR` to a pre-populated persistent
directory to avoid network access. Kokoro output is 24 kHz mono PCM16 WAV. The
minimal fallback uses standalone eSpeak G2P; full Misaki G2P is used only when
its optional dependencies and an already-installed spaCy model are present. The
fallback is not claimed to be pronunciation-identical to full G2P. See
[docs/MODEL_LICENSES.md](docs/MODEL_LICENSES.md) for separate artifact and GPL
dependency notices before redistribution.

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
a mock generator. For Kokoro, use TTS-only mode explicitly:

```bash
TTS_ENGINE=kokoro KOKORO_MODEL_DIR="$PWD/models/kokoro" \
  .venv/bin/python scripts/smoke_inference.py --mode tts \
  --text "Hello from FreeVoice."
```

Kokoro rejects `--mode clone` and `--mode both`; use `TTS_ENGINE=moss` for an
authorized cloning smoke test. WAV readability is a technical check, not a
listening-quality or cloning-quality assessment.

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

- `TTS_ENGINE=moss` (`moss` or `kokoro`; Kokoro is English built-in TTS only)
- `KOKORO_MODEL_DIR=MODEL_DIR/kokoro` (optional Kokoro asset cache)
- `MAX_TEXT_CHARS=1000`
- `MAX_UPLOAD_MB=10`
- reference duration `2–60` seconds
- `MAX_QUEUE=10`, one inference worker
- `MAX_ACTIVE_PER_IP=3`
- `MAX_QUEUE_WAIT_SECONDS=300`
- `JOB_TTL_SECONDS=3600`
- `ENABLE_WETEXT=false` (optional platform-sensitive normalizer)
- `ENABLE_NORMALIZE_TTS_TEXT=false` (optional robust cleanup; off to match the official ONNX demo)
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
Kokoro has separate model, wrapper, npm-artifact, Misaki, eSpeak NG, and
phonemizer-fork notices; the optional engine is not covered by a blanket Apache
license claim. Review the GPL/LGPL terms of eSpeak NG, phonemizer-fork, and the
optional full-G2P dependencies before redistributing a combined backend. Weights
are downloaded at runtime and are
not committed.

## Tests

```bash
cd backend && .venv/bin/pytest -q
cd ../frontend && npm run typecheck && npm run build
```

The current automated result is **38 backend tests passed, 1 opt-in real-asset
test skipped**, plus successful frontend typecheck/build. API tests use a
labelled test double only to test HTTP behavior; they are not represented as
real inference evidence. The real Kokoro checks and the remaining MOSS, full-G2P,
audible-playback, and device checks are recorded in
[docs/TESTING.md](docs/TESTING.md).
