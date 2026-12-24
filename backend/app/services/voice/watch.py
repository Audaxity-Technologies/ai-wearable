"""Whose voice is on the microphone, during a live talk.

Three answers, like everywhere else: the owner's, somebody else's, or don't
know. It can only take trust away. Hearing the owner lets a spoken yes count
that already passed every other check; it opens nothing by itself.

The check runs on the server's one small CPU, next to the audio it is relaying,
so it is made only when the answer matters, on speech of a useful length, one
at a time, and never on what the speaker is playing.
"""

from __future__ import annotations

import asyncio
import io
import wave
from collections.abc import Callable
from typing import Any

import numpy as np

from app.models.voice import SpeakerVerdict

RATE = 16_000
#: RMS of 16-bit samples. A quiet room is under 100; speech is over 500.
SPEECH_RMS = 250
#: Enough speech to name a voice by. Below it, an embedding is a guess.
#: At one second, on five test voices, no stranger scored over 0.38 against
#: the 0.55 it takes to be the owner. Less audio makes the owner missed more
#: often; it did not make a stranger pass.
ENOUGH_SECONDS = 1.0
#: A "haan" is shorter than that. Between the two only "not them" is believed.
SOME_SECONDS = 0.6
PAUSE_SECONDS = 0.6
#: The quiet inside and just after a word belongs to it: a third of "yes,
#: approve it" is too soft to count as loud. Longer gaps are cut to this.
INSIDE_SECONDS = 0.3
#: The newest part of a long sentence is as good as all of it, and cheaper.
KEEP_SECONDS = 5.0
#: How long having heard the owner goes on counting.
RECENT_SECONDS = 60.0
CHECK_TIMEOUT = 6.0


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(pcm)
    return out.getvalue()


class VoiceWatch:
    def __init__(
        self,
        *,
        voice: Any,
        user_id: str,
        clock: Callable[[], float],
        needed: Callable[[], bool] = lambda: True,
    ) -> None:
        self._needed = needed
        #: The last thing said, kept in case it turns out to matter.
        self._last: tuple[bytes, float, float] | None = None
        self._voice = voice
        self._user_id = user_id
        self._clock = clock
        self._speech = bytearray()
        self._quiet = 0.0
        self._gap = bytearray()
        #: No voiceprint, or no model to compare with: asking for a longer
        #: sentence would not help.
        self.blind = False
        self._check: asyncio.Task[None] | None = None
        #: When each was last heard, by this talk's clock.
        self.owner_at: float | None = None
        self.other_at: float | None = None

    def hear(self, frame: bytes, *, playing: bool) -> None:
        """One microphone frame. `playing`: our own voice is in the room."""
        if playing:
            self._speech.clear()
            self._gap.clear()
            self._quiet = 0.0
            return
        samples = np.frombuffer(frame[: len(frame) // 2 * 2], dtype="<i2").astype(np.float32)
        if not samples.size:
            return
        seconds = samples.size / RATE
        if float(np.sqrt(np.mean(samples**2))) >= SPEECH_RMS:
            self._speech += self._gap
            self._gap.clear()
            self._speech += frame
            self._quiet = 0.0
            del self._speech[: max(0, len(self._speech) - int(KEEP_SECONDS * RATE) * 2)]
            return
        self._quiet += seconds
        if self._speech and self._quiet <= INSIDE_SECONDS + 0.001:
            self._gap += frame
        if self._quiet >= PAUSE_SECONDS and self._speech:
            self._look()

    def _look(self) -> None:
        # Trailing quiet is left off, so silence never adds up to speech.
        self._gap.clear()
        seconds = len(self._speech) / 2 / RATE
        if seconds >= SOME_SECONDS:
            self._last = (bytes(self._speech), seconds, self._clock())
            if self._needed():
                self.look_now()
        self._speech.clear()

    def look_now(self) -> None:
        """Check the last thing said, unless a check is still running; then
        it is kept for `settle` or the next pause."""
        if self._last is None or (self._check is not None and not self._check.done()):
            return
        clip, self._last = self._last, None
        self._check = asyncio.create_task(self._compare(*clip))

    async def _compare(self, pcm: bytes, seconds: float, at: float) -> None:
        match = await self._voice.verify(self._user_id, _wav(pcm), mime_type="audio/wav")
        self.blind = not match.trustworthy or match.verdict is SpeakerVerdict.NOT_ENROLLED
        if self.blind:
            return
        if match.verdict is SpeakerVerdict.OWNER and seconds >= ENOUGH_SECONDS:
            self.owner_at = at
        elif match.verdict is SpeakerVerdict.OTHER:
            self.other_at = at

    async def settle(self) -> None:
        """Finish with whatever has been said up to now."""
        self._look()
        for _ in range(2):
            self.look_now()
            if self._check is not None and not self._check.done():
                await asyncio.wait({self._check}, timeout=CHECK_TIMEOUT / 2)

    @property
    def owner_recently(self) -> bool:
        """The owner was heard in the last minute, and nobody else since."""
        return (
            self.owner_at is not None
            and self._clock() - self.owner_at <= RECENT_SECONDS
            and (self.other_at is None or self.other_at < self.owner_at)
        )

    @property
    def stranger(self) -> bool:
        """The last voice we are sure of was somebody else's."""
        return self.other_at is not None and (
            self.owner_at is None or self.owner_at < self.other_at
        )

    def close(self) -> None:
        if self._check is not None:
            self._check.cancel()
