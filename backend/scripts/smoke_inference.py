#!/usr/bin/env python3
"""Run real MOSS-TTS-Nano inference; never use this as a mock test.

Example (from backend/):
  python scripts/smoke_inference.py --mode both \
    --reference-audio /path/to/authorized-reference.wav \
    --reference-transcript "Words spoken in the reference"

Weights are downloaded from the official Hugging Face repositories on first
start. Set MODEL_DIR to a persistent directory to cache them between runs.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import soundfile as sf

# When this file is executed as ``python scripts/smoke_inference.py``, Python
# puts ``scripts/`` on sys.path rather than the backend directory. Add the
# backend directory explicitly so ``from app...`` works from any cwd.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def verify_wav(path: Path) -> dict:
    info = sf.info(str(path))
    if info.frames <= 0 or info.duration <= 0:
        raise RuntimeError(f"Empty or invalid WAV: {path}")
    return {
        "path": str(path),
        "sample_rate": int(info.samplerate),
        "channels": int(info.channels),
        "duration_seconds": float(info.duration),
        "bytes": path.stat().st_size,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("tts", "clone", "both"), default="both")
    parser.add_argument("--reference-audio", type=Path)
    parser.add_argument("--reference-transcript", default="")
    parser.add_argument("--text", default="FreeVoice real inference smoke test.")
    parser.add_argument("--output-dir", type=Path, default=Path("tmp/smoke"))
    args = parser.parse_args()
    if args.mode in {"clone", "both"}:
        if not args.reference_audio or not args.reference_transcript.strip():
            parser.error("clone mode requires --reference-audio and --reference-transcript")
        if not args.reference_audio.is_file():
            parser.error("reference audio does not exist")

    # Import after argument parsing so --help works without model dependencies.
    from app.config import settings
    from app.inference.model_manager import ModelManager

    args.output_dir.mkdir(parents=True, exist_ok=True)
    manager = ModelManager()
    manager.start()
    if not manager.wait_ready(timeout=900):
        raise RuntimeError(f"Model did not become ready: {manager.error or 'timeout'}")
    runtime = manager.get_runtime()
    results = {}
    if args.mode in {"tts", "both"}:
        voices = runtime.list_builtin_voices()
        if not voices:
            raise RuntimeError("The official manifest contains no built-in voices")
        output = args.output_dir / "tts.wav"
        result = runtime.synthesize(
            text=args.text,
            voice=voices[0]["voice"],
            output_audio_path=output,
            enable_wetext=settings.enable_wetext,
        )
        results["tts"] = verify_wav(Path(result["audio_path"]))
    if args.mode in {"clone", "both"}:
        output = args.output_dir / "clone.wav"
        result = runtime.synthesize(
            text=args.text,
            prompt_audio_path=args.reference_audio,
            prompt_text=args.reference_transcript,
            output_audio_path=output,
            enable_wetext=settings.enable_wetext,
        )
        results["clone"] = verify_wav(Path(result["audio_path"]))
    print(json.dumps({"status": "real inference passed", "results": results}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"REAL INFERENCE FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
