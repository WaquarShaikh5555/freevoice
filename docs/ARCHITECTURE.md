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
  |       +-- selected MOSS or Kokoro ONNX runtime (loaded once)
  |       |       +-- MOSS: built-in voices or uploaded reference audio
  |       |       +-- Kokoro: 28 English built-in voices only
  |       +-- engine-specific WAV output (MOSS 48 kHz; Kokoro 24 kHz)
  |
  +-- temporary random filenames + expiry reaper
  +-- optional Supabase clone journal (status + temporary WAV/reference blobs)
  v
Browser audio player / WAV download
```

The frontend does not run inference and does not call a paid TTS provider. The
backend is independently replaceable: its HTTP contract is documented in
`API.md`, and no frontend component imports Python or model code.

## Model integration

`ModelManager` selects exactly one engine from `TTS_ENGINE` and constructs it
once; generation jobs share that runtime. Startup readiness is reported by
`/health` and `/capabilities`.

### MOSS (default)

- Model: `OpenMOSS/MOSS-TTS-Nano`.
- Inference: the official `OnnxTtsRuntime` / `OrtCpuRuntime` implementation,
  vendored under `backend/app/inference/` with its Apache-2.0 notice.
- Weights: `OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX` and
  `OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX`, downloaded on first startup
  into `MODEL_DIR`.
- The upstream reference-audio loader used `torchaudio`. FreeVoice replaces only
  that loader with `soundfile` + `scipy.signal.resample_poly`, preserving decode,
  resampling, and channel conversion. This keeps the official ONNX path free of
  a PyTorch runtime dependency. The patch is marked in the vendored file.
- MOSS provides the multilingual catalog and the consent-protected cloning path.

### Kokoro (opt-in)

- Model: `hexgrad/Kokoro-82M`, using the quantized ONNX graph and 28 English
  preset voice tensors from the verified `yakhyo/kokoro-onnx` asset set.
- `kokoro_assets.py` downloads missing assets from the pinned npm/GitHub sources
  and verifies SHA-256 hashes before use. `KOKORO_MODEL_DIR` can point to an
  existing verified cache; model weights are not committed.
- `kokoro_runtime.py` uses CPU ONNX Runtime, 24 kHz mono PCM16 output, bounded
  phoneme chunks, and American/British G2P selected by the voice ID.
- The minimal install uses standalone Misaki eSpeak G2P. Full `misaki.en.G2P`
  is used only when its optional dependencies and an already-installed
  `en_core_web_sm` spaCy model are present; FreeVoice never triggers a model
  download during loading. Full-G2P parity has not been established in the
  authoring environment.
- Kokoro is built-in TTS, not cloning. `/generate/clone` returns a safe `400`
  error when it is selected; it never converts the request to a preset voice.

WeTextProcessing is optional and disabled by default (`ENABLE_WETEXT=false`)
because its `pynini` installation is platform-sensitive. The robust upstream
text normalizer is also opt-in (`ENABLE_NORMALIZE_TTS_TEXT=false`) to match the
official ONNX demo and avoid changing English prompts with Chinese-oriented
cleanup. Enabling WeTextProcessing requires a separate dependency/license review.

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

When `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` are configured, the MOSS
clone path additionally writes a private durable job journal. Completed WAV
bytes and temporary reference data survive container restart; unfinished jobs
are reconstructed on startup. Ordinary Kokoro/TTS jobs retain the existing
in-memory behavior. The journal is not a public database API: RLS is enabled
with no public policies, and the service-role credential stays server-side.

## Files and privacy

`FileStore` creates UUID-based names in `TMP_DIR`. Uploaded reference audio is
protected while queued/in use and deleted after the inference attempt, including
failures. Generated WAVs are protected while being written and expire after the
configured TTL. Finished job metadata is pruned separately. No reference audio
is written to the repository or to permanent object storage.

With the optional Supabase journal, reference bytes are retained only while a
clone is unfinished so it can be recovered after a restart, then cleared when the
job becomes `completed` or `failed`. Generated WAV bytes are temporary database
blobs with the same retention TTL; expired terminal rows are pruned. These are
not permanent voice profiles or public storage buckets.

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
Kokoro exposes only `en`; its `af_*`/`am_*` voices select American pronunciation
and `bf_*`/`bm_*` voices select British pronunciation. The reference transcript
is required for MOSS cloning and passed through the upstream normalization
API. The official ONNX request builder currently constructs its prompt from
reference **audio codes**, not transcript tokens. FreeVoice does not claim
transcript-conditioned alignment that the upstream ONNX runtime does not provide;
use a reference recording whose transcript accurately describes that recording.
