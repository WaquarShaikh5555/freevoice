# Deployment guide

No deployment is performed automatically by this repository. Verify every URL
and run a real inference test before calling a deployment complete.

**Hugging Face Docker Spaces are not a free deployment option.** The current
[Hugging Face Spaces documentation](https://huggingface.co/docs/hub/en/spaces-overview)
states that creating Gradio or Docker Spaces requires a paid plan. The CPU Basic
hardware having no hourly charge does not make creating those Spaces free.

For a durable service, the backend must run on an **always-on CPU machine or
VM**, or on a continuously running worker such as Vercel Daemons. A static
frontend, Cloudflare Pages, ordinary Vercel serverless functions, or another
serverless function does not replace that backend. Vercel Container Runtime
HTTP instances can scale down after idle and their filesystem is ephemeral;
they are not an always-on or persistent-storage guarantee. The daemon path
below keeps the inference process alive, while Supabase remains the durable
job/audio store.

### Current hybrid Vercel routing

The current frontend deployment keeps Kokoro for ordinary built-in-voice TTS and
uses a separate MOSS backend for voice cloning:

- `/api/:path*` rewrites to `https://freevoice-api.vercel.app/:path*` (Kokoro).
- `/api/moss/:path*` rewrites to `https://freevoice-clone.vercel.app/:path*` (MOSS).
- The clone page loads `/api/moss/capabilities`, submits to
  `/api/moss/generate/clone`, and polls/downloads clone jobs through the same
  prefix. Ordinary TTS continues through `/api`.
- Both backends must be ready for their respective features. If MOSS is
  unavailable, Kokoro TTS remains available but cloning is disabled.
- The older `api.eternalz.me` MOSS service had unreliable idempotency and job
  recovery and is no longer the default clone route. Verify health, a real
  clone, polling, restart recovery, and audio playback on the current MOSS
  deployment before claiming those behaviors. Kokoro TTS retains its own
  behaviors.
- For another provider, set `CLONE_BACKEND_INTERNAL_URL` for local Next.js
  development or `CLONE_BACKEND_URL` for the Cloudflare Pages Function. Keep
  these as server-side settings; browser requests remain relative.

### Durable clone journal

The current backend supports an optional private Supabase Postgres journal for
MOSS clone jobs. Apply both `backend/supabase/migrations/20261229000000_create_freevoice_clone_jobs.sql`
and `backend/supabase/migrations/20261229000001_add_clone_worker_claims.sql`
to the Supabase project. The second migration adds atomic lease claims and the
private worker-heartbeat table; it does not delete or reset existing jobs.
Then set these **server-side** variables on the MOSS backend (not on the
Kokoro backend or in the frontend):

```text
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<service-role-secret>
SUPABASE_JOB_TABLE=freevoice_clone_jobs
JOB_TTL_SECONDS=3600
CLONE_CLAIM_LEASE_SECONDS=300
```

The migration enables RLS and intentionally creates no public read/write
policies. Reference audio/transcript blobs are cleared at terminal job state;
completed WAV blobs and job metadata expire after the configured TTL. Clone
status, idempotency, recovery, audio fallback, atomic claims, and worker
readiness are implemented in the backend code, but they are not live until a
current MOSS deployment is configured and verified. Ordinary Kokoro TTS does
not require these variables.

Vercel container functions can scale to zero and have ephemeral `/tmp`. A MOSS
deployment must also have its model assets available in the image or on
persistent storage; otherwise every cold start can require another large
download. Verify `/health`, `/capabilities`, a real synthetic clone, polling,
restart recovery, and WAV playback before promoting the new clone route.

### Vercel continuous clone worker

Vercel Daemons are in public beta and require the backend project's root
directory to be the repository root. The repository-root `vercel.json` declares
`clone-worker` with zero instances initially. `Dockerfile.vercel` serves the
request-scoped API from the repository root, while `backend/Dockerfile.moss`
builds the same MOSS image with `backend/` as the daemon build context.

After validating the zero-instance deployment, set the server-side
`FREEVOICE_EXTERNAL_CLONE_WORKER=true` variable on the backend project and
change the daemon's `iad1` count to `1`, then deploy production. The API enqueues
and reads durable rows without restoring them locally or loading MOSS; the
daemon explicitly overrides that setting and performs model loading/inference
continuously. In this mode the MOSS web project is clone-only; use the ordinary
Kokoro/TTS deployment for built-in voices. The API enables cloning only after a
fresh daemon heartbeat reports the model ready. The daemon claims each row with
`FOR UPDATE SKIP LOCKED`, renews its lease during inference, and leaves queued
rows durable during graceful shutdown. Keep the daemon at zero while testing,
and verify its logs, a recovered job, and a new real clone before enabling it
for traffic.

A real clone test must use a recording you own or have explicit permission to
clone, with its exact transcript. A successful built-in-voice TTS test does not
verify cloning.

## 1. Run the backend on your own machine or a VM

### Option A: local development or an always-on computer

1. Install Python 3.11 or a compatible newer Python version and libsndfile.
2. From the repository root, create the environment and install dependencies:

   ```bash
   cd backend
   python3 -m venv .venv
   .venv/bin/pip install -r requirements-dev.txt
   ```

3. Download the official model assets, or allow the first backend startup to
   download them. The download is approximately 763 MB decimal and requires
   access to Hugging Face or a verified alternative source.
4. Start the backend on an always-on machine:

   ```bash
   MODEL_DIR="$PWD/models" \
   TMP_DIR="$PWD/tmp" \
   CORS_ORIGINS="https://your-frontend.example.com" \
   .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 7860
   ```

5. Keep the machine awake and the process running. A laptop that sleeps, a
   Colab session that expires, or a terminal that closes will stop inference.
6. Verify the backend directly:

   ```text
   http://127.0.0.1:7860/health
   http://127.0.0.1:7860/capabilities
   http://127.0.0.1:7860/voices
   ```

   `/health` must eventually report `model_ready: true`.

### Optional Kokoro installation

The default `TTS_ENGINE=moss` deployment does not need Kokoro dependencies.
For an opt-in English built-in engine, install `requirements-kokoro.txt` (or
`requirements-kokoro-full.txt` for full Misaki G2P), set `TTS_ENGINE=kokoro`, and
set `KOKORO_MODEL_DIR` to a persistent verified asset directory. The default is
`MODEL_DIR/kokoro`. The first start downloads approximately 92 MB for the
quantized ONNX graph plus the tokenizer and 28 voice tensors, verifies their
hashes, and then loads the CPU runtime. Pre-populating the directory avoids
startup network access.

Kokoro exposes English TTS only. Do not point its clone endpoint at a reference
recording or expect it to clone a voice; select `TTS_ENGINE=moss` for the
consent-protected MOSS path. Full G2P additionally requires an already-installed
`en_core_web_sm` spaCy model; FreeVoice does not download that model at runtime.
Review the separate Kokoro/eSpeak/phonemizer license notices in
`docs/MODEL_LICENSES.md` before redistributing a combined deployment.

### Option B: a VM or other always-on Linux server

1. Use a server with enough disk space for the approximately 763 MB of model
   weights and enough RAM for ONNX Runtime. Weight storage is not the same as
   total inference memory; benchmark your server before publishing it.
2. Copy the repository to the server and follow the same backend commands above.
3. Expose the backend through HTTPS using your server/provider's HTTPS URL or a
   reverse proxy. The Cloudflare Pages proxy requires an HTTPS `BACKEND_URL`.
4. Configure `MODEL_DIR` and `TMP_DIR` on persistent storage if the server may
   be rebuilt. Temporary uploads and generated audio should not be committed.
5. Verify `/health`, `/capabilities`, and `/voices` through that HTTPS URL.

### Researched free-cloud candidate: Oracle Cloud Always Free

Oracle Cloud's [Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
currently provide, in the tenancy's home region, an Arm `VM.Standard.A1.Flex`
shape equivalent to **2 OCPUs and 12 GB RAM**, plus 200 GB of combined boot and
block storage. This is the best researched candidate for the backend because
its memory and storage are potentially sufficient for the model.

Important conditions:

- Oracle requires payment-card verification during signup. Staying within the
  Always Free limits is intended to cost nothing, but do not upgrade casually or
  provision non-free resources. Oracle may place a temporary authorization hold.
- Always Free compute must be created in the home region. Capacity can be
  unavailable (`out of host capacity`), and the home-region choice matters.
- Oracle may reclaim an instance that remains idle under its documented CPU,
  network, and memory thresholds for seven days. A public deployment is not
  guaranteed to remain available.
- The shape is Arm64. The official ONNX Runtime Python package provides Linux
  ARM64 wheels, but the complete FreeVoice runtime and real inference have not
  been tested on that shape. Benchmark memory use and run the smoke test before
  relying on it.

A possible deployment is an Always Free-eligible Ubuntu Arm64 VM, the backend
commands above, and an HTTPS API subdomain on your existing domain through a
reverse proxy or Cloudflare Tunnel. Set the frontend's server-side `BACKEND_URL`
to that HTTPS API URL. Do not create multiple free accounts to bypass limits.

Other researched options were not suitable for a continuous backend:

- Freestyle's free persistent VMs have monthly compute allowances of 200
  vCPU-hours and 400 GiB-memory-hours, too small for a continuously running
  inference server.
- Render's free web service has 512 MB RAM, sleeps after idle time, and has an
  ephemeral filesystem.
- Vercel/Cloudflare serverless functions are not a substitute for a persistent
  ONNX CPU runtime with this model's storage and memory requirements.

### Optional public access through Cloudflare Tunnel

A tunnel can expose the backend without opening an inbound port on your home
network, but it requires an always-on machine and normally a domain managed by
Cloudflare. Follow the official [Cloudflare Tunnel setup
instructions](https://developers.cloudflare.com/tunnel/setup/) and map a public
HTTPS hostname to the backend's local HTTP service.

A temporary Quick Tunnel can be useful for a short test, but it is not a stable
production deployment. Do not claim a public service is available while the
machine or tunnel is offline.

### Optional container build

The repository includes generic backend container files. A container does not
provide compute or a public URL by itself; it still needs an always-on host.
The Docker commands have not been validated in the authoring environment, so
build and test them on your target machine before relying on them.

## 2. Deploy the frontend to Cloudflare Pages

### Step 1: Create the project

1. Open Cloudflare Pages and create a project from this GitHub repository.
2. Set the project root/working directory to `frontend`.

### Step 2: Configure the build

| Setting | Value |
| --- | --- |
| Framework | Next.js static export |
| Build command | `npm run build` |
| Output directory | `out` |
| Node version | `22` |

### Step 3: Configure the backend proxy

Add this **server-side Pages Function environment variable**:

```text
BACKEND_URL=https://your-backend.example.com
```

Replace the placeholder with the actual HTTPS URL of your always-on backend.
The function at `frontend/functions/api/[[path]].js` proxies same-origin
`/api/*` requests to that backend.

### Step 4: Keep browser API URLs relative

Leave `NEXT_PUBLIC_API_URL` unset. Browser code always calls relative `/api`
paths. Do not hard-code a backend URL or localhost URL in browser code.

### Step 5: Deploy and verify

Deploy the site, then verify:

```text
https://your-pages-site/api/health
```

Submit a real TTS job and confirm that it completes and returns playable WAV
audio. A successful frontend deployment alone does not verify inference.

Vercel can host a static frontend, but the included Cloudflare Pages Function is
Cloudflare-specific. Do not assume its `/api` proxy works on Vercel without
adding a separate Vercel server-side rewrite/proxy. Vercel Functions are not a
drop-in replacement for the always-on ONNX CPU backend.

## 3. Optional custom domain

For the configured domain `voice.eternalz.me`:

1. In the Cloudflare Pages project, open **Custom domains**.
2. Add exactly `voice.eternalz.me` (or your chosen domain).
3. Copy the exact DNS records displayed by Cloudflare into your DNS provider.
   Do not invent a CNAME target or other DNS value.
4. Wait for DNS propagation and verify the site and its `/api/health` proxy.

If your DNS is managed elsewhere, use that provider's DNS interface and the
exact records supplied by Cloudflare.

## 4. Local frontend development

In a second terminal:

```bash
cd frontend
npm ci
cp .env.example .env.local
npm run dev
```

The browser uses the relative `/api` path. Next.js rewrites it to
`BACKEND_INTERNAL_URL` on the server, defaulting to
`http://127.0.0.1:7860`. Keep backend URLs out of browser code; use the
server-side rewrite or Cloudflare proxy instead.

## 5. Model download troubleshooting

If `/health` reports `model_ready: false`, the website can load but TTS and
cloning are intentionally disabled. This is a model-asset or backend-network
problem, not a browser routing problem.

On a machine or network that can reach Hugging Face, run these commands from
`backend/`:

```bash
.venv/bin/hf download OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX \
  --local-dir models/MOSS-TTS-Nano-100M-ONNX
.venv/bin/hf download OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX \
  --local-dir models/MOSS-Audio-Tokenizer-Nano-ONNX
```

Alternatively, set `MODEL_DIR` to a persistent directory containing those two
folders. Restart the backend and check `/health` and `/voices`. Generation
remains disabled until `model_ready` is `true`.

`HF_HUB_DISABLE_XET=1` can be tried for Xet-specific download stalls. It is not
a way to bypass a firewall or host allowlist.

Official OpenMOSS ModelScope mirrors also exist when Hugging Face is
unreachable on your own network:

- `openmoss/MOSS-TTS-Nano-100M-ONNX`
- `openmoss/MOSS-Audio-Tokenizer-Nano-ONNX`

They can be downloaded manually with the ModelScope SDK:

```bash
.venv/bin/pip install modelscope
.venv/bin/python - <<'PY'
from modelscope import snapshot_download

snapshot_download(
    model_id="openmoss/MOSS-TTS-Nano-100M-ONNX",
    local_dir="models/MOSS-TTS-Nano-100M-ONNX",
)
snapshot_download(
    model_id="openmoss/MOSS-Audio-Tokenizer-Nano-ONNX",
    local_dir="models/MOSS-Audio-Tokenizer-Nano-ONNX",
)
PY
```

The shared binary SHA-256 values checked during research match the official
Hugging Face files. Some JSON files differ in line endings/revision formatting,
so a real TTS and cloning smoke test is still required before treating a mirror
as verified. The authoring sandbox cannot download either Hub's binaries through
its shell; these instructions are not evidence of a successful model test.

## 6. Real inference check

On a machine that can reach the model source:

```bash
cd backend
.venv/bin/python scripts/smoke_inference.py --mode both \
  --reference-audio /path/to/authorized-reference.wav \
  --reference-transcript "Exact words in the reference"
```

Use a recording you own or have explicit permission to clone. The reference
transcript is passed for upstream compatibility; do not assume it affects
cloning until that behavior is verified.

For the optional Kokoro engine, run the TTS-only check instead:

```bash
TTS_ENGINE=kokoro KOKORO_MODEL_DIR="$PWD/models/kokoro" \
  .venv/bin/python scripts/smoke_inference.py --mode tts \
  --text "Hello from FreeVoice."
```

Then submit a job through the frontend's same-origin `/api` proxy and verify the
WAV in the browser audio element and download link. A readable WAV or a resolved
`audio.play()` is a technical playback check, not evidence of listening quality.

## 7. Final acceptance checklist

- [ ] The always-on backend reports `model_ready: true`.
- [ ] `/voices` returns the official built-in voices.
- [ ] TTS produces a non-empty, playable WAV.
- [ ] Cloning produces a WAV using an authorized reference.
- [ ] Browser playback and WAV download work through the deployed frontend.
- [ ] `/api/health` works through the deployed frontend proxy.
- [ ] Invalid uploads, unsupported languages, missing consent, and queue limits
  are rejected.
- [ ] Reference recordings and generated temporary files are cleaned up or
  expire.
- [ ] Android/mobile layout and microphone recording are tested on a device.
- [ ] Production URLs use HTTPS and verified DNS records.

## Free-tier and operational limitations

- CPU inference can be slow, especially for long text and voice cloning.
- The backend must remain running; a static frontend or serverless function
  cannot provide the model by itself.
- One worker and bounded queues are intentional, not a performance guarantee.
- Cloudflare Pages is for the static frontend/functions, not model inference.
- No Hugging Face Space subscription is required by the application code, but
  you still need an always-on machine or VM and model storage. Hosting cost and
  availability depend on the option you choose.
