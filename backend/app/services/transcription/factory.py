"""Driver selection from configuration."""

from __future__ import annotations

from app.config import Settings
from app.core.errors import ConfigurationError
from app.services.transcription.base import TranscriptionDriver
from app.services.transcription.fake_driver import FakeTranscriptionDriver
from app.services.transcription.gemini_driver import GeminiTranscriptionDriver
from app.services.transcription.groq_driver import GroqTranscriptionDriver
from app.services.transcription.local_whisper_driver import LocalWhisperDriver


def build_transcription_driver(settings: Settings) -> TranscriptionDriver:
    """The configured provider, then its fallbacks, as one driver."""
    chain = list(dict.fromkeys(
        (settings.transcription_provider, *settings.transcription_fallbacks)
    ))
    if len(chain) == 1:
        return _one(settings.transcription_provider, settings)
    from app.services.fallback import FallbackTranscriptionDriver

    return FallbackTranscriptionDriver([_one(p, settings) for p in chain])


def _one(provider: str, settings: Settings) -> TranscriptionDriver:
    if provider == "groq":
        return GroqTranscriptionDriver(
            api_key=settings.groq_api_key,
            model=settings.groq_transcription_model,
            base_url=settings.groq_base_url,
            timeout_s=settings.groq_timeout_s,
            translate=settings.transcription_mode == "translate",
            language=settings.transcription_language,
        )
    if provider == "gemini":
        return GeminiTranscriptionDriver(
            api_key=settings.gemini_api_key,
            model=settings.gemini_transcription_model,
            timeout_s=settings.gemini_transcription_timeout_s,
            language_codes=settings.gemini_language_codes,
        )
    if provider == "local":
        return LocalWhisperDriver(
            model_size=settings.local_whisper_model,
            device=settings.local_whisper_device,
            compute_type=settings.local_whisper_compute_type,
            language=settings.transcription_language,
        )
    if provider == "fake":
        return FakeTranscriptionDriver()
    raise ConfigurationError(f"Unknown transcription provider: {provider!r}")
