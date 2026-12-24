"""Audio in, model features out, for the speaker-embedding model.

Two steps, both deterministic and CPU-only:

- `decode` turns whatever the phone uploaded (m4a/AAC, wav, webm) into
  16 kHz mono samples. PyAV carries its own ffmpeg, so the server needs no
  system package for it.
- `fbank` computes 80-bin log mel filterbanks the way Kaldi does, which is
  what the WeSpeaker models were trained on: 25 ms frames every 10 ms, a
  Povey window, pre-emphasis 0.97, power spectrum, mel bins from 20 Hz to
  Nyquist, then mean normalisation over time. Written in numpy because the
  usual implementation (`torchaudio.compliance.kaldi`) would bring torch,
  which does not fit the hosted server's memory.
"""

from __future__ import annotations

import io
from functools import lru_cache

import numpy as np

SAMPLE_RATE = 16_000
FRAME_LENGTH = 400  # 25 ms
FRAME_SHIFT = 160  # 10 ms
FFT_SIZE = 512
MEL_BINS = 80
LOW_FREQ = 20.0
PREEMPHASIS = 0.97


def decode(audio: bytes) -> np.ndarray:
    """16 kHz mono samples, as int16-scaled float32 (Kaldi's convention)."""
    import av  # noqa: PLC0415 - optional dependency, loaded on first use

    chunks: list[np.ndarray] = []
    with av.open(io.BytesIO(audio)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("no audio stream")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32)


def _mel(freq: np.ndarray | float) -> np.ndarray | float:
    return 1127.0 * np.log(1.0 + np.asarray(freq) / 700.0)


@lru_cache(maxsize=1)
def _mel_banks() -> np.ndarray:
    """(FFT_SIZE // 2 + 1, MEL_BINS) triangular weights, Kaldi's layout."""
    bins = FFT_SIZE // 2
    width = SAMPLE_RATE / FFT_SIZE
    mel_low, mel_high = _mel(LOW_FREQ), _mel(SAMPLE_RATE / 2)
    delta = (mel_high - mel_low) / (MEL_BINS + 1)
    mels = _mel(np.arange(bins) * width)
    banks = np.zeros((bins + 1, MEL_BINS), dtype=np.float32)
    for b in range(MEL_BINS):
        left = mel_low + b * delta
        center, right = left + delta, left + 2 * delta
        up = (mels - left) / (center - left)
        down = (right - mels) / (right - center)
        banks[:bins, b] = np.maximum(0.0, np.minimum(up, down))
    return banks


@lru_cache(maxsize=1)
def _window() -> np.ndarray:
    n = np.arange(FRAME_LENGTH)
    return np.power(0.5 - 0.5 * np.cos(2 * np.pi * n / (FRAME_LENGTH - 1)), 0.85).astype(
        np.float32
    )


def fbank(samples: np.ndarray) -> np.ndarray:
    """(frames, 80) mean-normalised log mel features. Empty if too short."""
    if samples.size < FRAME_LENGTH:
        return np.zeros((0, MEL_BINS), dtype=np.float32)
    count = 1 + (samples.size - FRAME_LENGTH) // FRAME_SHIFT
    index = np.arange(FRAME_LENGTH)[None, :] + FRAME_SHIFT * np.arange(count)[:, None]
    frames = samples[index].astype(np.float32)
    frames -= frames.mean(axis=1, keepdims=True)
    shifted = np.concatenate([frames[:, :1], frames[:, :-1]], axis=1)
    frames = frames - PREEMPHASIS * shifted
    frames *= _window()
    spectrum = np.abs(np.fft.rfft(frames, n=FFT_SIZE, axis=1)) ** 2
    energies = spectrum.astype(np.float32) @ _mel_banks()
    feats = np.log(np.maximum(energies, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)
