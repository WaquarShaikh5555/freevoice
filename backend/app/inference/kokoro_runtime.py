"""Kokoro-82M built-in English voices using CPU ONNX Runtime.

This is a separate built-in TTS engine, not a voice-cloning implementation.
The model and voice assets are verified by :mod:`kokoro_assets`; no audio or
reference recording is sent to a third-party service during inference.

Misaki's full English G2P is used only when its spaCy model is already
installed.  Otherwise the standalone eSpeak G2P is used without attempting a
network download. Both paths target Kokoro's phoneme vocabulary where supported;
the fallback is not represented as full G2P parity.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Optional

import numpy as np
import onnxruntime as ort
import soundfile as sf

from app.progress import report_progress
from .kokoro_assets import VOICE_IDS, ensure_kokoro_assets

logger = logging.getLogger("freevoice.kokoro")

SAMPLE_RATE = 24_000
MAX_PHONEMES = 400
STYLE_DIM = 256


def _ends_with_boundary(part: str, marks: str) -> bool:
    stripped = part.strip()
    return stripped in tuple(marks) or any(stripped.endswith(mark) for mark in marks)


def split_phonemes(parts: list[str], maximum: int = MAX_PHONEMES) -> list[str]:
    """Join phoneme parts without exceeding the model's safe chunk size.

    Parts may contain punctuation attached to a word (the standalone eSpeak
    path), or punctuation as a separate token (Misaki's full G2P path).
    """
    if maximum < 1:
        raise ValueError("maximum must be positive")
    # A single part can be longer than the limit for unusual input. Split it
    # rather than silently discarding the remainder, as a naive upstream-style
    # slice would do.
    bounded_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        if len(part) <= maximum:
            bounded_parts.append(part)
        else:
            bounded_parts.extend(part[index:index + maximum] for index in range(0, len(part), maximum))

    chunks: list[str] = []
    start = 0
    while start < len(bounded_parts):
        end = start + 1
        size = len(bounded_parts[start])
        while end < len(bounded_parts) and size + len(bounded_parts[end]) <= maximum:
            size += len(bounded_parts[end])
            end += 1
        if end < len(bounded_parts):
            for marks in (".!?…", ":;", ",—"):
                cut = next(
                    (
                        index
                        for index in range(end, start, -1)
                        if _ends_with_boundary(bounded_parts[index - 1], marks)
                    ),
                    None,
                )
                if cut:
                    end = cut
                    break
        # Keep whitespace at interior chunk boundaries. Stripping every chunk
        # would concatenate the last word of one chunk with the first word of
        # the next when the phonemes are passed to the tokenizer.
        chunk = "".join(bounded_parts[start:end])
        if chunk:
            chunks.append(chunk[:maximum])
        start = end
    # Remove whitespace-only chunks at the outer edges first, then trim the
    # remaining edge chunks. This handles trailing whitespace split into its
    # own chunk without dropping interior separators.
    while chunks and not chunks[0].strip():
        chunks.pop(0)
    while chunks and not chunks[-1].strip():
        chunks.pop()
    if chunks:
        chunks[0] = chunks[0].lstrip()
        chunks[-1] = chunks[-1].rstrip()
    # An interior whitespace-only chunk is retained: dropping it can join two
    # words when the chunks are concatenated by the caller.
    return chunks


def _merge_whitespace_only_chunks(chunks: list[str], maximum: int) -> list[str]:
    """Keep whitespace with speech when an overlong part creates a space chunk.

    The generic splitter preserves every character. This second pass is for the
    inference path, where a whitespace-only chunk would otherwise become a
    silence-only graph request. It redistributes a neighboring character or
    prefixes the next chunk whenever the limit permits. Unresolved chunks are
    left for the caller to reject explicitly.
    """
    if maximum < 2:
        return chunks
    normalized: list[str] = []
    for chunk in chunks:
        if normalized and not chunk.strip() and not normalized[-1].strip():
            normalized[-1] += chunk
        else:
            normalized.append(chunk)

    merged: list[str] = []
    index = 0
    while index < len(normalized):
        chunk = normalized[index]
        if chunk.strip() or not merged or not merged[-1].strip():
            merged.append(chunk)
            index += 1
            continue
        previous = merged[-1]
        if len(previous) + len(chunk) <= maximum:
            merged[-1] = previous + chunk
            index += 1
            continue

        # Move the suffix beginning at the last non-whitespace character into
        # a new bounded chunk, preserving the original character order.
        last_content = next(
            (position for position in range(len(previous) - 1, -1, -1) if not previous[position].isspace()),
            -1,
        )
        if last_content > 0 and previous[:last_content].strip():
            moved = previous[last_content:] + chunk
            if len(moved) <= maximum:
                merged[-1] = previous[:last_content]
                merged.append(moved)
                index += 1
                continue

        # If the next chunk has room, prefixing whitespace is also lossless.
        if index + 1 < len(normalized) and normalized[index + 1].strip():
            following = normalized[index + 1]
            if len(chunk) + len(following) <= maximum:
                merged.append(chunk + following)
                index += 2
                continue
        merged.append(chunk)
        index += 1
    return merged


def _normalize_text(text: str) -> str:
    normalized = str(text or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    normalized = (
        normalized
        .replace("‘", "'")
        .replace("’", "'")
        .replace("“", '"')
        .replace("”", '"')
    )
    return re.sub(r"\s+", " ", normalized).strip()


def _load_g2p(british: bool):
    """Load full G2P only if its model is present; never trigger a download."""
    try:
        from misaki import espeak
    except ImportError as exc:
        raise RuntimeError(
            "Kokoro phonemization dependencies are not installed. "
            "Install backend/requirements-kokoro.txt."
        ) from exc

    fallback = espeak.EspeakFallback(british=british)
    try:
        import spacy
        from misaki import en

        model_name = "en_core_web_sm"
        # G2P's constructor calls spacy.cli.download when the model is absent.
        # Check first so startup never depends on that network operation.
        if spacy.util.is_package(model_name):
            return en.G2P(british=british, fallback=fallback, unk=""), True
    except (ImportError, ModuleNotFoundError):
        pass
    except Exception as exc:
        # A broken optional full-G2P installation should not prevent the
        # standalone fallback from working. Keep the detail in server logs.
        logger.warning("Full Kokoro G2P unavailable; using eSpeak fallback: %s", exc)

    return espeak.EspeakG2P(language="en-gb" if british else "en-us"), False


class KokoroRuntime:
    """Shared Kokoro session with the same high-level interface as MOSS."""

    engine = "kokoro"
    model_name = "hexgrad/Kokoro-82M"
    inference = "Kokoro-82M quantized ONNX CPU"
    supported_languages = frozenset({"en"})

    def __init__(self, model_dir: str | Path, *, thread_count: int = 4) -> None:
        self.model_dir = ensure_kokoro_assets(model_dir)
        with (self.model_dir / "models" / "tokenizer.json").open(encoding="utf-8") as handle:
            self.vocab = json.load(handle)["model"]["vocab"]
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, int(thread_count))
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(self.model_dir / "kokoro-v1.0-quant.onnx"),
            options,
            providers=["CPUExecutionProvider"],
        )
        self._g2p = {
            "a": _load_g2p(british=False),
            "b": _load_g2p(british=True),
        }
        self._lock = threading.Lock()
        logger.info("Kokoro ONNX session loaded from %s", self.model_dir)

    def list_builtin_voices(self) -> list[dict]:
        voices = []
        for voice in VOICE_IDS:
            accent = "British" if voice.startswith("b") else "American"
            gender = "female" if voice[1] == "f" else "male"
            voices.append(
                {
                    "voice": voice,
                    "language": "en",
                    "description": f"Kokoro · {accent} English · {gender}",
                }
            )
        return voices

    def phoneme_chunks(self, text: str, voice: str) -> list[str]:
        """Convert English text to bounded Kokoro phoneme chunks."""
        if voice not in VOICE_IDS:
            raise ValueError(f"Unknown Kokoro voice '{voice}'.")
        normalized = _normalize_text(text)
        if not normalized:
            raise ValueError("Text must not be empty.")
        g2p, full_g2p = self._g2p[voice[0]]
        if full_g2p:
            _, tokens = g2p(normalized)
            phonemes = "".join(
                (token.phonemes or "") + (token.whitespace or "") for token in tokens
            )
        else:
            phonemes, _ = g2p(normalized)
        # Normalize only whitespace, not pronunciation. Keeping one trailing
        # space with each word makes chunk boundaries lossless.
        phonemes = re.sub(r"\s+", " ", phonemes or "").strip()
        parts = re.findall(r"\S+\s*", phonemes)
        chunks = _merge_whitespace_only_chunks(split_phonemes(parts), MAX_PHONEMES)
        if not chunks:
            raise ValueError("There is no text to read.")
        if any(not chunk.strip() for chunk in chunks):
            raise ValueError("Could not chunk phonemes without losing whitespace.")
        return chunks

    def _generate_waveform(self, text: str, voice: str, speed: float = 1.0) -> np.ndarray:
        if not np.isfinite(speed) or speed <= 0:
            raise ValueError("The speed must be above 0.")
        report_progress(
            stage="preparing",
            message="Converting text to speech sounds.",
            percent=0.0,
            current_chunk=0,
            total_chunks=None,
            completed_chunks=0,
        )
        chunks = self.phoneme_chunks(text, voice)
        total_chunks = len(chunks)
        styles = np.fromfile(
            self.model_dir / "voices" / f"{voice}.bin",
            dtype=np.float32,
        ).reshape(-1, 1, STYLE_DIM)
        audio: list[np.ndarray] = []
        for chunk_index, chunk in enumerate(chunks):
            completed = chunk_index
            report_progress(
                stage="synthesizing",
                message=f"Generating speech section {chunk_index + 1} of {total_chunks}.",
                percent=(completed / total_chunks) * 100.0,
                current_chunk=chunk_index + 1,
                total_chunks=total_chunks,
                completed_chunks=completed,
            )
            # Match the upstream ONNX wrapper: characters absent from the
            # tokenizer vocabulary are ignored; supported phonemes are passed.
            ids = [self.vocab[character] for character in chunk if character in self.vocab]
            if not ids:
                raise ValueError("The text produced no supported Kokoro phonemes.")
            # Match the upstream wrapper exactly. MAX_PHONEMES=400 keeps this
            # index within the verified 510-row voice tensor.
            style_index = len(ids) - 1
            inputs = {
                "input_ids": np.array([[0, *ids, 0]], dtype=np.int64),
                "style": styles[style_index],
                "speed": np.array([speed], dtype=np.float32),
            }
            waveform = np.asarray(self.session.run(None, inputs)[0]).squeeze()
            waveform = np.atleast_1d(waveform)
            if waveform.size == 0 or not np.isfinite(waveform).all():
                raise ValueError("Kokoro returned an invalid waveform.")
            audio.append(waveform.astype(np.float32, copy=False))
            completed = chunk_index + 1
            report_progress(
                stage="synthesizing",
                message=f"Finished speech section {completed} of {total_chunks}.",
                percent=(completed / total_chunks) * 100.0,
                current_chunk=completed,
                total_chunks=total_chunks,
                completed_chunks=completed,
            )
        if not audio:
            raise ValueError("Kokoro returned no audio.")
        return np.concatenate(audio)

    def warmup(self) -> None:
        """Exercise the real graph and phonemizer before reporting readiness."""
        with self._lock:
            self._generate_waveform("Hello.", "af_heart")

    def synthesize(
        self,
        *,
        text: str,
        voice: Optional[str] = None,
        output_audio_path: str | Path,
        prompt_audio_path: Optional[str] = None,
        prompt_text: str = "",
        streaming: bool = False,
        enable_wetext: bool = False,
        enable_normalize_tts_text: bool = False,
        language: str = "en",
        **_: object,
    ) -> dict:
        del streaming, enable_wetext, enable_normalize_tts_text
        if prompt_audio_path or (prompt_text or "").strip():
            raise ValueError(
                "Kokoro built-in voices do not support cloning. "
                "Use TTS_ENGINE=moss for authorized voice cloning."
            )
        del prompt_text
        if language not in self.supported_languages:
            raise ValueError("Kokoro built-in voices currently support English only.")
        if voice not in VOICE_IDS:
            raise ValueError(f"Unknown Kokoro voice '{voice}'.")
        output_path = Path(output_audio_path).expanduser().resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            waveform = self._generate_waveform(text, voice)
        report_progress(
            stage="saving",
            message="Saving the generated audio file.",
            percent=None,
        )
        sf.write(output_path, waveform, SAMPLE_RATE, subtype="PCM_16")
        report_progress(
            stage="saving",
            message="Verifying the generated audio file.",
            percent=None,
        )
        info = sf.info(str(output_path))
        if info.frames <= 0 or info.duration <= 0:
            raise ValueError("Kokoro returned empty audio.")
        return {"audio_path": str(output_path), "sample_rate": SAMPLE_RATE}
