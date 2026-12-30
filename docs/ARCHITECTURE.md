# FreeVoice architecture

## Request flow

```text
Browser (Next.js static export)
  |
  | same-origin /api/*
  | Cloudflare Pages Function (production) or Next.js rewrite (local dev)
  v
FastAPI backend (always-on CPU machine or VM)
  |
  +-- bounded single-worker queue
  |       |
  |       +-- official MOSS-TTS-Nano ONNX runtime (loaded once)
  |       |       +-- built-in voice prompt codes, or uploaded reference audio
  |       +-- verified 48 kHz WAV output
  |
  +-- temporary random filenames + expiry reaper
  v
Browser audio player / WAV download
```

The frontend does not run inference and does not call a paid TTS provider. The
backend is independently replaceable: its HTTP contract is documented in
`API.md`, and no frontend component imports Python or model code.

## Model integration

- Primary model: `OpenMOSS/MOSS-TTS-Nano`.
- Inference: the official `OnnxTtsRuntime` / `OrtCpuRuntime` implementation,
  vendored under `backend/app/inference/` with its Apache-2.0 notice.
- Weights: `OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX` and
  `OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX`, downloaded on first startup
  into `MODEL_DIR`.
- The runtime is constructed once by `ModelManager`; generation jobs share it.
  Startup readiness is reported by `/health` and `/capabilities`.
- The upstream reference-audio loader used `torchaudio`. FreeVoice replaces only
  that loader with `soundfile` + `scipy.signal.resample_poly`, preserving decode,
  resampling, and channel conversion. This keeps the official ONNX path free of
  a PyTorch runtime dependency. The patch is marked in the vendored file.
- WeTextProcessing is optional and disabled by default (`ENABLE_WETEXT=false`)
  because its `pynini` installation is platform-sensitive. The robust upstream
  text normalizer remains available. Enabling WeTextProcessing requires a
  separate dependency/license review.

## Queue and resource protection

`JobQueue` has one worker thread. It enforces:

- a bounded queued-job count (`MAX_QUEUE`, default 10);
- a per-client active-job cap (`MAX_ACTIVE_PER_IP`, default 3);
- a queue-wait expiry (`MAX_QUEUE_WAIT_SECONDS`, default 300);
- retention pruning for finished job records (`JOB_TTL_SECONDS`, default 3600).

A request returns `202` with a job ID; it does not block while ONNX inference
runs. Clients poll `/jobs/{id}`. There is no fabricated percentage or finish
time. Active inference is deliberately not run in a timeout thread that could
continue concurrently with the next job.

## Files and privacy

`FileStore` creates UUID-based names in `TMP_DIR`. Uploaded reference audio is
protected while queued/in use and deleted after the inference attempt, including
failures. Generated WAVs are protected while being written and expire after the
configured TTL. Finished job metadata is pruned separately. No reference audio
is written to the repository or to permanent object storage.

The API never returns a temporary filesystem path. It returns only a random job
ID and `/audio/{id}`. Audio responses use inline WAV disposition so browser
preview works; the frontend's download attribute requests a WAV download.

## Language and control boundaries

The backend exposes the 20 language codes present in the official Hugging Face
model-card metadata: `zh`, `en`, `de`, `es`, `fr`, `ja`, `it`, `he`, `hu`, `ko`,
`ru`, `fa`, `ar`, `pl`, `pt`, `cs`, `da`, `sv`, `el`, and `tr`. The README table
in the source repository lists 19 and omits Hebrew; the model-card metadata is
the source used here. Hindi (`hi`) is not exposed.

MOSS detects language from the input text. The language selector validates the
requested code; it is not an invented speed, pitch, accent, or emotion control.
The reference transcript is required and passed through the upstream normalization
API. The official ONNX request builder currently constructs its prompt from
reference **audio codes**, not transcript tokens. FreeVoice does not claim
transcript-conditioned alignment that the upstream ONNX runtime does not provide;
use a reference recording whose transcript accurately describes that recording.
