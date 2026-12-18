"""Speech driver selection from configuration."""

from __future__ import annotations

from app.config import Settings
from app.core.errors import ConfigurationError
from app.services.speech.base import SpeechDriver
from app.services.speech.fake_driver import FakeSpeechDriver
from app.services.speech.gemini_driver import GeminiSpeechDriver
from app.services.speech.groq_driver import GroqSpeechDriver


def build_speech_driver(settings: Settings) -> SpeechDriver | None:
    """The configured provider, then its fallbacks, as one driver. None when
    speech is turned off."""
    chain = [
        p for p in dict.fromkeys((settings.speech_provider, *settings.speech_fallbacks))
        if p != "none"
    ]
    if not chain:
        return None
    if len(chain) == 1:
        return _one(chain[0], settings)
    from app.services.fallback import FallbackSpeechDriver

    return FallbackSpeechDriver([_one(p, settings) for p in chain])


def _one(provider: str, settings: Settings) -> SpeechDriver:
    if provider == "gemini":
        return GeminiSpeechDriver(
            api_key=settings.gemini_api_key, model=settings.gemini_tts_model,
            voice=settings.gemini_tts_voice, language=settings.speech_language,
            base_url=settings.gemini_base_url, timeout_s=settings.speech_timeout_s,
        )
    if provider == "groq":
        return GroqSpeechDriver(
            api_key=settings.groq_api_key, model=settings.groq_tts_model,
            voice=settings.groq_tts_voice, base_url=settings.groq_base_url,
            timeout_s=settings.speech_timeout_s,
        )
    if provider == "fake":
        return FakeSpeechDriver()
    raise ConfigurationError(f"Unknown speech provider: {provider!r}")
