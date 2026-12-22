"""Who said each line: voice tags in the transcript, and reading them back.

Each transcribed span is compared, by voice, with the user's voiceprint and
with the voiceprints of people the user has named (`VoiceService.label_spans`).
The result is kept on the span (`TranscriptSpan.speaker`) and written into
the conversation's transcript as a tag at the start of a line:

    [You] I'll send the deck tonight.
    [Pulkit] And I will book the venue.
    [Someone else] Sounds good.

A line without a tag is speech whose voice could not be told: too short,
two people at once, or nobody enrolled. That is the honest default, the
same as an owner of "unknown".

The extraction prompt is told what the tags mean, and `resolve_owner` reads
them back: a first-person commitment ("I will ...") is the speaker's, and
the tag says who the speaker was.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from app.core.text import normalise
from app.models.domain import TranscriptSpan

#: `TranscriptSpan.speaker` values that are not a person id.
SELF = "self"
OTHER = "other"

YOU_LABEL = "You"
OTHER_LABEL = "Someone else"

_TAG = re.compile(r"^\[([^\[\]\n]{1,60})\] ")


def label_for(speaker: str | None, name_of: Callable[[str], str | None]) -> str | None:
    if speaker is None:
        return None
    if speaker == SELF:
        return YOU_LABEL
    if speaker == OTHER:
        return OTHER_LABEL
    return name_of(speaker) or OTHER_LABEL


def tagged_lines(
    spans: Iterable[TranscriptSpan], name_of: Callable[[str], str | None]
) -> list[str]:
    """Consecutive spans by the same voice joined into one tagged line."""
    lines: list[tuple[str | None, list[str]]] = []
    for span in spans:
        text = span.text.strip()
        if not text:
            continue
        label = label_for(span.speaker, name_of)
        if lines and lines[-1][0] == label:
            lines[-1][1].append(text)
        else:
            lines.append((label, [text]))
    return [
        (f"[{label}] " if label else "") + " ".join(words) for label, words in lines
    ]


def has_speakers(spans: Iterable[TranscriptSpan]) -> bool:
    return any(span.speaker for span in spans)


def strip_tag(line: str) -> str:
    return _TAG.sub("", line, count=1)


def speaker_of(transcript: str | None, quote: str) -> str | None:
    """The voice tag on the line that holds `quote`, or None.

    Compared after normalising, so punctuation and case do not matter. A
    quote found on more than one line with different tags, or on an untagged
    line, has no single speaker.
    """
    target = normalise(strip_tag(quote))
    if not transcript or not target:
        return None
    found: set[str | None] = set()
    for line in transcript.splitlines():
        match = _TAG.match(line)
        body = normalise(strip_tag(line))
        if target in body:
            found.add(match.group(1) if match else None)
    if len(found) != 1:
        return None
    return next(iter(found))
