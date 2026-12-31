from __future__ import annotations

from app.config import Settings
from app.inference.text_normalization_pipeline import prepare_tts_request_texts


def _prepare(text: str, *, enabled: bool) -> dict[str, object]:
    return prepare_tts_request_texts(
        text=text,
        voice="Nathan",
        enable_wetext=False,
        enable_normalize_tts_text=enabled,
        text_normalizer_manager=None,
    )


def test_robust_normalization_is_disabled_by_default_for_onnx_requests(monkeypatch):
    monkeypatch.delenv("ENABLE_NORMALIZE_TTS_TEXT", raising=False)
    settings = Settings()
    assert settings.enable_normalize_tts_text is False

    result = _prepare("hello this is text", enabled=settings.enable_normalize_tts_text)

    assert result["text"] == "hello this is text"
    assert result["normalization_method"] == "none"


def test_robust_normalization_remains_available_when_explicitly_enabled():
    result = _prepare("hello this is text", enabled=True)

    # The vendored robust normalizer is Chinese-oriented. Keeping this behavior
    # opt-in prevents it from changing English prompts by default.
    assert result["text"] == "hello this is text。"
    assert result["normalization_method"] == "robust"
