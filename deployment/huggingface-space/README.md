---
title: FreeVoice API
emoji: 🎙️
sdk: docker
app_port: 7860
pinned: false
---

# FreeVoice API

> **Optional paid deployment only.** Current Hugging Face documentation requires
> a paid plan to create Gradio or Docker Spaces. This metadata is not needed for
> the local-machine or VM deployment path in `docs/DEPLOYMENT.md`.

Real MOSS-TTS-Nano ONNX CPU inference backend for FreeVoice. The repository-root
`Dockerfile` starts FastAPI on port 7860 and downloads the official ONNX weights
on first startup.

Set `MODEL_DIR=/data/models`, `TMP_DIR=/data/tmp`, and
`CORS_ORIGINS=https://voice.eternalz.me` in Space settings. `HF_TOKEN` is optional
for the public model repositories. See `docs/DEPLOYMENT.md` for verification and
free-tier limitations. No weights, generated audio, or credentials are committed.
