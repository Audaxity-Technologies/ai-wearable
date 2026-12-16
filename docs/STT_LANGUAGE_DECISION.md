# What speech-to-text should do with Hindi, English and Hinglish

Settled 2026-12-15, on this product's own recordings rather than on
benchmarks. Everything below is measured output, not a claim from a vendor
page.

## Why this was opened

The transcripts were wrong in a way that was worse than wrong: they were
fluent. One 58-second session came back as

> Hello, what's up? What's up? What's up? What's up? We're doing a video
> about the Outraced program for coaching and preparing for this program.

Nobody said any of that. The spans behind it are the tell — `[7.2-9.2]`,
`[9.2-11.2]`, `[11.2-13.2]`, every one exactly two seconds. That uniform
clock is a decoder loop: having nothing confident to emit, the model repeats
its last output on a fixed beat. "Outraced program" is *Audaxity*.

## Three faults, not one

The model was the most visible and the least of them.

**1. No language was ever pinned.** `pipeline.py` called
`transcribe(audio, filename=filename)`; the driver accepted a `language` and
was never given one. The consequence is visible in the store: session
`25f048ca` has **segment 0 detected as English and segment 1 as Hindi** —
one conversation, one minute, split across two scripts because each
45-second chunk guessed on its own.

**2. `whisper-large-v3-turbo`.** The distilled variant, pruned hardest on
multilingual decoding. Chosen for $0.04/audio-hour against $0.111.

**3. No vocabulary.** Every name in the user's own ledger was available and
none was sent.

## The runs

Three real segments, six configurations, `temperature=0`.

| # | Configuration | Result |
|---|---|---|
| 1 | turbo, no language | Loops. Garbles the back half of the longest file. |
| 2 | large-v3, no language | **Detected Urdu. Returned Arabic script.** Twice of three. |
| 3 | large-v3, `language=hi` | Devanagari, moderately garbled, usable meaning in places. |
| 4 | large-v3, `language=en` | Coherent English. Good. |
| 5 | large-v3, `hi` + vocabulary prompt | **Collapsed.** Worse than run 3. |
| 6 | turbo, `language=hi` | Garbage. |
| 7 | **large-v3, `/audio/translations`** | **Best by a distance.** |

### Run 7, verbatim

> Bro, I have to do a lot of work today. I had to make a demo video. I had to
> work on outreach — Coaching, School, Private College. I had to do that too.
> I had to put local in cloud. I had to bring hardware components. […] No
> problem, you can set an alarm for tomorrow. Set an alarm for tomorrow at 6.

The same audio under the shipped configuration (run 1):

> बाई फक आया बहुत काम करना है आश्क बाई डेमो वीडियो बनाने थे मुझे आउट्रीट से काम
> करना था […] पता है बाइच और कोब्वो को जंब यहां अदए सबस्क्राइब कोई अलाम को सुमत्रेस में

The second one is unusable. The first contains **a real commitment** — "set
an alarm for tomorrow at 6" — which is exactly what this product exists to
catch, and which every other configuration returned as noise.

## What was decided

**Translation is the default.** `TRANSCRIPTION_MODE=translate` sends audio
to Whisper's translation task, which renders any spoken language as English.
All three required inputs then work: English passes through, Hindi is
understood, Hinglish is understood. What it gives up is the original wording
— a Hindi speaker's transcript is in English. That is a real loss and the
reason the mode is configurable.

**`whisper-large-v3` is the floor.** Turbo's saving bought unusable text.

**There is no `auto` setting, deliberately.** Run 2 is why. Whisper's own
detection read Hindi as Urdu and disagreed with itself inside one session;
offering it as an option would be offering the bug back. `config.py` states
this and a test holds it.

**The vocabulary prompt was not adopted for Whisper.** This reverses an
earlier recommendation of mine. Whisper's `prompt` is a *continuation*
prompt, not a term list: an English term list while decoding Hindi derailed
it (run 5). The other backend's `hotwords` result does not transfer, because
`hotwords` is a faster-whisper feature and not the same mechanism. A real
term list exists only on Gemini Transcribe 1, as `custom_vocabulary`.

## The better VAD

The device gate in `gate.py` judges "evidence the device reports". Every real
recording in the store arrived with `speech_ms` unset and `peak` mostly
unset, so it failed open and judged nothing. The device-side fix is the
unbuilt PCM work in `docs/PCM_CAPTURE_DECISION.md`.

A better instrument was already in the response and being discarded. Whisper
publishes three statistics per decode window, and `confidence.py` now reads
all three:

- **`no_speech_prob`** — the model's own voice-activity detection, a real
  acoustic judgement of the waveform. This is the signal `gate.py` says it
  cannot compute without rewriting native capture. It was there all along.
- **`compression_ratio`** — text length over compressed length, so it rises
  with repetition. On the looping segment it was the *only* signal that
  moved: the model was confident (`avg_logprob` −0.17) and sure it heard
  speech (`no_speech_prob` 0.25).
- **`avg_logprob`** — mean token confidence, never used alone, because
  accents and code-switching both depress it.

Thresholds are Whisper's own (0.6 / −1.0 / 2.4), unchanged. They describe
what the model calls a failed decode; inventing numbers from three
recordings of one speaker would be overfitting.

A second gap was in `hallucination.py`. Its loop rule needs six words and
looks *within* one span, and the real loop was four consecutive spans of
three words each. `_echoes` now reads across spans: three or more
consecutive spans carrying the same sentence collapse to the first. Two in a
row survives, because people say "sorry, sorry".

## Gemini Transcribe 1, built but unmeasured

`gemini_driver.py` is written and wired, and **has never run** — this
project's `GEMINI_API_KEY` is empty. Nothing below is measured.

Google's docs state it "switches between languages dynamically when speakers
code-switch", which is the actual shape of the problem rather than a way
around it, and it takes a `custom_vocabulary` of up to 1,000 terms, which
this product can fill from its own ledger. About $0.19/audio-hour.

Diarization (8 speakers, recordings under 15 minutes) is documented and
deliberately not requested: `spk:0` in one 45-second segment is not `spk:0`
in the next, so asking would produce attribution we cannot honestly join up.
Doing it properly means diarizing a whole session, which changes how audio is
stored.

## The output is not reproducible

Measured 2026-12-15, after the change: the same segment, same request,
`temperature=0`, came back as "Hello what's up How are you all" once and
"Hello, Whatsup, How are you guys?" the next. Greedy decoding is requested
and the server still does not promise the same words twice. A capture
receipt can state what audio was held and what was asked of it; it cannot
promise that re-running reproduces the transcript.

## A residual loop this did not fix

The same run still shows "How will we do all this?" on four of fourteen
spans, with one unrelated span between two of them. `_echoes` only collapses
*consecutive* runs, so interleaved repetition survives.

It was left alone deliberately. The obvious extension - the same sentence
three times inside a short window - cannot be separated from legitimate
speech on the evidence available: "Right." three times across a conversation
is a conversation, and on one file there is no signal distinguishing the two
beyond taste. Tuning this needs more recordings than three, and guessing now
would cost real speech to remove filler.

The meaning survives, which it did not before. That is the difference that
mattered.

## Cost

Per user-month at two hours a day: $2.40 on turbo, $6.66 on large-v3,
roughly $11.40 on Gemini. The VAD work is what pays for this — the device
gate removes 50–80% of billable segments once it actually runs.

## Operational note

`whisper-large-v3` is limited to **10 requests per minute** on Groq's
on-demand tier, against a higher ceiling for turbo. At 45-second segments
that is 10 segments a minute across all users. 429 is already in
`RETRYABLE_STATUS` and the pipeline backs off, so this degrades as delay
rather than loss — but it is a real ceiling and the first thing to hit at
any scale.
