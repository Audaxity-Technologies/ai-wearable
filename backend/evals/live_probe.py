"""Talk to the live service for real, over the bench's invented life.

    python -m evals.live_probe

Speaks invented questions (Gemini's own TTS, cached in the temp folder) at
real speed and prints what was heard, searched and said, and how long after
the last word the reply began. Uses the configured Gemini key.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

from app.config import Settings
from app.models.actions import Action
from app.models.tasks import Task
from app.models.users import User
from app.repositories.json_repo import JsonRepository
from app.services.live import LiveService
from app.services.speech.factory import build_speech_driver
from evals.memory_bench.production import USER, build

LINES = [
    "Papa ke ghutne ki surgery kab hai?",
    "Accha, aur Sana kitna charge karti hai?",
    "Kal dopahar do baje dentist ko call karna hai, yaad dila dena.",
    "What did the investor say when we first met him?",
    "Mera blood group kya hai?",
]


async def spoken(text: str, driver) -> bytes:
    """16 kHz mono PCM of somebody saying it."""
    cache = Path(tempfile.gettempdir()) / f"live_probe_{abs(hash_of(text))}.wav"
    if not cache.exists():
        cache.write_bytes((await driver.synthesize(text)).audio)
    with wave.open(str(cache)) as w:
        rate, raw = w.getframerate(), w.readframes(w.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    count = int(len(samples) * 16000 / rate)
    at = np.linspace(0, len(samples) - 1, count)
    return np.interp(at, np.arange(len(samples)), samples).astype(np.int16).tobytes()


def hash_of(text: str) -> int:
    import zlib

    return zlib.crc32(text.encode())


async def main() -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    settings = Settings()
    driver = build_speech_driver(settings)
    clips = [await spoken(line, driver) for line in LINES]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        retrieval = await build(root)
        await retrieval.retrieve("warm up", user_id=USER)
        actions = JsonRepository(root / "actions.json", Action)
        service = LiveService(
            settings=settings, retrieval=retrieval, actions=actions,
            tasks=JsonRepository(root / "tasks2.json", Task),
        )
        user = User(id=USER, email="k@example.com", password_hash="x",
                    display_name="Kabir", tz="Asia/Kolkata")
        turn_over, ready = asyncio.Event(), asyncio.Event()
        state = {"spoke": 0.0, "first": None, "you": "", "it": "", "bytes": 0}

        async def microphone():
            await ready.wait()
            silence = b"\x00" * 3200
            for line, clip in zip(LINES, clips, strict=True):
                state.update(first=None, you="", it="", bytes=0)
                turn_over.clear()
                for i in range(0, len(clip), 3200):
                    yield clip[i:i + 3200]
                    await asyncio.sleep(0.1)
                state["spoke"] = time.monotonic()
                waited = time.monotonic()
                while not turn_over.is_set() and time.monotonic() - waited < 30:
                    yield silence
                    await asyncio.sleep(0.1)
                print(f"\nSAID   {line}\nHEARD  {state['you'].strip()}\n"
                      f"REPLY  {state['it'].strip()}\n"
                      f"       first sound {state['first'] or -1:.1f}s after the last word, "
                      f"{state['bytes'] / 48000:.1f}s of speech", flush=True)
            yield '{"type": "done"}'

        frames = microphone()

        async def receive():
            return await anext(frames, None)

        async def send(message):
            if isinstance(message, bytes):
                if state["first"] is None and state["spoke"]:
                    state["first"] = time.monotonic() - state["spoke"]
                state["bytes"] += len(message)
            elif message["type"] == "ready":
                ready.set()
            elif message["type"] == "transcript":
                state["you" if message["role"] == "you" else "it"] += message["text"]
            elif message["type"] == "turn_complete":
                if state["bytes"]:
                    turn_over.set()
            elif message["type"] in ("working", "ended", "interrupted"):
                print("  ..", message, flush=True)

        await service.converse(user, receive, send)
        for a in await actions.list():
            print("\nAPPROVAL", a.title, a.payload)


if __name__ == "__main__":
    asyncio.run(main())
