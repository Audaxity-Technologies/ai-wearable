"""A real speaker-embedding model: WeSpeaker ResNet34 (VoxCeleb, LM), ONNX.

Chosen because it is the model pyannote itself uses for speaker embeddings,
it ships as one 26 MB ONNX file, and onnxruntime runs it on a CPU in tens of
milliseconds a clip - with no torch, so it fits the hosted server. Licence:
CC BY 4.0 (WeSpeaker, https://github.com/wenet-e2e/wespeaker); credited in
the backend README.

256-dimensional embeddings, compared by cosine. Thresholds below are this
model's own, not the module defaults: its same-speaker cosines on short,
phone-recorded clips sit lower than the 0.72 the defaults were written for.
They are deliberately conservative - a wrong "this was you" credits someone
else's promise to the user - and a profile can still override them.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import numpy as np

from app.services.voice.audio import SAMPLE_RATE, decode, fbank

MODEL_ID = "wespeaker-resnet34-lm-v1"
OWNER_THRESHOLD = 0.55
OTHER_THRESHOLD = 0.35
#: Below this much speech an embedding is mostly noise; such spans get no
#: speaker rather than a guess.
MIN_SECONDS = 1.0
#: Longest stretch given to the model at once. Its memory grows with length
#: (45 s takes about 300 MB, the hosted server has 512), so somebody who
#: forgets to press Stop must not be able to bring the server down.
PIECE_SECONDS = 12.0
#: Pieces of one long recording that are listened to, spread across it.
MAX_PIECES = 5


def _pieces(samples: np.ndarray) -> list[np.ndarray]:
    longest = int(PIECE_SECONDS * SAMPLE_RATE)
    if samples.size <= longest:
        return [samples]
    count = min(MAX_PIECES, -(-samples.size // longest))
    starts = np.linspace(0, samples.size - longest, count).astype(int)
    return [samples[start : start + longest] for start in starts]


class OnnxSpeakerEmbeddingDriver:
    owner_threshold = OWNER_THRESHOLD
    other_threshold = OTHER_THRESHOLD

    def __init__(self, model_path: Path) -> None:
        self._path = model_path
        self._session = None
        self._lock = threading.Lock()

    @property
    def trustworthy(self) -> bool:
        return True

    @property
    def model_id(self) -> str:
        return MODEL_ID

    def _load(self):  # noqa: ANN202
        with self._lock:
            if self._session is None:
                import onnxruntime as ort  # noqa: PLC0415

                options = ort.SessionOptions()
                # One thread: the server has a fraction of one CPU, and
                # oversubscribing it slows every request, not just this one.
                options.intra_op_num_threads = 1
                options.inter_op_num_threads = 1
                self._session = ort.InferenceSession(
                    str(self._path), options, providers=["CPUExecutionProvider"]
                )
            return self._session

    async def readiness(self) -> tuple[bool, str]:
        if not self._path.is_file():
            return False, f"voice model missing at {self._path.name}"
        return True, MODEL_ID

    def embed_samples(self, samples: np.ndarray) -> list[float]:
        """Embed 16 kHz samples (int16 scale). Raises if too short."""
        if samples.size < int(MIN_SECONDS * SAMPLE_RATE):
            raise ValueError("too little audio to recognise a voice")
        session = self._load()
        total = 0.0
        for piece in _pieces(samples):
            (out,) = session.run(None, {"feats": fbank(piece)[None, :, :]})
            vector = np.asarray(out[0], dtype=np.float64)
            total = total + vector / (float(np.linalg.norm(vector)) or 1.0)
        norm = float(np.linalg.norm(total))
        if norm == 0:
            raise ValueError("empty voiceprint")
        return (total / norm).tolist()

    async def embed(self, audio: bytes, *, mime_type: str) -> list[float]:
        def run() -> list[float]:
            return self.embed_samples(decode(audio))

        return await asyncio.to_thread(run)

    async def decode(self, audio: bytes) -> np.ndarray:
        return await asyncio.to_thread(decode, audio)

    async def embed_many(self, clips: list[np.ndarray]) -> list[list[float] | None]:
        """One embedding per clip; None for a clip too short to judge."""

        def run() -> list[list[float] | None]:
            out: list[list[float] | None] = []
            for clip in clips:
                try:
                    out.append(self.embed_samples(clip))
                except ValueError:
                    out.append(None)
            return out

        return await asyncio.to_thread(run)
