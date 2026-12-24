"""Who said each line: voice tags in the transcript, and reading them back.

Each transcribed span is compared, by voice, with the user's voiceprint and
with the voiceprints of people the user has named (`VoiceService.label_spans`).
The result is kept on the span (`TranscriptSpan.speaker`) and written into
the conversation's transcript as a tag at the start of a line:

    [You] I'll send the deck tonight.
    [Pulkit] And I will book the venue.
    [Someone else] Sounds good.

A voice nobody has named, heard often enough in one conversation to be told
from the others, is "Speaker 1", "Speaker 2" (`voice:1` on the span). The
numbers mean nothing outside that conversation.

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
from app.models.domain import Segment, TranscriptSpan

#: `TranscriptSpan.speaker` values that are not a person id.
SELF = "self"
OTHER = "other"

#: "voice:2": an unnamed voice, numbered within one conversation.
VOICE_PREFIX = "voice:"

YOU_LABEL = "You"
OTHER_LABEL = "Someone else"

_NUMBERED = re.compile(r"^Speaker \d+$")
_TAG = re.compile(r"^\[([^\[\]\n]{1,60})\] ")


def label_for(speaker: str | None, name_of: Callable[[str], str | None]) -> str | None:
    if speaker is None:
        return None
    if speaker == SELF:
        return YOU_LABEL
    if speaker == OTHER:
        return OTHER_LABEL
    if speaker.startswith(VOICE_PREFIX):
        return f"Speaker {speaker.removeprefix(VOICE_PREFIX)}"
    return name_of(speaker) or OTHER_LABEL


def voice_number(speaker: str | None) -> int:
    """2 for "voice:2"; 0 for anything that is not a numbered voice."""
    if speaker and speaker.startswith(VOICE_PREFIX):
        tail = speaker.removeprefix(VOICE_PREFIX)
        return int(tail) if tail.isdigit() else 0
    return 0


def is_unnamed(label: str | None) -> bool:
    """"Someone else" or "Speaker 2": not the user, and not a person's name."""
    return bool(label) and (label == OTHER_LABEL or bool(_NUMBERED.match(str(label))))


def voices_in(transcript: str | None) -> set[str]:
    """Every voice tag used in the conversation."""
    return {
        match.group(1)
        for line in (transcript or "").splitlines()
        if (match := _TAG.match(line))
    }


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


def transcript_lines(
    segments: Iterable[Segment], name_of: Callable[[str], str | None]
) -> str:
    """The conversation's text, with voice tags where voices were told.

    A segment whose spans carry speakers is written as tagged lines; one
    without stays its plain text.
    """
    lines: list[str] = []
    for item in segments:
        if not item.text:
            continue
        if has_speakers(item.spans):
            lines.extend(tagged_lines(item.spans, name_of))
        else:
            lines.append(item.text.strip())
    return "\n".join(line for line in lines if line).strip()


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
