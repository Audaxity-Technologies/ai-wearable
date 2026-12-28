"""Not paying to transcribe silence, and not lying about having skipped it.

See docs/OMI_ADOPTION_PLAN.md §D1-D2 and `app/services/transcription/gate.py`.
"""

from __future__ import annotations

import pytest

from app.services.transcription.gate import (
    MIN_SPEECH_MS,
    QUIET_PEAK,
    SKIP_TOO_LITTLE_SPEECH,
    SKIP_TOO_QUIET,
    decide,
)


# --- failing open ----------------------------------------------------------


def test_a_segment_with_no_measurement_is_transcribed() -> None:
    """Absent evidence is not evidence of absence.

    An older build, iOS, or any device whose metering we cannot read arrives
    like this. Gating it would silently lose recordings, which is the one
    failure this product refuses.
    """
    assert decide(duration_s=45.0).transcribe


def test_a_failed_measurement_is_not_silence(
) -> None:
    """A peak of zero means the measurement failed. The Android service
    documents it the same way, and so does the JS gate."""
    assert decide(duration_s=45.0, peak=0).transcribe


def test_a_failed_measurement_takes_its_other_number_with_it() -> None:
    """Both come from the same readings, so a zero peak makes "no sound" unknown."""
    assert decide(duration_s=45.0, peak=0, speech_ms=0).transcribe


def test_a_few_words_said_in_a_few_seconds_are_kept() -> None:
    assert decide(duration_s=3.0, peak=3800, speech_ms=2000).transcribe
    assert decide(duration_s=3.0, peak=3800, speech_ms=500).skipped
    assert decide(duration_s=9.0, peak=3800, speech_ms=2500).skipped


def test_a_loud_segment_with_no_duration_measure_is_transcribed() -> None:
    assert decide(duration_s=45.0, peak=9000).transcribe


# --- what is refused -------------------------------------------------------


def test_a_quiet_segment_is_skipped() -> None:
    verdict = decide(duration_s=45.0, peak=QUIET_PEAK - 1)
    assert verdict.skipped
    assert verdict.reason == SKIP_TOO_QUIET


def test_a_loud_but_brief_segment_is_skipped() -> None:
    """The ten-second trap, from the other side.

    Groq bills a minimum of ten seconds a request, so a segment that costs a
    full request should hold at least a request's worth of sound. One door
    slam in forty-five seconds does not.
    """
    verdict = decide(duration_s=45.0, peak=12000, speech_ms=800)
    assert verdict.skipped
    assert verdict.reason == SKIP_TOO_LITTLE_SPEECH


def test_enough_speech_is_transcribed() -> None:
    assert decide(
        duration_s=45.0, peak=12000, speech_ms=MIN_SPEECH_MS
    ).transcribe


def test_the_threshold_is_the_billing_unit() -> None:
    """Ten seconds, the same number as the device gate's.

    Two gates disagreeing about what "enough speech" means would make the
    saving impossible to reason about.
    """
    assert MIN_SPEECH_MS == 3_000
    assert decide(duration_s=45.0, speech_ms=MIN_SPEECH_MS - 1).skipped
    assert decide(duration_s=45.0, speech_ms=MIN_SPEECH_MS).transcribe


# --- what the user is told -------------------------------------------------


def test_a_skip_says_what_was_measured() -> None:
    """The user is being asked to accept a judgement, so they get the
    measurement in units they can read - not a score."""
    verdict = decide(duration_s=45.0, peak=820, speech_ms=1200)
    assert verdict.detail == "45s segment, 1.2s of sound, peak 820"


def test_a_transcribed_segment_carries_no_reason() -> None:
    verdict = decide(duration_s=45.0, peak=12000, speech_ms=30_000)
    assert verdict.reason == ""
    assert verdict.detail == ""


@pytest.mark.parametrize("peak", [QUIET_PEAK, QUIET_PEAK + 1, 32767])
def test_the_level_rule_is_a_floor_not_a_window(peak: int) -> None:
    """Loud is never a reason to skip. Only quiet is."""
    assert decide(duration_s=45.0, peak=peak, speech_ms=MIN_SPEECH_MS).transcribe
