# Verification and test evidence

Verification date: **2026-12-29**. Technical checks are reported separately from
speech-quality, listening, cloning, and deployment acceptance.

## Automated checks that passed in the authoring workspace

- `cd backend && .venv/bin/python -m pytest -q`: **43 passed, 1 skipped**.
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
2. Real MOSS model loading, standard MOSS TTS, or reference-audio cloning. The
   MOSS binary weights are not present locally and Hugging Face downloads were
   unavailable in the sandbox. No real MOSS clone result is claimed.
3. Human audible playback or speech-quality approval. WAV metadata, numerical
   inspection, and a resolved browser `play()` are not listening evidence.
4. An external deployed preview or mobile-device test. The sandbox could not
   reach the Arena preview URL from its own network; local Chromium validation
   does not verify a public deployment.
5. License clearance for redistribution of the optional Kokoro engine. Model,
   wrapper, npm-artifact, Misaki, eSpeak NG, and phonemizer-fork notices are
   tracked separately in `docs/MODEL_LICENSES.md`; GPL/LGPL dependency terms
   require review before combined redistribution.

## Manual acceptance checklist

- [x] Real local Kokoro ONNX inference produces non-empty 24 kHz WAV files.
- [x] Direct API job and same-origin browser job complete with real Kokoro audio.
- [x] Browser audio element loads and `play()` resolves in headless Chromium.
- [ ] A person listens to and approves representative Kokoro speech.
- [ ] Full Misaki G2P is installed and compared against the fallback on representative text.
- [ ] Real MOSS TTS and authorized voice cloning produce and play WAV output.
- [ ] Browser preview and WAV download work through an external deployed frontend.
- [ ] Invalid uploads, unsupported languages, consent, and queue limits are rejected
      in the live deployment (unit/API-double coverage is already present).
- [ ] Reference and generated temporary files are removed/expired in the live deployment.
- [ ] Android/mobile layout and microphone recording are tested on a device.
- [ ] Production URLs use HTTPS and verified DNS records.
- [ ] Optional Kokoro dependency/artifact licenses are reviewed before redistribution.
