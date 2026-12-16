"""What the model itself thought of the audio it was given.

`gate.py` decides whether a segment is worth paying for, using evidence the
*device* reported. That instrument is weak and often absent: every real
recording in this project's store arrived with `speech_ms` unset, so the
gate failed open and judged nothing. This module is the other half, and it
reads a far better instrument - the one the transcription model publishes
about its own decoding, which we were already receiving and discarding.

## The three numbers

Whisper emits three statistics per decode window, and the reference
implementation acts on all three. We parse them out of `verbose_json` and
apply them for the same reasons it does:

- **`no_speech_prob`** is the model's own voice-activity detector. It is a
  real acoustic judgement of the waveform, not a guess from an amplitude
  envelope, and it is the signal `gate.py` says it cannot compute without
  rewriting native capture onto raw PCM. It was in the response all along.

- **`compression_ratio`** is the length of the text over the length of the
  same text compressed. It rises with repetition, which makes it the direct
  measure of the failure that prompted this module: a segment of this
  project's own audio came back as "What's up?" four times on a fixed
  two-second clock, then "How are you doing?" three times. Nothing in that
  was said. `hallucination.py` missed it because its loop test requires the
  repetition to cover half the text, and this loop sat in the first third of
  a longer segment.

- **`avg_logprob`** is mean token confidence. Low confidence alone is not
  proof of invention - accented speech and code-switching both depress it -
  so it is the weakest of the three and is never used alone.

## Thresholds, and why these ones

`NO_SPEECH`, `LOGPROB` and `COMPRESSION` are Whisper's own decoding
thresholds, unchanged. They are not tuned to our audio, and that is
deliberate: they are the values the model's temperature-fallback loop uses
to decide a window needs re-decoding, so they describe what *the model*
considers a failed decode. Inventing our own numbers on three recordings
would be overfitting to one speaker in one room.

## Why `no_speech_prob` alone does not reject

A window can be confidently silent and still carry the one sentence that
mattered. The reference implementation pairs a high `no_speech_prob` with a
*low* `avg_logprob` before discarding, because a model that is sure it heard
nothing and sure of the words it heard is contradicting itself, and the
words usually win. We keep that pairing.

A repetition loop needs no such pairing. A compression ratio above the
threshold is a statement about the text itself: it says the output is mostly
its own echo, and there is no reading of that which is worth keeping.

## This judges windows, not segments

The numbers arrive per Whisper decode window - up to 30 seconds - so several
transcript lines share one set. A 45-second segment therefore gets two
verdicts, not one, and `review` reports them per span. Rejecting a whole
segment because its second window looped would throw away a good first
window, so the caller drops spans, not segments.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

#: Above this, the model is saying the window held no speech. Whisper's own
#: `no_speech_threshold`.
NO_SPEECH = 0.6

#: Below this, mean token confidence is poor enough that Whisper's own
#: decoder would retry the window at a higher temperature.
LOGPROB = -1.0

#: Above this, the text is mostly repetition of itself. Whisper's own
#: `compression_ratio_threshold`.
COMPRESSION = 2.4

#: Why a span was not trusted.
DROP_NO_SPEECH = "no_speech"
DROP_LOOPING = "looping"


class Confidence(BaseModel):
    """What the model reported about one decode window.

    Every field is optional because a driver may not publish them: the fake
    driver does not, and a future provider may report something else
    entirely. Absent numbers mean no judgement, never a bad one.
    """

    no_speech_prob: float | None = None
    avg_logprob: float | None = None
    compression_ratio: float | None = None

    @property
    def is_silence(self) -> bool:
        """The model is sure there was no speech, and unsure of the words.

        Both halves are required. See the module docstring: a confident
        transcript of a window marked silent is usually right, and dropping
        it loses exactly the quiet aside this product exists to catch.
        """
        if self.no_speech_prob is None or self.avg_logprob is None:
            return False
        return self.no_speech_prob > NO_SPEECH and self.avg_logprob < LOGPROB

    @property
    def is_looping(self) -> bool:
        """The text is mostly its own echo."""
        if self.compression_ratio is None:
            return False
        return self.compression_ratio > COMPRESSION

    @property
    def drop_reason(self) -> str | None:
        """Why this window should not be trusted, or None to keep it.

        Looping is tested first: it is a statement about the text and needs
        no corroboration, while silence is a pairing that can be argued with.
        """
        if self.is_looping:
            return DROP_LOOPING
        if self.is_silence:
            return DROP_NO_SPEECH
        return None


class Review(BaseModel):
    """The verdict on one segment's spans, as a receipt.

    `kept` and `dropped` are counts rather than the spans themselves: this
    goes into a log line and a capture receipt, and neither should carry
    transcript text.
    """

    kept: int = 0
    dropped: int = 0
    reasons: dict[str, int] = Field(default_factory=dict)

    @property
    def dropped_everything(self) -> bool:
        """Nothing survived. The segment had spans and now has none."""
        return self.kept == 0 and self.dropped > 0


def of(span: object) -> Confidence:
    """The confidence a span carries, however little that is."""
    return Confidence(
        no_speech_prob=getattr(span, "no_speech_prob", None),
        avg_logprob=getattr(span, "avg_logprob", None),
        compression_ratio=getattr(span, "compression_ratio", None),
    )


def review[SpanT](spans: list[SpanT]) -> tuple[list[SpanT], Review]:
    """Keep the spans the model stood behind, and say what went.

    Returns the surviving spans and a receipt. The caller decides what an
    empty survivor list means: see the module docstring on why this drops
    spans rather than whole segments.
    """
    kept: list[SpanT] = []
    reasons: dict[str, int] = {}
    for span in spans:
        reason = of(span).drop_reason
        if reason is None:
            kept.append(span)
            continue
        reasons[reason] = reasons.get(reason, 0) + 1
    return kept, Review(
        kept=len(kept), dropped=len(spans) - len(kept), reasons=reasons
    )
