"""The speech-to-text changes made after reading this product's own output.

Three real Hinglish recordings went through six Whisper configurations
(`docs/STT_LANGUAGE_DECISION.md`). What those runs settled, and what each
test here holds in place:

- Auto-detection is not safe. It read Hindi as Urdu on two of three files and
  disagreed with itself inside one session. No code path may send Whisper a
  request with no language and no translation task.
- The distilled turbo model loops and garbles. `whisper-large-v3` is the
  floor.
- Whisper publishes `no_speech_prob`, `avg_logprob` and `compression_ratio`
  and we were discarding all three. They are better evidence than anything
  the device reports, and the compression ratio is the only thing that saw
  the loop that got through.
- A stuck decoder repeats itself a *span* at a time, so the repetition rule
  has to read across spans as well as within one.
"""

from __future__ import annotations

import httpx
import pytest

from app.config import Settings
from app.models.domain import TranscriptSpan
from app.services.transcription import confidence
from app.services.transcription.factory import build_transcription_driver
from app.services.transcription.gemini_driver import (
    MAX_VOCABULARY,
    GeminiTranscriptionDriver,
    mime_for,
)
from app.services.transcription.groq_driver import GroqTranscriptionDriver
from app.services.transcription.hallucination import clean_spans


def span(text: str, start: float = 0.0, **stats: float | None) -> TranscriptSpan:
    return TranscriptSpan(start_s=start, end_s=start + 2.0, text=text, **stats)


# --------------------------------------------------------------------------
# What the model said about its own decoding
# --------------------------------------------------------------------------


def test_a_repetition_loop_is_recognised_by_its_compression_ratio() -> None:
    """The failure that prompted all of this.

    These are the real numbers from the segment that came back as "What's
    up?" four times: the model was confident (`avg_logprob` -0.17) and heard
    speech (`no_speech_prob` 0.25), so neither of those two can catch it.
    Only the ratio describes a text that is mostly its own echo.
    """
    looping = confidence.Confidence(
        no_speech_prob=0.25, avg_logprob=-0.17, compression_ratio=2.9
    )
    assert looping.is_looping
    assert looping.drop_reason == confidence.DROP_LOOPING


def test_real_speech_with_a_low_ratio_is_kept() -> None:
    """Also real numbers, from the same response's second window."""
    good = confidence.Confidence(
        no_speech_prob=0.07, avg_logprob=-0.79, compression_ratio=1.55
    )
    assert not good.is_looping
    assert not good.is_silence
    assert good.drop_reason is None


def test_silence_needs_both_halves_to_be_refused() -> None:
    """A confident transcript outranks a window marked silent.

    See `confidence.py`: a model sure it heard nothing and sure of the words
    it heard is contradicting itself, and quiet asides are exactly what this
    product exists to catch.
    """
    unsure = confidence.Confidence(no_speech_prob=0.9, avg_logprob=-1.4)
    sure = confidence.Confidence(no_speech_prob=0.9, avg_logprob=-0.2)
    assert unsure.is_silence
    assert not sure.is_silence
    assert sure.drop_reason is None


def test_a_driver_that_reports_nothing_never_rejects_a_span() -> None:
    """Absent statistics mean no judgement, not a bad one."""
    silent_about_itself = confidence.Confidence()
    assert silent_about_itself.drop_reason is None
    assert not silent_about_itself.is_looping
    assert not silent_about_itself.is_silence


def test_thresholds_are_whispers_own() -> None:
    """Not tuned to three recordings of one speaker in one room.

    These are the values Whisper's decoder uses to decide a window needs
    re-decoding, so they describe what the model calls a failed decode. If
    someone retunes them, it should be a deliberate act with its own
    measurements, not a drift.
    """
    assert confidence.NO_SPEECH == 0.6
    assert confidence.LOGPROB == -1.0
    assert confidence.COMPRESSION == 2.4


def test_the_review_reports_counts_and_reasons_but_never_text() -> None:
    spans = [
        span("looping text here", compression_ratio=3.1),
        span("real sentence", 2.0, compression_ratio=1.4),
        span("more real", 4.0, no_speech_prob=0.9, avg_logprob=-1.9),
    ]
    kept, review = confidence.review(spans)

    assert [s.text for s in kept] == ["real sentence"]
    assert review.kept == 1
    assert review.dropped == 2
    assert review.reasons == {
        confidence.DROP_LOOPING: 1,
        confidence.DROP_NO_SPEECH: 1,
    }
    # A receipt goes into a log line; it must not carry transcript content.
    assert "real sentence" not in str(review.model_dump())


def test_a_segment_whose_every_span_is_distrusted_says_so() -> None:
    kept, review = confidence.review(
        [span("a", compression_ratio=9.0), span("b", 2.0, compression_ratio=9.0)]
    )
    assert kept == []
    assert review.dropped_everything


def test_nothing_in_is_not_everything_dropped() -> None:
    """An empty segment is not a rejected one."""
    _, review = confidence.review([])
    assert not review.dropped_everything


# --------------------------------------------------------------------------
# A loop spread across spans
# --------------------------------------------------------------------------


def test_the_real_loop_collapses_to_one_of_each_line() -> None:
    """Verbatim from this project's store, timings included.

    Each span is three words and internally fine, so `_is_looping` cannot
    see it - its six-word floor exists for a reason and is not the thing to
    change. The repetition only exists when the spans are read in sequence.
    """
    said = [
        "Hello, what's up?",
        "What's up?",
        "What's up?",
        "What's up?",
        "We're doing a video about the coaching program.",
        "How are you doing?",
        "How are you doing?",
        "How are you doing?",
        "Tell me how to do this.",
    ]
    kept = clean_spans([span(t, i * 2.0) for i, t in enumerate(said)])

    assert [s.text for s in kept] == [
        "Hello, what's up?",
        "What's up?",
        "We're doing a video about the coaching program.",
        "How are you doing?",
        "Tell me how to do this.",
    ]


def test_the_first_of_a_run_always_survives() -> None:
    """A decoder that locks on usually locks on to something that was said."""
    kept = clean_spans([span("Send the forms.", i * 2.0) for i in range(6)])
    assert [s.text for s in kept] == ["Send the forms."]


def test_a_line_genuinely_said_twice_is_left_alone() -> None:
    """People do repeat themselves. Two is not a stuck decoder."""
    kept = clean_spans(
        [span("Sorry.", 0.0), span("Sorry.", 2.0), span("I'll send it Monday.", 4.0)]
    )
    assert [s.text for s in kept] == ["Sorry.", "Sorry.", "I'll send it Monday."]


def test_the_run_must_be_consecutive() -> None:
    """The same sentence three times across a conversation is a conversation."""
    kept = clean_spans(
        [
            span("Right.", 0.0),
            span("We should ship it.", 2.0),
            span("Right.", 4.0),
            span("Monday then.", 6.0),
            span("Right.", 8.0),
        ]
    )
    assert len(kept) == 5


def test_punctuation_and_case_do_not_hide_an_echo() -> None:
    """The same line is the same line however Whisper punctuated it."""
    kept = clean_spans(
        [span("What's up", 0.0), span("What's up?", 2.0), span("WHAT'S UP!", 4.0)]
    )
    assert len(kept) == 1


# --------------------------------------------------------------------------
# Which request the Groq driver actually sends
# --------------------------------------------------------------------------


def wire_capture() -> tuple[list[httpx.Request], httpx.MockTransport]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "text": "ok",
                "language": "english",
                "duration": 2.0,
                "segments": [
                    {
                        "start": 0.0,
                        "end": 2.0,
                        "text": "ok",
                        "no_speech_prob": 0.1,
                        "avg_logprob": -0.3,
                        "compression_ratio": 1.2,
                    }
                ],
            },
        )

    return seen, httpx.MockTransport(handler)


@pytest.mark.anyio
async def test_translating_uses_the_translations_endpoint_and_sends_no_language() -> (
    None
):
    """Translation has no language to take: its output is always English.

    Sending one is what makes Whisper guess, and guessing is what produced
    Arabic script from Hindi speech.
    """
    seen, transport = wire_capture()
    driver = GroqTranscriptionDriver(
        api_key="k", translate=True, transport=transport
    )
    await driver.transcribe(b"audio", filename="a.m4a")

    assert seen[0].url.path.endswith("/audio/translations")
    body = seen[0].content.decode("utf-8", "replace")
    assert "name=\"language\"" not in body


@pytest.mark.anyio
async def test_transcribing_always_names_a_language() -> None:
    """There is no code path that sends no language at all."""
    seen, transport = wire_capture()
    driver = GroqTranscriptionDriver(
        api_key="k", translate=False, language="hi", transport=transport
    )
    await driver.transcribe(b"audio", filename="a.m4a")

    assert seen[0].url.path.endswith("/audio/transcriptions")
    body = seen[0].content.decode("utf-8", "replace")
    assert "hi" in body


@pytest.mark.anyio
async def test_an_explicit_language_still_cannot_be_blank() -> None:
    """A caller passing None gets the configured language, never absence."""
    seen, transport = wire_capture()
    driver = GroqTranscriptionDriver(
        api_key="k", translate=False, language="en", transport=transport
    )
    await driver.transcribe(b"audio", filename="a.m4a", language=None)

    body = seen[0].content.decode("utf-8", "replace")
    assert 'name="language"' in body


@pytest.mark.anyio
async def test_decoding_asks_for_the_likeliest_tokens_not_sampled_ones() -> None:
    """Greedy decoding is requested; reproducibility is not claimed.

    Measured: the same segment sent twice with this exact request came back
    worded differently both times. See the comment in `groq_driver.py` - this
    test holds the parameter, not a promise about the output.
    """
    seen, transport = wire_capture()
    driver = GroqTranscriptionDriver(api_key="k", transport=transport)
    await driver.transcribe(b"audio", filename="a.m4a")

    assert 'name="temperature"' in seen[0].content.decode("utf-8", "replace")


@pytest.mark.anyio
async def test_the_decoding_statistics_survive_the_driver() -> None:
    """They were in the response all along and were being thrown away."""
    _, transport = wire_capture()
    driver = GroqTranscriptionDriver(api_key="k", transport=transport)
    result = await driver.transcribe(b"audio", filename="a.m4a")

    assert result.spans[0].no_speech_prob == 0.1
    assert result.spans[0].avg_logprob == -0.3
    assert result.spans[0].compression_ratio == 1.2


def test_a_statistic_that_is_not_a_number_is_no_statistic() -> None:
    """A provider sending null, a string or a bool means no judgement."""
    driver = GroqTranscriptionDriver(api_key="k")
    result = driver._parse(
        {
            "text": "hi",
            "segments": [
                {
                    "start": 0,
                    "end": 1,
                    "text": "hi",
                    "no_speech_prob": None,
                    "avg_logprob": "low",
                    "compression_ratio": True,
                }
            ],
        }
    )
    assert result.spans[0].no_speech_prob is None
    assert result.spans[0].avg_logprob is None
    assert result.spans[0].compression_ratio is None


@pytest.mark.anyio
async def test_readiness_names_the_task_not_just_the_model() -> None:
    """Which task is running is the thing that changed, so it is reported."""
    ok, detail = await GroqTranscriptionDriver(api_key="k").readiness()
    assert ok
    assert "whisper-large-v3" in detail
    assert "translate" in detail


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


def test_the_default_model_is_not_the_distilled_one() -> None:
    """Turbo's $0.04/hour bought unusable transcripts."""
    assert Settings().groq_transcription_model == "whisper-large-v3"


def test_translation_is_the_default_mode() -> None:
    assert Settings().transcription_mode == "translate"


def test_there_is_no_auto_language_setting() -> None:
    """Auto-detection is the bug, not an option.

    If someone adds an "auto" value later, this fails and sends them to the
    measurements in `docs/STT_LANGUAGE_DECISION.md` first.
    """
    with pytest.raises(ValueError):
        Settings(transcription_mode="auto")


def test_the_configured_mode_reaches_the_driver() -> None:
    translating = build_transcription_driver(
        Settings(transcription_provider="groq", transcription_mode="translate")
    )
    verbatim = build_transcription_driver(
        Settings(
            transcription_provider="groq",
            transcription_mode="transcribe",
            transcription_language="hi",
        )
    )
    assert translating._endpoint == "translations"
    assert verbatim._endpoint == "transcriptions"
    assert verbatim._language == "hi"


# --------------------------------------------------------------------------
# The Gemini driver, which exists for code-switching
# --------------------------------------------------------------------------


def test_code_switched_words_become_one_span_per_language_run() -> None:
    """This model's distinctive output, and the reason to pay for it.

    A sentence that crosses languages arrives as runs. Keeping the run
    boundaries preserves what was actually spoken in each; grouping finer
    would store one span per word.
    """
    driver = GeminiTranscriptionDriver(api_key="k")
    result = driver._parse(
        {
            "steps": [
                {
                    "content": [
                        {
                            "text": "Bhai kaam hai I have to ship",
                            "annotations": [
                                {
                                    "type": "word_info",
                                    "text": "Bhai",
                                    "language_code": "hi-IN",
                                    "start_offset": "0.100s",
                                    "end_offset": "0.400s",
                                },
                                {
                                    "type": "word_info",
                                    "text": "kaam",
                                    "language_code": "hi-IN",
                                    "start_offset": "0.400s",
                                    "end_offset": "0.700s",
                                },
                                {
                                    "type": "word_info",
                                    "text": "I",
                                    "language_code": "en-US",
                                    "start_offset": "0.800s",
                                    "end_offset": "0.900s",
                                },
                                {
                                    "type": "word_info",
                                    "text": "ship",
                                    "language_code": "en-US",
                                    "start_offset": "0.900s",
                                    "end_offset": "1.200s",
                                },
                            ],
                        }
                    ]
                }
            ]
        }
    )

    assert [s.text for s in result.spans] == ["Bhai kaam", "I ship"]
    assert result.spans[0].start_s == 0.1
    assert result.spans[1].end_s == 1.2
    # Both languages are reported. Neither "wins": that is the point.
    assert result.language == "hi-IN+en-US"


def test_an_annotation_that_is_not_a_word_is_ignored() -> None:
    driver = GeminiTranscriptionDriver(api_key="k")
    result = driver._parse(
        {
            "steps": [
                {
                    "content": [
                        {
                            "text": "hello",
                            "annotations": [
                                {"type": "safety", "text": "not a word"},
                                {
                                    "type": "word_info",
                                    "text": "hello",
                                    "language_code": "en-US",
                                    "start_offset": "0s",
                                    "end_offset": "0.500s",
                                },
                            ],
                        }
                    ]
                }
            ]
        }
    )
    assert [s.text for s in result.spans] == ["hello"]


def test_a_response_with_no_steps_does_not_crash() -> None:
    result = GeminiTranscriptionDriver(api_key="k")._parse({})
    assert result.text == ""
    assert result.spans == []
    assert result.language is None


def test_m4a_is_sent_as_the_type_the_model_documents() -> None:
    """`audio/mp4` is not a documented audio type for this model."""
    assert mime_for("segment.m4a") == "audio/m4a"
    assert mime_for("segment.wav") == "audio/wav"
    assert mime_for("segment.M4A") == "audio/m4a"
    # Falls back to what Android capture actually produces.
    assert mime_for("no-extension") == "audio/m4a"


def test_the_vocabulary_is_capped_at_the_documented_limit() -> None:
    driver = GeminiTranscriptionDriver(
        api_key="k", vocabulary=tuple(f"term{i}" for i in range(1500))
    )
    assert len(driver._vocabulary) == MAX_VOCABULARY


def test_language_detection_is_left_on_for_this_model() -> None:
    """The opposite of the Whisper rule, deliberately.

    Whisper's detection had to be disabled because it chose one language and
    chose wrong. This model's detection is what performs the code-switching,
    so an empty language list is correct here and must not be "fixed" to
    match the Whisper driver.
    """
    driver = build_transcription_driver(
        Settings(
            transcription_provider="gemini", transcription_fallbacks=(),
            gemini_api_key="k",
        )
    )
    config = driver._transcription_config()
    assert "language_codes" not in config


def test_timestamps_are_requested_because_quotes_point_back_at_audio() -> None:
    driver = GeminiTranscriptionDriver(api_key="k")
    mode = driver._transcription_config()["mode"]
    assert mode["type"] == "verbatim"
    assert mode["timestamp_granularities"] == ["word"]


@pytest.mark.anyio
async def test_a_missing_key_is_refused_without_a_request() -> None:
    from app.core.errors import TranscriptionError

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={})

    driver = GeminiTranscriptionDriver(
        api_key="", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(TranscriptionError) as caught:
        await driver.transcribe(b"audio", filename="a.m4a")

    assert not caught.value.retryable
    assert calls == []


@pytest.mark.anyio
async def test_the_audio_is_uploaded_before_it_is_referenced() -> None:
    """Two round trips: the API takes audio by URI, not inline."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.headers.get("X-Goog-Upload-Command") == "start":
            return httpx.Response(
                200, headers={"x-goog-upload-url": "https://upload.test/put"}
            )
        if "upload" in (request.headers.get("X-Goog-Upload-Command") or ""):
            return httpx.Response(200, json={"file": {"uri": "files/abc"}})
        return httpx.Response(
            200,
            json={"steps": [{"content": [{"text": "done", "annotations": []}]}]},
        )

    driver = GeminiTranscriptionDriver(
        api_key="k", transport=httpx.MockTransport(handler)
    )
    result = await driver.transcribe(b"audio", filename="a.m4a")

    assert result.text == "done"
    assert seen[0] == "/upload/v1beta/files"
    assert seen[-1] == "/v1beta/interactions"


@pytest.mark.anyio
async def test_a_rate_limited_upload_is_retryable() -> None:
    """Our pipeline retries with backoff; it has to be told it may."""
    from app.core.errors import TranscriptionError

    driver = GeminiTranscriptionDriver(
        api_key="k",
        transport=httpx.MockTransport(lambda _: httpx.Response(429, text="slow")),
    )
    with pytest.raises(TranscriptionError) as caught:
        await driver.transcribe(b"audio", filename="a.m4a")

    assert caught.value.retryable


@pytest.mark.anyio
async def test_an_upload_that_returns_no_url_fails_loudly() -> None:
    from app.core.errors import TranscriptionError

    driver = GeminiTranscriptionDriver(
        api_key="k",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    with pytest.raises(TranscriptionError, match="no upload URL"):
        await driver.transcribe(b"audio", filename="a.m4a")
