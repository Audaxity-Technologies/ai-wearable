"""Application settings, loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

TranscriptionProvider = Literal["groq", "gemini", "local", "fake"]

#: What we ask the model to produce from speech that is not English.
#:
#: Measured on this project's own recordings (three real Hinglish segments,
#: `docs/STT_LANGUAGE_DECISION.md`), these are not close:
#:
#: - "translate" sends audio to Whisper's translation task, which renders any
#:   language as English. It is the only setting that produced coherent text
#:   from code-switched Hindi-English speech, and it recovered a real
#:   commitment ("set an alarm for tomorrow at 6") that every other setting
#:   returned as noise.
#: - "transcribe" keeps the spoken language, using `transcription_language`.
#:   Verbatim, worse, and the right choice only when the original wording
#:   matters more than understanding it.
#:
#: There is deliberately no "auto" value. Whisper's own language detection
#: identified Hindi speech as **Urdu** on two of three recordings and returned
#: Arabic script, and it disagreed with itself *within a single session* -
#: that is the bug this setting exists to close, not an option to offer.
TranscriptionMode = Literal["translate", "transcribe"]
#: `groq_small` is Groq with `groq_small_llm_model`: a second Groq model,
#: whose daily allowance is separate from the first's.
#: `gemini_second` and `gemini_lite` are the same thing for Gemini.
LLMProvider = Literal[
    "groq", "groq_small", "gemini", "gemini_second", "gemini_lite", "fake"
]
SpeechProvider = Literal["gemini", "groq", "fake", "none"]
#: "none" is a supported mode, not a failure: retrieval runs on keywords alone.
EmbeddingProvider = Literal["local", "gemini", "fake", "none"]
PushProvider = Literal["expo", "none"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core
    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    data_dir: Path = Path("./data")

    # Transcription
    #: First choice for speech to text; `transcription_fallbacks` are tried in
    #: order when it cannot answer (no key, rate limited, down). Gemini first:
    #: it keeps Hindi and English as spoken; Groq translates to English.
    transcription_provider: TranscriptionProvider = "gemini"
    transcription_fallbacks: tuple[TranscriptionProvider, ...] = ("groq",)
    #: See `TranscriptionMode`. Translation is the default because it is the
    #: only mode that was legible on this product's actual audio.
    transcription_mode: TranscriptionMode = "translate"
    #: The language spoken, for "transcribe" mode only; ignored when
    #: translating. Never empty: see `TranscriptionMode` on why auto-detection
    #: is not offered.
    transcription_language: str = "en"
    #: Where records live. "postgres" needs `database_url`; move existing
    #: JSON data first with `python -m scripts.migrate_to_postgres`.
    storage_backend: Literal["json", "postgres"] = "json"
    #: "pgvector" keeps vectors in Postgres, ranked in SQL. They are stored
    #: in the clear there (pgvector cannot search sealed vectors), unlike
    #: the file index - see services/embeddings/pg_index.py.
    vector_backend: Literal["file", "pgvector"] = "file"
    #: Where audio is kept. "postgres" for a host whose disk is wiped on
    #: every restart, as free ones are.
    blob_backend: Literal["file", "postgres"] = "file"
    #: postgresql://user:password@host:5432/dbname
    database_url: str = ""
    groq_api_key: str = ""
    #: `whisper-large-v3`, not `-turbo`. Turbo is the distilled variant and
    #: was pruned hardest on multilingual decoding; on this project's
    #: recordings it looped on a fixed two-second clock and produced word
    #: salad where large-v3 stayed coherent. Turbo costs $0.04/hour against
    #: $0.111, and that saving bought unusable transcripts.
    groq_transcription_model: str = "whisper-large-v3"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_timeout_s: float = 120.0
    #: Gemini Transcribe 1. Costs about $0.19/audio-hour against $0.111 for
    #: whisper-large-v3, and is the only option that transcribes code-switched
    #: speech as the two languages it is, rather than choosing one.
    gemini_transcription_model: str = "gemini-transcribe-1"
    gemini_transcription_timeout_s: float = 180.0
    #: Languages to expect, as BCP-47. Empty means let the model detect and
    #: code-switch, which is the whole reason to use it; set this only to
    #: constrain a known-monolingual deployment.
    gemini_language_codes: tuple[str, ...] = ()

    # Semantic retrieval (docs/PERSONAL_ASSISTANT_MEMORY.md, P1)
    embedding_provider: EmbeddingProvider = "local"

    #: Speaker recognition. "auto" uses the ONNX voice model when its file
    #: and onnxruntime are present, and the inert development driver
    #: otherwise; "onnx" and "fake" force one.
    voice_provider: Literal["auto", "onnx", "fake"] = "auto"
    voice_model_path: Path = (
        Path(__file__).resolve().parent.parent / "models/voice/wespeaker_resnet34_lm.onnx"
    )
    #: The memory bench's winner. Changing it re-embeds everything on the
    #: next query per user, because vectors from two models do not compare.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    #: For EMBEDDING_PROVIDER=gemini, where torch will not fit (a free host).
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dimensions: int = 768
    #: What bge was trained to see in front of a question (and nothing in
    #: front of a passage). Blank it for models trained without one.
    embedding_query_prefix: str = (
        "Represent this sentence for searching relevant passages: "
    )
    #: Off: the model is fetched once, deliberately, never on a first query.
    embedding_allow_download: bool = False

    # Speaking answers aloud (P5). Gemini first - it speaks Hindi and
    # Hinglish and takes the accent as a setting; Orpheus on Groq after it,
    # English only. With neither, the app shows the answer without a voice.
    speech_provider: SpeechProvider = "gemini"
    speech_fallbacks: tuple[SpeechProvider, ...] = ("groq",)
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    gemini_tts_voice: str = "Sulafat"
    #: Live conversation: audio both ways on one connection. The model the
    #: Minutes tutor talks with.
    gemini_live_model: str = "gemini-3.8-live"
    gemini_live_url: str = (
        "wss://generativelanguage.googleapis.com/ws/"
        "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
    )
    speech_language: str = "en-IN"
    groq_tts_model: str = "canopylabs/orpheus-v1-english"
    groq_tts_voice: str = "hannah"
    speech_timeout_s: float = 60.0

    # Consolidation into experiences (P3). One LLM call per conversation not
    # read before, at this local hour, once a night per user.
    consolidation_enabled: bool = True
    consolidation_hour: int = Field(default=2, ge=0, le=23)
    consolidation_check_seconds: float = 600.0

    # Conversation analysis (phase 3)
    #: Gemini first, Groq when Gemini cannot answer - the Minutes backend's
    #: chain. A provider with no key is skipped, so with no GEMINI_API_KEY
    #: this is Groq alone.
    llm_provider: LLMProvider = "gemini"
    #: The other Gemini models come before Groq. Measured 2026-12-23: the
    #: free tier gives gemini-3.8-flash 20 requests a DAY, counted per model.
    #: Between that limit and its outages, all five conversations the owner
    #: had summarised on the 22nd and 23rd were done by Groq, whose models
    #: ignore the subtler extraction rules (17 and 18).
    llm_fallbacks: tuple[LLMProvider, ...] = (
        "gemini_second", "gemini_lite", "groq", "groq_small",
    )
    gemini_second_model: str = "gemini-3.5-flash"
    gemini_lite_model: str = "gemini-3.5-flash-lite"
    #: Last resort. Measured 2026-12-16: gpt-oss-120b's free tier allows 100
    #: requests a day; the 20b model has its own allowance and, on the
    #: advice bench, cited the right precedent 8/8 and agreed with the
    #: person's history 8/8.
    groq_small_llm_model: str = "openai/gpt-oss-20b"
    #: The last fallback answers briefly rather than not at all: at its
    #: default effort gpt-oss-20b ran out of tokens mid-JSON on long prompts.
    groq_small_reasoning_effort: str | None = "low"
    groq_llm_model: str = "openai/gpt-oss-120b"
    gemini_api_key: str = ""
    #: The model the Minutes backend runs on.
    gemini_model: str = "gemini-3.8-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    #: A window of a long recording can take Gemini well over a minute to
    #: answer; 90 s cut such answers off.
    llm_timeout_s: float = 180.0

    local_whisper_model: str = "base"
    local_whisper_device: str = "cpu"
    local_whisper_compute_type: str = "int8"

    # Ingest limits
    max_segment_bytes: int = 20 * 1024 * 1024
    max_segment_duration_s: float = 300.0
    session_idle_timeout_s: float = 90.0

    # Auth
    #: Change this in production. The app refuses to start with the default
    #: when APP_ENV=prod.
    jwt_secret: str = "dev-secret-change-me"
    #: Base64 AES-256 key for data at rest. Empty means plaintext.
    #:
    #: Read from AUDAXITY_ENCRYPTION_KEY in .env, which is gitignored.
    #: Losing it loses every encrypted recording and transcript - there is
    #: no recovery path and there deliberately is not one, because a
    #: recovery path is a second key. Back up .env.
    #:
    #: A key that is set but malformed stops the app rather than falling
    #: back to plaintext: writing unencrypted data while the operator
    #: believes it is protected is worse than not starting.
    encryption_key: str = ""

    #: Make a missing `encryption_key` fatal at start-up. Off by default:
    #: plaintext on a laptop is a documented choice, not an accident. Set it
    #: wherever encryption is assumed, because the failure it prevents -
    #: writing a month of transcripts in the clear while believing they are
    #: encrypted - is silent and cannot be undone after the fact.
    require_encryption: bool = False

    #: Delete audio older than this many days. 0 keeps everything.
    #:
    #: Off by default on purpose: audio is the only primary record here -
    #: the transcript, utterances and analysis are all derived FROM it and
    #: can be rebuilt, while it cannot - so deleting it on the user's
    #: behalf, to manage a risk they have not been shown, is not a default
    #: this layer gets to pick. See `services/storage`.
    audio_retention_days: int = 0

    jwt_expires_minutes: int = 60 * 24 * 30  # 30 days; this is a personal app
    #: When false, endpoints fall back to a user_id query parameter. Tests use
    #: this; production must not.
    auth_required: bool = True

    # Notifications
    push_provider: PushProvider = "expo"
    #: How often the scheduler checks whether anyone is due a briefing.
    briefing_check_seconds: int = 60

    # Google execution (phase 10)
    #: Empty by default: with no credentials the backend behaves exactly as
    #: it did in phase 5, recording approved actions locally.
    google_client_id: str = ""
    google_client_secret: str = ""
    #: Must match a redirect URI registered on the OAuth client, character
    #: for character, or Google rejects the flow with redirect_uri_mismatch.
    google_redirect_uri: str = "http://localhost:8010/v1/integrations/google/callback"
    #: Request the Gmail scope as well as Calendar. OFF by default.
    #:
    #: `gmail.compose` is a RESTRICTED scope that permits `drafts.send` and
    #: `messages.send`, so turning this on grants a token that CAN send mail
    #: as the user - there is no draft-only Gmail scope. Audaxity never calls
    #: send, but that is a property of this code, not of the token, and the
    #: app says so when it is on.
    #:
    #: It also commits you to restricted-scope verification and a security
    #: assessment before shipping to anyone but yourself.
    google_enable_gmail: bool = False

    google_timeout_s: float = 30.0
    #: Which calendar approved events land on.
    google_calendar_id: str = "primary"

    # Pipeline
    pipeline_workers: int = 1
    job_max_attempts: int = 3
    # Base delay before a retry; doubles per attempt. Mainly for 429s.
    job_retry_backoff_s: float = 2.0

    @property
    def store_dir(self) -> Path:
        return self.data_dir / "store"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.app_env == "prod":
        if settings.jwt_secret == "dev-secret-change-me":
            raise RuntimeError(
                "JWT_SECRET must be set to a real secret when APP_ENV=prod. "
                "Generate one with: python -c \"import secrets; "
                "print(secrets.token_urlsafe(48))\""
            )
        # HS256 keys shorter than the hash output weaken the signature
        # (RFC 7518 section 3.2).
        if len(settings.jwt_secret) < 32:
            raise RuntimeError(
                "JWT_SECRET must be at least 32 characters when APP_ENV=prod."
            )
        if not settings.auth_required:
            raise RuntimeError(
                "AUTH_REQUIRED cannot be false when APP_ENV=prod."
            )
        # An authorization code arrives on the redirect URI as a query
        # parameter. Over plain HTTP to a non-local host, that code is
        # readable in transit by anything on the path.
        redirect = settings.google_redirect_uri
        if (
            settings.google_client_id
            and redirect.startswith("http://")
            and "localhost" not in redirect
            and "127.0.0.1" not in redirect
        ):
            raise RuntimeError(
                "GOOGLE_REDIRECT_URI must use https when APP_ENV=prod: an "
                f"authorization code would otherwise travel in clear text "
                f"({redirect!r})."
            )
    return settings
