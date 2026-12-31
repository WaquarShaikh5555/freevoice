"""Unit tests for Kokoro routing; these do not claim speech-quality parity.

The tests exercise graph-independent behavior with small in-memory stubs.
Only ``test_real_local_assets`` performs real inference, and only when explicitly
requested with ``FREEVOICE_REAL_KOKORO_TEST=1``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app.progress import progress_scope
from app.inference import kokoro_assets
from app.inference.kokoro_assets import (
    MODEL_FILENAME,
    MODEL_SIZE,
    MODEL_SHA256,
    MODEL_TARBALL_SHA256,
    TOKENIZER_FILENAME,
    TOKENIZER_SHA256,
    VOICE_IDS,
    VOICE_SHA256,
    kokoro_assets_present,
    sha256_file,
)
from app.inference.kokoro_runtime import (
    KokoroRuntime,
    _merge_whitespace_only_chunks,
    _normalize_text,
    split_phonemes,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
KOKORO_ASSET_DIR = REPO_ROOT / "backend" / "models" / "kokoro"


class _StubG2P:
    def __init__(self, full=False):
        self.full = full

    def __call__(self, text):
        if self.full:
            words = text.split()
            return None, [
                type("Token", (), {"phonemes": word, "whitespace": " " if i + 1 < len(words) else ""})()
                for i, word in enumerate(words)
            ]
        return text, None


def _runtime_without_loading():
    runtime = object.__new__(KokoroRuntime)
    runtime.model_dir = Path("unused")
    runtime.vocab = {chr(index): index + 1 for index in range(32, 127)}
    runtime._g2p = {"a": (_StubG2P(), False), "b": (_StubG2P(), False)}
    return runtime


def test_phoneme_chunks_preserve_whitespace_and_boundaries():
    parts = ["hello ", "world. ", "this ", "is ", "a ", "long ", "sentence"]
    chunks = split_phonemes(parts, maximum=18)
    assert "".join(chunks).strip() == "hello world. this is a long sentence"
    assert all(0 < len(chunk) <= 18 for chunk in chunks)


def test_phoneme_chunks_split_an_overlong_single_part_without_loss():
    chunks = split_phonemes(["a" * 23], maximum=10)
    assert len(chunks) == 3
    assert "".join(chunks) == "a" * 23
    assert all(len(chunk) <= 10 for chunk in chunks)


def test_phoneme_chunks_reject_invalid_limit():
    with pytest.raises(ValueError, match="positive"):
        split_phonemes(["hello"], maximum=0)


def test_phoneme_chunks_preserve_interior_whitespace_at_exact_limits():
    for maximum, parts in (
        (10, ["a" * 10, " ", "b" * 10]),
        (1, ["a", " ", "b"]),
        (2, ["a", " ", "b"]),
    ):
        chunks = split_phonemes(parts, maximum=maximum)
        assert "".join(chunks) == "".join(parts)
        assert all(len(chunk) <= maximum for chunk in chunks)


def test_text_normalization_replaces_line_breaks_and_smart_quotes():
    assert _normalize_text(' “Hello,”\r\nit’s fine. ') == '"Hello," it\'s fine.'


def test_inference_chunking_does_not_emit_space_only_chunks_for_long_words():
    parts = ["x" * 400 + " ", "y" * 400 + " "]
    chunks = _merge_whitespace_only_chunks(split_phonemes(parts), maximum=400)
    assert "".join(chunks) == "".join(parts).strip()
    assert all(chunk.strip() for chunk in chunks)
    assert all(len(chunk) <= 400 for chunk in chunks)


def test_unknown_voice_and_empty_text_are_rejected():
    runtime = _runtime_without_loading()
    with pytest.raises(ValueError, match="Unknown Kokoro voice"):
        runtime.phoneme_chunks("hello", "not_a_voice")
    with pytest.raises(ValueError, match="must not be empty"):
        runtime.phoneme_chunks(" \n ", "af_heart")


def test_phoneme_chunks_use_known_vocabulary():
    runtime = _runtime_without_loading()
    chunks = runtime.phoneme_chunks("Hello world.", "af_heart")
    assert chunks == ["Hello world."]
    assert set(chunks[0]) <= set(runtime.vocab)


def test_full_g2p_path_handles_missing_whitespace_without_type_error():
    runtime = _runtime_without_loading()
    runtime._g2p = {"a": (_StubG2P(full=True), True), "b": (_StubG2P(), False)}
    assert runtime.phoneme_chunks("hello world", "af_heart") == ["hello world"]


def test_voice_catalog_is_complete_and_english_only():
    runtime = _runtime_without_loading()
    voices = runtime.list_builtin_voices()
    assert len(voices) == 28
    assert {voice["voice"] for voice in voices} == set(VOICE_IDS)
    assert all(voice["language"] == "en" for voice in voices)
    assert runtime.supported_languages == frozenset({"en"})


def test_waveform_routing_matches_upstream_token_and_style_layout(tmp_path):
    runtime = _runtime_without_loading()
    runtime.model_dir = tmp_path
    (tmp_path / "voices").mkdir()
    styles = np.arange(510 * 256, dtype=np.float32).reshape(510, 1, 256)
    styles.tofile(tmp_path / "voices" / "af_heart.bin")
    runtime.phoneme_chunks = lambda text, voice: ["ab"]

    class StubSession:
        inputs = None

        def run(self, _outputs, inputs):
            self.inputs = inputs
            return [np.zeros(4, dtype=np.float32)]

    runtime.session = StubSession()
    waveform = runtime._generate_waveform("ignored", "af_heart")
    expected_ids = [runtime.vocab["a"], runtime.vocab["b"]]
    assert runtime.session.inputs["input_ids"].tolist() == [[0, *expected_ids, 0]]
    assert np.array_equal(runtime.session.inputs["style"], styles[len(expected_ids) - 1])
    assert waveform.shape == (4,)


def test_generate_waveform_reports_real_chunk_progress(tmp_path):
    runtime = _runtime_without_loading()
    runtime.model_dir = tmp_path
    (tmp_path / "voices").mkdir()
    np.zeros(510 * 256, dtype=np.float32).tofile(tmp_path / "voices" / "af_heart.bin")
    runtime.phoneme_chunks = lambda text, voice: ["a", "b"]

    class StubSession:
        def run(self, _outputs, _inputs):
            return [np.zeros(4, dtype=np.float32)]

    runtime.session = StubSession()
    updates: list[dict[str, object]] = []
    with progress_scope(updates.append):
        runtime._generate_waveform("ignored", "af_heart")

    synthesis_updates = [update for update in updates if update["stage"] == "synthesizing"]
    assert [update["percent"] for update in synthesis_updates] == [0.0, 50.0, 50.0, 100.0]
    assert [update["completed_chunks"] for update in synthesis_updates] == [0, 1, 1, 2]
    assert all(update["total_chunks"] == 2 for update in synthesis_updates)


def test_synthesis_rejects_cloning_and_non_english_before_writing(tmp_path):
    runtime = _runtime_without_loading()
    output = tmp_path / "should-not-exist.wav"
    with pytest.raises(ValueError, match="do not support cloning"):
        runtime.synthesize(
            text="hello",
            voice="af_heart",
            prompt_audio_path="authorized-reference.wav",
            output_audio_path=output,
        )
    with pytest.raises(ValueError, match="do not support cloning"):
        runtime.synthesize(
            text="hello",
            voice="af_heart",
            prompt_text="clone-shaped transcript without audio",
            output_audio_path=output,
        )
    with pytest.raises(ValueError, match="English only"):
        runtime.synthesize(text="hello", voice="af_heart", language="hi", output_audio_path=output)
    assert not output.exists()


def test_asset_catalog_hashes_are_unique_and_complete():
    assert len(VOICE_IDS) == len(set(VOICE_IDS)) == 28
    assert set(VOICE_SHA256) == set(VOICE_IDS)
    assert all(len(value) == 64 for value in VOICE_SHA256.values())
    assert len(set(VOICE_SHA256.values())) == 28
    assert len(MODEL_SHA256) == len(TOKENIZER_SHA256) == len(MODEL_TARBALL_SHA256) == 64


def test_model_archive_hash_mismatch_is_rejected_before_extraction(tmp_path, monkeypatch):
    def fake_download(_url, destination):
        destination.write_bytes(b"not the pinned archive")

    monkeypatch.setattr(kokoro_assets, "_download", fake_download)
    with pytest.raises(RuntimeError, match="archive failed SHA-256 verification"):
        kokoro_assets._download_model(tmp_path)
    assert not (tmp_path / MODEL_FILENAME).exists()


def test_verified_local_assets_detect_missing_or_corrupt_files(tmp_path):
    root = tmp_path
    (root / "models").mkdir()
    (root / "voices").mkdir()
    (root / MODEL_FILENAME).write_bytes(b"not the model")
    (root / "models" / TOKENIZER_FILENAME).write_text(json.dumps({"model": {"vocab": {}}}), encoding="utf-8")
    for voice in VOICE_IDS:
        (root / "voices" / f"{voice}.bin").write_bytes(b"wrong")
    assert not kokoro_assets_present(root)
    assert sha256_file(root / MODEL_FILENAME) != MODEL_SHA256
    assert (root / MODEL_FILENAME).stat().st_size != MODEL_SIZE


@pytest.mark.skipif(
    os.environ.get("FREEVOICE_REAL_KOKORO_TEST") != "1",
    reason="Set FREEVOICE_REAL_KOKORO_TEST=1 to run real Kokoro inference",
)
def test_real_local_assets():
    """Opt-in real inference. WAV metadata is not a speech-quality assessment."""
    if not kokoro_assets_present(KOKORO_ASSET_DIR):
        pytest.skip("Verified Kokoro assets are not installed")
    try:
        import misaki  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        pytest.skip("Optional Kokoro dependencies are not installed")

    runtime = KokoroRuntime(KOKORO_ASSET_DIR, thread_count=2)
    output = REPO_ROOT / "backend" / "tmp" / "test-kokoro-real.wav"
    output.parent.mkdir(parents=True, exist_ok=True)
    result = runtime.synthesize(
        text="Hello from FreeVoice. This is a real local Kokoro inference test.",
        voice="af_heart",
        language="en",
        output_audio_path=output,
    )
    info = sf.info(str(result["audio_path"]))
    assert result["sample_rate"] == 24000
    assert info.samplerate == 24000
    assert info.channels == 1
    assert info.frames > 0
