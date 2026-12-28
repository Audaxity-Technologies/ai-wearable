"""Deciding whether a segment is worth paying to transcribe.

Speech-to-text is ~94% of this product's variable cost, and the device gate
in `mobile/src/recording/vad.ts` is the first line of defence. This is the
second, and it exists because the first one does not always run: iOS has no
native capture service, an older installed build has no gate at all, and
every gate fails open when metering is unavailable. On those paths a segment
of near-silence reaches Whisper, and Whisper does not return nothing for
near-silence - **it invents**. The first real morning of wear produced six
near-silent segments out of eight, which came back as ". Thank you.", a line
of Portuguese, and "Oh, I'm going to interview you tomorrow." - a fabricated
commitment sitting next to a real one.

`hallucination.py` catches those after the fact. This stops us paying for
them in the first place, and it is strictly better to never ask: a filter has
to recognise the invention, while a gate only has to notice there was nothing
to transcribe.

## Why this is not Silero

docs/OMI_ADOPTION_PLAN.md §D1 adopts Silero VAD, and it is the right thing to
run. It needs 16 kHz raw PCM, and nothing in this product currently has any:
Android capture uses `MediaRecorder`, whose only acoustic output is
`getMaxAmplitude()`, and the backend holds encoded blobs with no decoder and
no numpy. Running a real model means either rewriting native capture onto
`AudioRecord` or adding numpy, onnxruntime and an audio decoder to a
deliberately dependency-light service. Until one of those happens the only
acoustic facts we have are the ones the recorder measured.

So this module judges *evidence the device reports*, not audio. That is a
weaker instrument and is named as one.

## The rule, and why duration rather than level

A level alone cannot distinguish a door slam from a sentence. Silero's own
`min_speech_duration_ms` exists for this reason, and so does the ten-second
rule in `vad.ts`: Groq bills a **minimum of ten seconds per request**, so a
segment that costs a full request should contain at least a request's worth
of speech. Both say the same thing - the question is how *long* there was
sound, never how loud it got.

## Failing open, deliberately

Absent evidence is not evidence of absence. A segment arriving with no
acoustic measurement at all is transcribed, because the alternative is
silently losing recordings from any device whose metering we cannot read -
and a system that captures nothing while appearing to work is worse than no
system at all. Every refusal here is reported as **skipped**, never as
silent: the capture receipt's whole job is telling those two apart.
"""

from __future__ import annotations

from pydantic import BaseModel

#: Milliseconds of measured sound a segment needs to be worth a request.
#: Groq's minimum billing unit, in the units the receipt reports. Same number
#: as `MIN_SPEECH_SECONDS` in `mobile/src/recording/vad.ts`, deliberately -
#: two gates disagreeing about what "enough speech" means would make the
#: saving impossible to reason about.
#:
#: Lowered from 10 s on 2026-12-22: a 2 h 40 min lecture heard from across a
#: room lost about 60 of its 250 pieces to this gate, pieces with 5-9 s of
#: measured sound and clear peaks. A speaker who is not next to the phone
#: rarely reads above the metering threshold for long, and transcription now
#: runs on Gemini, which does not bill a ten-second minimum.
MIN_SPEECH_MS = 3_000

#: How much of a short clip must be sound. Three seconds cannot be asked of a
#: three-second clip: a voice note of a few words, sound for two thirds of it,
#: was always skipped. Only clips under nine seconds are judged by this.
SHORT_CLIP_SHARE = 1 / 3

#: Peak amplitude, linear 0..32767, below which a segment held no sound worth
#: transcribing at all. 700 is about -33 dBFS, matching `QUIET_PEAK` in the
#: Android capture service. A segment under this never contained speech at
#: any duration, so it is refused without needing `speech_ms`.
QUIET_PEAK = 700

#: Why a segment was not sent for transcription.
SKIP_TOO_QUIET = "too_quiet"
SKIP_TOO_LITTLE_SPEECH = "too_little_speech"


class GateDecision(BaseModel):
    """Whether to transcribe, and the reason either way.

    The reason is carried rather than logged because it ends up on the
    capture receipt, where the user can read it. "We skipped 45 seconds that
    held 1.2 seconds of sound" is a statement they can judge; "no transcript"
    is not.
    """

    transcribe: bool
    reason: str = ""
    detail: str = ""

    @property
    def skipped(self) -> bool:
        return not self.transcribe


def _describe(duration_s: float, speech_ms: int | None, peak: int | None) -> str:
    """What was measured, in the units a person reads."""
    parts = [f"{duration_s:.0f}s segment"]
    if speech_ms is not None:
        parts.append(f"{speech_ms / 1000:.1f}s of sound")
    if peak is not None:
        parts.append(f"peak {peak}")
    return ", ".join(parts)


def decide(
    *,
    duration_s: float,
    speech_ms: int | None = None,
    peak: int | None = None,
) -> GateDecision:
    """Whether this segment earns a transcription request.

    `speech_ms` is how much of the segment the recorder measured as sound,
    and `peak` its loudest sample. Both are `None` when the device did not
    report them - an older build, a platform with no native capture, or a
    metering failure - and in that case the segment is transcribed.
    """
    if peak is not None and peak <= 0:
        # The measurement itself failed. Zero is not quiet; it is unknown,
        # and the Android service documents it the same way. The time spent
        # above a threshold came from the same readings, so it is unknown
        # too: trusting its zero dropped 45 seconds of a real conversation.
        peak = speech_ms = None

    if peak is not None and peak < QUIET_PEAK:
        return GateDecision(
            transcribe=False,
            reason=SKIP_TOO_QUIET,
            detail=_describe(duration_s, speech_ms, peak),
        )

    enough = min(MIN_SPEECH_MS, duration_s * 1000 * SHORT_CLIP_SHARE)
    if speech_ms is not None and speech_ms < enough:
        return GateDecision(
            transcribe=False,
            reason=SKIP_TOO_LITTLE_SPEECH,
            detail=_describe(duration_s, speech_ms, peak),
        )

    return GateDecision(transcribe=True)
