# Verification and test evidence

Verification date: **2026-12-29**. Technical checks are reported separately from
speech-quality, listening, cloning, and deployment acceptance.

## Automated checks that passed in the authoring workspace

- `cd backend && .venv/bin/python -m pytest -q`: **48 passed, 1 skipped**.
  - language catalog and validation;
  - text, upload, and reference-audio validation;
  - random temporary names, active-file protection, and expiry;
  - torch-free reference resampling and channel conversion;
  - bounded single-worker queue, per-client limits, queue-wait cleanup, and
    idempotent retry/conflict handling (including duplicate clone-upload cleanup);
  - public model errors do not leak filesystem paths;
  - robust text normalization is opt-in and preserves English prompts by default;
  - health/capabilities, TTS job/audio workflow, clone consent/transcript and
    reference cleanup, invalid input, and unknown IDs;
  - Kokoro English-only capabilities and TTS routing;
  - Kokoro clone rejection without conversion to a preset voice;
  - durable clone recovery, completed-WAV fallback, interrupted-job resume, and
    idempotent retry without a second job (in-memory repository test double);
  - phoneme chunk bounds, whitespace preservation, voice catalog, and upstream
    token/style input layout.
  HTTP tests use a clearly labelled test double in `tests/conftest.py` to exercise
  API behavior. They are **not evidence of MOSS or Kokoro inference**.
- The real-asset test is opt-in with `FREEVOICE_REAL_KOKORO_TEST=1`; it is skipped
  in the ordinary suite. It requires the verified local assets and optional
  Kokoro dependencies.
- `cd frontend && npm run typecheck`: passed.
- `cd frontend && npm run build`: passed with the explicit webpack static-export
  path; generated `/`, `/tts`, `/clone`, and `/about` routes.
- Cloudflare Function syntax check: passed with Node's module syntax checker.

## Current public MOSS clone checks

- Production frontend deployment `dpl_FzPDRqYBByBYYAJcKBPgDhAmAze2` was
  `READY/PROMOTED` with `/api/moss/*` routed to `freevoice-clone.vercel.app`.
- Public API smoke run `53005767546` submitted and polled clone job
  `15357375fd0a469d90a86cb732874bae` through `voice.eternalz.me/api/moss`.
  The job completed and returned a valid 476,204-byte, 48 kHz stereo WAV.
- Public Chromium smoke run `53006300395` submitted clone job
  `dc4cd15a71f3462f9dc788f48e3b2c72` through the actual clone form. Browser
  requests stayed on `voice.eternalz.me/api/moss`; the audio element reached
  `readyState=4`, `play()` resolved, and the downloaded WAV was 445,484 bytes.
  No browser page errors were reported.
- Supabase contained completed rows for the new jobs with the reported audio
  sizes and no error. Recovery smoke run `53006609986` also retrieved older
  job `b8269dd7316e4e098a351fd9bbca9d55` and its valid 476,204-byte WAV through
  the public proxy after a backend uptime reset was observed. This verifies
  durable completed-job/audio retrieval, not recovery of an in-flight job.
- The originally reported job `a5e3a1e1d9884ce0af2af2e2bd8996f5` was absent
  from the durable store and was not recovered. The successful checks above
  are new synthetic-reference jobs, not a claim that the old job was restored.
- These are technical checks only; they do not establish human listening
  approval or resolve the reported cloned-speech pronunciation issue.

## Real Kokoro checks that passed

These checks used the local verified assets in `backend/models/kokoro/`; model
and audio artifacts are ignored by Git.

- Asset verification matched the reconstructed quantized ONNX SHA-256
  `fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478`, the
  tokenizer, and all 28 voice tensors. The npm archive hash is also checked
  before shard reassembly.
- Direct `KokoroRuntime` inference wrote real 24 kHz mono PCM16 WAVs:
  - `generated_audio/kokoro-smoke-final-2.wav`: 3.55 seconds through the final smoke command;
  - `generated_audio/kokoro-long-final.wav`: 35.925 seconds, with two bounded
    phoneme chunks and no whitespace-only chunk;
  - `generated_audio/kokoro-british-final.wav`: 4.35 seconds with `bf_emma`.
- A restarted FastAPI process reported `engine: kokoro`, `en` only, `tts` only,
  and 28 voices. Direct API job `23ed73862747497da3911af9376b5a2c` completed and
  returned `generated_audio/api-kokoro-final-2.wav`: 4.075 seconds, 24 kHz mono
  PCM16, 195,644 bytes. A valid clone request was rejected with the MOSS-only
  message, and its temporary reference was removed.
- A headless Chromium round trip through the Next.js same-origin `/api` proxy
  loaded the Kokoro catalog, submitted real TTS jobs
  (`13546443f51c4907b5fb83a4082a358e` and `05d9dbcbee6f4e37a4e9fef1df10c0d2`),
  and received the WAV with HTTP 206. The browser audio elements reported
  `readyState=4`, no media error, and resolved `play()` calls. The latest run
  showed real 0%, 50%, and 100% progress with queue, timing, section, WAV-size,
  duration, and sample-rate statistics. This is a technical browser playback
  check, **not** a claim that a person listened to or approved the speech.
- A real API retry check reused the same `Idempotency-Key` and returned the same
  completed job (`78b78531f9b04f54827cfbd9dfc16fe0`), produced a 159,644-byte
  24 kHz WAV, returned HTTP 206 for a byte range, and returned HTTP 409 when the
  key was reused with different text. This verifies duplicate suppression; it
  does not establish a persistent public deployment.
- The existing public MOSS backend at `https://api.eternalz.me` was tested with
  a synthetic reference generated by its own `Nathan` voice, not a personal
  recording. Reference job `e6187a62184f4d278ca74437d447c886` completed as a
  3.76-second, 48 kHz WAV. Clone job `38dc9b9c461e482ba488e26e569487ec`
  completed as a 2.88-second, 48 kHz stereo PCM16 WAV: 553,004 bytes, HTTP 200,
  SHA-256 `f71a96fa209f5e625544e953a91086eea8a7cb599e50a18d7206c92ee9f79cc3`,
  and HTTP 206 for a 100-byte range. This verifies that MOSS clone path; it is
  not a listening-quality test or a test of a newly deployed local MOSS model.
- Production frontend deployment `dpl_EDYNyA4k45GAUhehCzkHsHpGcMKD` at commit
  `435cef8797bdfafc67eddb0039dd4c105b2f6829` is `READY/PROMOTED`. Through
  `https://voice.eternalz.me/api/moss`, clone job `3ea6d6bc939c4c2eb1a1565e235888ed`
  completed as a 3.44-second, 48 kHz WAV: 660,524 bytes, HTTP 200, SHA-256
  `a068bfb0d8979e33b572c35d611975b650dbb2a344df59733a65e919f26b76c3`, and
  HTTP 206 for a 100-byte range. The public `/api` Kokoro route also completed
  job `fc0b21eb553040b2ab158eeef7a208ec` as a 2.55-second, 24 kHz, 122,444-byte
  WAV; its retry reused the job and its changed payload returned HTTP 409.
- The existing MOSS service is an older deployment. A repeated clone key returned
  a new job through the proxy, and a direct MOSS TTS retry with the same key also
  returned a new job, confirming that the limitation is in that service rather
  than header forwarding. Clone idempotency and newer progress metadata are not
  claimed for this legacy service; Kokoro TTS retains them.

Run the opt-in real-asset test explicitly when needed:

```bash
cd backend
FREEVOICE_REAL_KOKORO_TEST=1 .venv/bin/python -m pytest tests/test_kokoro_runtime.py -q
```

## Not established by these checks

1. Full `misaki.en.G2P` parity. An isolated `/tmp` probe successfully installed
   the optional spaCy/num2words dependencies and confirmed that an absent
   `en_core_web_sm` model keeps the runtime on eSpeak fallback without a download.
   The official GitHub release-asset redirect for the spaCy model failed with a
   network EOF, so full-G2P output was not compared. Standalone eSpeak vocabulary
   probes establish coverage only for sampled sentences, not pronunciation
   parity or quality.
2. Cloning quality for a person's voice or recovery of an in-flight job across
   a backend restart. The current public MOSS deployment and durable
   completed-job/audio retrieval were verified with synthetic references as
   documented above; this does not approve a user's voice or prove that every
   active job resumes after a restart. The local MOSS binary weights are not
   present in the authoring workspace.
3. Human audible playback or speech-quality approval. WAV metadata, numerical
   inspection, and a resolved browser `play()` are not listening evidence.
4. A manual test in the user's Chrome or on a mobile device. A headless
   Chromium test through the public deployed frontend passed playback and
   download, but does not verify a mobile microphone or human listening.
5. License clearance for redistribution of the optional Kokoro engine. Model,
   wrapper, npm-artifact, Misaki, eSpeak NG, and phonemizer-fork notices are
   tracked separately in `docs/MODEL_LICENSES.md`; GPL/LGPL dependency terms
   require review before combined redistribution.

## Manual acceptance checklist

- [x] Real local Kokoro ONNX inference produces non-empty 24 kHz WAV files.
- [x] Direct API job and same-origin browser job complete with real Kokoro audio.
- [x] Browser audio element loads and `play()` resolves in headless Chromium.
- [x] Current public MOSS cloning produced a valid WAV using the authorized
      synthetic reference (technical validation only).
- [x] Public hybrid clone route and public Kokoro TTS route returned valid WAVs.
- [x] A pre-existing completed clone job and its WAV remained retrievable through
      the public proxy after a backend uptime reset was observed.
- [ ] Recovery of an in-flight clone job across a backend restart is verified.
- [ ] Clone idempotency and newer progress metadata are verified on the current
      MOSS backend (the existing legacy MOSS service did not provide them).
- [ ] A person listens to and approves representative Kokoro speech.
- [ ] A person listens to and approves representative cloned speech, including
      the reported “cloning” sounding like “claiming” pronunciation issue.
- [ ] Full Misaki G2P is installed and compared against the fallback on representative text.
- [x] Authorized MOSS voice cloning produces and plays WAV output through the
      public frontend in headless Chromium.
- [ ] Real MOSS built-in-voice TTS produces and plays WAV output.
- [x] Browser preview and WAV download work through the public deployed frontend
      in headless Chromium.
- [ ] Invalid uploads, unsupported languages, consent, and queue limits are rejected
      in the live deployment (unit/API-double coverage is already present).
- [ ] Reference and generated temporary files are removed/expired in the live deployment.
- [ ] Android/mobile layout and microphone recording are tested on a device.
- [ ] Production URLs use HTTPS and verified DNS records.
- [ ] Optional Kokoro dependency/artifact licenses are reviewed before redistribution.
