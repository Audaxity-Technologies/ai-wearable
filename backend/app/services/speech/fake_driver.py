"""A speech driver for tests: a short silent WAV, and a record of what it read."""

from __future__ import annotations

from app.services.speech.base import SpeechResult, pcm_to_wav


class FakeSpeechDriver:
    name = "fake"

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(self, text: str) -> SpeechResult:
        self.spoken.append(text)
        return SpeechResult(
            audio=pcm_to_wav(b"\x00\x00" * 2400), provider=self.name,
            model="fake-tts", voice="fake",
        )

    async def readiness(self) -> tuple[bool, str]:
        return True, "fake:fake-tts"
