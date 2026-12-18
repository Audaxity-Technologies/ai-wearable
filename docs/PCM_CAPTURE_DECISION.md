# Where the PCM comes from

Items 7 and 8 of [OMI_ADOPTION_PLAN.md](OMI_ADOPTION_PLAN.md) both stopped at
the same wall: Silero VAD and speaker embeddings consume raw 16 kHz PCM, and
nothing in this product has any. This decides where it comes from.

## What we have today

`CaptureService.kt` records with `MediaRecorder`: **44.1 kHz, AAC, 128 kbps**.
Its only acoustic output is `getMaxAmplitude()`, a peak meter sampled every
500 ms. The backend holds encoded blobs and has no decoder, no numpy and no
onnxruntime. iOS has no native capture service at all and uses the Expo
recorder with the energy gate in `mobile/src/recording/vad.ts`.

So there is no PCM anywhere, on either side.

## The finding that decides it

**We are recording about four times more audio than anything downstream can
use, and fixing that hands us the PCM for free.**

Whisper resamples to 16 kHz mono internally. Silero requires 16 kHz mono and
nothing else. We capture 44.1 kHz stereo-capable AAC at 128 kbps, which no
consumer of this audio benefits from:

| | bytes/s | 45 s segment | 16-hour day |
|---|---|---|---|
| Today: 44.1 kHz AAC 128 kbps | 16 KB | 720 KB | 922 MB |
| Proposed: 16 kHz mono AAC 32 kbps | 4 KB | 180 KB | 230 MB |
| Raw PCM 16 kHz 16-bit mono | 32 KB | 1.44 MB | 1.8 GB |

Two things follow. First, **the bitrate change pays for itself on bandwidth
alone**, before any VAD: a quarter of the bytes, on a product designed for
all-day wear on mobile data. Second, **uploading PCM is not an option** — it
is twice as expensive as what we send now — so whichever path we take keeps an
encoder.

And the change that gets us to 16 kHz is `AudioRecord`, which *is* the PCM
source. The decision therefore is not "is Silero worth a capture rewrite". The
capture change is justified on its own, and having made it we are holding
exactly the buffers Silero wants.

## The options

### A. On-device, in Kotlin — **chosen**

`AudioRecord` at 16 kHz mono for capture, `MediaCodec` for AAC encoding,
Silero via `com.microsoft.onnxruntime:onnxruntime-android` called from the
capture service.

**Why Kotlin and not the React Native bridge.** `vad.ts` already records why,
about its own problem: "Android throttles JavaScript timers once the app is
backgrounded — which is precisely when this product is supposed to be
working". Capture was moved into a foreground service for that reason. A VAD
on the JS side would be throttled in exactly the hours it exists to cover, so
`onnxruntime-react-native` is the wrong runtime for us however convenient it
looks.

What it gets us, in the order the product cares:

- **The STT bill.** ~94% of variable cost, and the gate runs before upload, so
  the request is never made. Removing 50–80% of audio seconds takes a 16-hour
  day from 57,600 billable seconds to 11,500–28,800. Groq's free tier is
  28,800/day, so at the optimistic end a full day fits inside it and at the
  pessimistic end it is still roughly double. VAD alone does not settle the
  free-tier question; it makes it a question rather than a certainty.
- **A quarter of the bytes**, from the sample-rate change.
- **Silence never leaves the phone.** Not a cost saving but consistent with
  how the rest of this product is built, and it is free here.
- **Battery**, by not waking the radio for audio nobody will read.

### B. Server-side Silero — rejected as the primary path

Decode the uploaded blob, run the model in Python.

Testable here, works for every platform at once including iOS, and needs no
mobile release. But it saves only the STT request and none of the upload,
battery or privacy benefit; the silence has already been paid for by the time
we judge it. It also means adding numpy, onnxruntime and an audio decoder to a
dependency list that is ten lines on purpose — and Python 3.13 removed
`audioop`, so there is no standard-library route to PCM, leaving an ffmpeg
subprocess as the realistic option.

Worth keeping as a **fallback for iOS specifically** if an iOS capture service
never materialises, since that platform has no native gate at all.

### C. Better features without a model — rejected

`AudioRecord` gives us PCM, from which zero-crossing rate and spectral
flatness are cheap and need no runtime or model asset. Rejected because it
does not fix the actual failure: `vad.ts` already states that an energy gate
cannot tell a television or a fan from a conversation, and hand-rolled
spectral features are a worse version of what a 2 MB model does properly.

## What stays as it is

The server gate built in item 7 (`backend/app/services/transcription/gate.py`)
stays, and its reasoning is unchanged: the device gate does not run
everywhere. It remains the second line for iOS, for older installed builds,
and for any metering failure, and it still fails open when a segment arrives
with no measurement.

The split between the two is also unchanged and deliberate: **the device drops
only on level, and the server applies the duration rule.** A device drop
deletes the file and cannot be reconsidered; a server skip keeps the audio,
keeps it re-transcribable, and can show the user what was measured.

## The licence, since it nearly blocked this

Silero VAD's `LICENSE` is **MIT** — "Copyright (c) 2020-present Silero Team",
standard MIT text, no commercial restriction. This is worth stating plainly
because several mirrors and PyPI pages carry a `License: CC BY-NC 4.0` badge,
which would bar commercial use outright. In the upstream repository that
string appears only as the *alt text* of a badge whose image reads MIT and
whose link points at the MIT LICENSE file — a stale copy-paste in their README,
not a second licence.

One residual question: the LICENSE does not explicitly say it covers the model
*weights*, only the repository. Confirm against the weights' own distribution
before the asset ships, and add it to [NOTICE](../NOTICE) at that point.

## Constants, so the day of debugging is paid once

From `utils/stt/local_vad.py` and confirmed against the upstream model card:

- 16 kHz, fixed. The model takes no other rate.
- **512-sample windows** (32 ms).
- A **64-sample context tail prepended to each inference call**. Their comment:
  "The context is critical — without it the recurrent state cannot track
  speech across chunks and probabilities stay near zero."
- Recurrent state shape **(2, 1, 128)**, zeroed at the start, carried between
  chunks, reset between independent streams.
- Model ~2.3 MB as ONNX.

## Risks, and what to do about each

**A bug here loses recordings**, which is the one failure this product refuses
(see `docs/` on the capture receipt). We would be taking ownership of the
encoder that `MediaRecorder` currently provides.

*Mitigation, and the first task:* put the decision logic — window framing,
state carry, the two thresholds, minimum speech and silence durations — in a
**pure Kotlin class with no Android dependencies**, and add a JVM unit test
source set to the `wake-lock` module. The module has no tests today, and this
is the part that can be tested without a device. The inference call and the
`AudioRecord`/`MediaCodec` plumbing stay thin around it.

**Android only.** iOS keeps the energy gate and the server gate until it has a
capture service of its own. Say so rather than implying parity.

**Unverifiable in a session without a device.** Everything above the pure
class ships on a real build and nowhere else. Keep the `MediaRecorder` path
behind a flag until the new one has run for a full day against the capture
receipt, and compare the two on the same wear: the receipt already
distinguishes covered, gap, skipped and silent, which is exactly the
instrument needed to judge whether the new gate is dropping speech.

## Order

1. Pure Kotlin gate class + JVM tests. No capture change, nothing shipped.
2. `AudioRecord` + `MediaCodec` at 16 kHz mono, behind a flag, `MediaRecorder`
   still the default. This alone is the bandwidth win and is worth shipping
   on its own.
3. Silero: bundle the model, wire inference in the service, gate before the
   segment is written. Compare against the receipt for a full day of wear.
4. Speaker embeddings (plan items D3–D5) reuse the same PCM, and only then
   become a question about an embedding model rather than about capture.
