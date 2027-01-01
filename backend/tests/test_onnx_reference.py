from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.inference.onnx_tts_runtime import OnnxTtsRuntime


class FakeCodecSession:
    """Small codec double with the same padded frame-count behavior as MOSS."""

    def __init__(self, downsample_rate: int = 3840) -> None:
        self.downsample_rate = downsample_rate
        self.calls: list[int] = []

    def run(self, _output_names, feeds):
        size = int(feeds["input_lengths"][0])
        self.calls.append(size)
        # The exported graph emits one padding frame for an exact frame boundary.
        code_length = int(np.ceil(size / self.downsample_rate)) + 1
        call_index = len(self.calls) - 1
        audio_codes = np.asarray(
            [[[call_index * 1000 + frame, call_index * 1000 + frame + 1] for frame in range(code_length)]],
            dtype=np.int32,
        )
        return [audio_codes, np.asarray([code_length], dtype=np.int32)]

    def get_outputs(self):
        return [SimpleNamespace(name="audio_codes"), SimpleNamespace(name="audio_code_lengths")]


def _runtime(monkeypatch, waveform: np.ndarray) -> tuple[OnnxTtsRuntime, FakeCodecSession]:
    runtime = object.__new__(OnnxTtsRuntime)
    runtime.codec_meta = {
        "codec_config": {
            "sample_rate": 48000,
            "channels": 2,
            "downsample_rate": 3840,
            "num_quantizers": 2,
        }
    }
    session = FakeCodecSession()
    runtime.sessions = {"codec_encode": session}
    monkeypatch.setattr(runtime, "_load_reference_audio", lambda _path: waveform)
    return runtime, session


def test_short_reference_keeps_single_codec_pass(monkeypatch):
    waveform = np.zeros((1, 2, 153600), dtype=np.float32)  # 3.2 seconds
    runtime, session = _runtime(monkeypatch, waveform)

    codes = runtime.encode_reference_audio("reference.wav")

    assert session.calls == [153600]
    assert len(codes) == 41
    assert codes[0] == [0, 1]


def test_long_reference_uses_bounded_overlapping_windows(monkeypatch):
    waveform = np.zeros((1, 2, 48000 * 28), dtype=np.float32)
    runtime, session = _runtime(monkeypatch, waveform)

    codes = runtime.encode_reference_audio("reference.wav")

    # 10 s windows advance by 8 s; the final 4 s window is also bounded.
    assert session.calls == [480000, 480000, 480000, 192000]
    assert max(session.calls) == 480000
    # Each subsequent window drops its 2 s / 25-frame repeated prefix. The
    # fake graph's padding frame makes the expected total 354 frames.
    assert len(codes) == 354
    # The second window starts at fake frame 25, proving the seam was dropped.
    assert codes[126] == [1025, 1026]
    assert codes[-1][0] >= 3000


def test_empty_reference_is_rejected_before_codec(monkeypatch):
    waveform = np.zeros((1, 2, 0), dtype=np.float32)
    runtime, session = _runtime(monkeypatch, waveform)

    with pytest.raises(ValueError, match="empty"):
        runtime.encode_reference_audio("reference.wav")
    assert session.calls == []
