"""LLM driver selection from configuration."""

from __future__ import annotations

from app.config import Settings
from app.core.errors import ConfigurationError
from app.services.llm.base import LLMDriver
from app.services.llm.fake_driver import FakeLLMDriver
from app.services.llm.gemini_driver import GeminiLLMDriver
from app.services.llm.groq_driver import GroqLLMDriver


#: Which setting names the model, for each Gemini provider.
_GEMINI_MODELS = {
    "gemini": "gemini_model",
    "gemini_second": "gemini_second_model",
    "gemini_lite": "gemini_lite_model",
}


def build_llm_driver(settings: Settings) -> LLMDriver:
    """The configured provider, then its fallbacks, as one driver."""
    chain = list(dict.fromkeys((settings.llm_provider, *settings.llm_fallbacks)))
    if len(chain) == 1:
        return _one(settings.llm_provider, settings)
    from app.services.fallback import FallbackLLMDriver

    return FallbackLLMDriver([_one(p, settings) for p in chain])


def build_reader_driver(settings: Settings) -> LLMDriver:
    """For reading a question before searching: short, and somebody is
    waiting. The small model first, which also leaves the larger models'
    daily allowance for the answers."""
    if settings.llm_provider == "fake":
        return _one("fake", settings)
    from app.services.fallback import FallbackLLMDriver

    chain = dict.fromkeys(
        ("groq_small", settings.llm_provider, *settings.llm_fallbacks)
    )
    return FallbackLLMDriver([_one(p, settings) for p in chain])


def _one(provider: str, settings: Settings) -> LLMDriver:
    if provider == "groq":
        return GroqLLMDriver(
            api_key=settings.groq_api_key,
            model=settings.groq_llm_model,
            base_url=settings.groq_base_url,
            timeout_s=settings.llm_timeout_s,
        )
    if provider == "groq_small":
        return GroqLLMDriver(
            api_key=settings.groq_api_key,
            model=settings.groq_small_llm_model,
            reasoning_effort=settings.groq_small_reasoning_effort,
            base_url=settings.groq_base_url,
            timeout_s=settings.llm_timeout_s,
        )
    if provider in _GEMINI_MODELS:
        return GeminiLLMDriver(
            api_key=settings.gemini_api_key,
            model=getattr(settings, _GEMINI_MODELS[provider]),
            base_url=settings.gemini_base_url,
            timeout_s=settings.llm_timeout_s,
        )
    if provider == "fake":
        return FakeLLMDriver()
    raise ConfigurationError(f"Unknown LLM provider: {provider!r}")
