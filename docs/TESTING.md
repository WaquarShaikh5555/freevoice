# Verification and test evidence

## Automated checks that passed in the authoring workspace

- `backend/.venv/bin/pytest -q`: **16 passed**.
  - language catalog (20 codes, Hebrew/Hungarian, Hindi rejected);
  - text, upload, and reference-audio validation;
  - random temporary names, active-file protection, and expiry;
  - torch-free reference resampling and channel conversion;
  - bounded single-worker queue, per-client limits, and queue-wait cleanup;
  - public model errors do not leak filesystem paths;
  - health/capabilities, TTS job/audio workflow, clone consent/transcript and
    reference cleanup, invalid input, and unknown IDs.
  The HTTP tests use a clearly labelled test double in `tests/conftest.py` to
  exercise API behavior. They are **not evidence of MOSS inference**.
- `frontend/npm run typecheck`: passed.
- `frontend/npm run build`: passed with the explicit webpack static-export path;
  generated `/`, `/tts`, `/clone`, and `/about` routes.
- `frontend/npm audit --omit=dev`: zero reported vulnerabilities after the
  patched Next.js/React/PostCSS/Sharp dependency update.
- Cloudflare Function syntax check: passed with Node's module syntax checker.
- FastAPI startup and `/health`/`/capabilities` were exercised locally. The
  backend correctly reported `degraded` when the weight download failed.

## Real-model acceptance check still required

The authoring sandbox could not establish a TLS connection to `huggingface.co`
for binary weight downloads. Therefore the following have **not** been claimed as
passed here:

1. official weight download and model load;
2. real standard TTS WAV generation;
3. real reference-audio voice cloning;
4. listening to those real outputs and measuring CPU latency;
5. a deployed frontend↔backend generation round trip and mobile device test.

Run `backend/scripts/smoke_inference.py` on a network with Hugging Face access,
then perform the API/browser checks in `docs/DEPLOYMENT.md`. Do not mark the
project production-complete until those checks pass. No fake audio or mock
production endpoint is used to conceal this gap.

## Manual acceptance checklist

- [ ] Real TTS produces a non-empty, playable 48 kHz WAV.
- [ ] Real cloning uses an authorized reference recording and produces WAV.
- [ ] Browser preview and WAV download both work.
- [ ] Invalid uploads, unsupported languages, consent, and queue limits are rejected.
- [ ] Reference and generated temporary files are removed/expired.
- [ ] Frontend displays backend/model failures and recovers after restart.
- [ ] Android/mobile layout and microphone recording are tested on a device.
- [ ] Production URLs use HTTPS and the exact Cloudflare-supplied DNS records.
