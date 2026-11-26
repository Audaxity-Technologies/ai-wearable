# Context prompt

A single paste-in brief for any new assistant, collaborator or tool session.
Everything below is a snapshot of 2026-11-26; the authoritative detail lives in
the docs it names.

---

You are working on **Audaxity**, an AI wearable-memory product. Read this as
project context before answering.

## What it is

An ambient conversation recorder that turns speech into *judgement*, not notes.
You record a conversation (phone mic today, an ESP32-S3 band later), and the
backend transcribes it, extracts what was actually committed to, resolves the
dates, writes selective long-term memory about people and projects, proposes
actions, and waits for the user to approve each one before anything executes.

The thesis: transcription is a commodity, so the product is interpretation plus
trust. Three things carry that:

- **Speech acts as data.** Every extracted item is typed
  `commitment | assignment | suggestion | decision | requirement | question | discussion`
  with an `owner` (which may legitimately be `unknown` or `group`), a verbatim
  `source_quote`, a confidence, and a date with its own resolution verdict.
  "I'll send it", "you should send it", "maybe we should" and "we need to" land
  in different buckets. Nothing without a verifiable source quote is ever stored.
- **Nothing acts without approval.** Approval is the only transition into
  execution, every execution is idempotent, and the card always shows the quote
  and the reason.
- **Honest uncertainty.** `unknown`, `ambiguous` and `uncertain` are first-class
  answers everywhere — in owner attribution, date resolution and speaker
  verification — because a confident wrong answer is the failure that makes
  people stop wearing these devices.

Audience: two people, Pulkit (CEO) and Manan (CTO). India-based, so Hindi,
Urdu-script Hindi and Hinglish speech are first-class, not an i18n afterthought.

## Architecture in one breath

The band is not special; it is one of three clients of the same ingest API.

`phone / file upload / band → POST /v1/ingest/audio → FastAPI gateway →
in-process pipeline worker (transcribe → analyze → memory → tasks → actions) →
repository layer (JSON today, Postgres later) → Expo app (record · review ·
approve)`

- **Backend:** Python, FastAPI + Pydantic, async. Hard rule: services never
  import FastAPI, routes contain no logic. Everything external sits behind a
  Protocol — transcription, LLM, blob storage, repositories, executors, speaker
  model — so drivers swap without touching the pipeline.
- **STT:** Groq `whisper-large-v3-turbo`, with a local Faster-Whisper driver
  behind the same interface. **LLM:** Groq (Llama) primary, Gemini secondary.
  Extraction runs at temperature 0 with a fixed seed; Groq's seed is best-effort,
  so a full-drop result is retried once.
- **Storage:** JSON files with per-collection locks and atomic writes, single
  process only. Audio on local disk, Cloudflare R2 at deploy. Queue is an
  `asyncio.Queue` plus a persisted job record — no Redis.
- **Mobile:** Expo / React Native / TypeScript, expo-router, TanStack Query +
  Zustand, expo-sqlite outbox for offline-first segment upload. Needs a native
  dev build (not Expo Go) for background capture.
- **Sessions** group 30–60 s segments; every segment is client-UUID'd and
  idempotent on ingest, so retries are safe. The pipeline is a persisted status
  machine, so a crash resumes instead of restarting.
- **Dev hosting:** laptop plus Cloudflare Tunnel (`cloudflared` vendored at
  `tools/cloudflared.exe`); no deploy step yet.

Layout: `backend/` (app/api/v1, app/services, app/repositories, app/models,
tests, evals, scripts), `mobile/` (Expo app), `docs/`, `scripts/`, `tools/`.

## How far it has got

Working end to end on a real Android phone (OPPO, ColorOS/Android 16): record →
segmented upload → transcribe → extract speech acts → resolve dates → write
memory → propose actions → approve → execute, plus auth, push notifications,
grounded Ask with citations, and a daily briefing.

Built and shipped:

- Phases 0–8 and 10–13 of the original plan: ingest, transcription, analysis,
  memory with entity resolution and conflicts, tasks, action proposal and an
  idempotent approval state machine, Ask, the Expo app, auth/push/tunnel.
- **Google execution:** OAuth, calendar events idempotent via client-supplied
  event id, all-day reminders. Gmail is drafts-only and **off by default** —
  `gmail.compose` turned out to be a restricted scope that *can* send, so no
  mail scope is requested at all.
- **Tier-1 differentiators:** media and bystander suppression, the
  capture-integrity receipt (`captured` vs `gap` vs `silent` — a gap and a
  silence mean opposite things), the open-loops ledger (what you owe, what
  you're owed, since when, from which quote; unattributed loops are never
  silently filed against the user), and owner voice enrolment.
- **Memory phases A–E and G:** coarse place capture, `Person` identity with
  aliases and merge, the utterance index (one row per utterance, with speaker,
  addressee, place, act), the question parser, bi-temporal facts
  (`valid_from`/`valid_to` separate from `observed_at`, which is what answers
  "when did the launch date change?"), and a retrieval eval set.
- **Mobile UI** for the memory features: Recall, participants, timeline, changes,
  loops, people, memory.
- **Survivability work** for a full day in a pocket: VAD and an energy gate,
  clock-driven segment rotation, a partial wake lock, a microphone foreground
  service, idle session close, and a server-side sweep for sessions the app
  never got to close.
- **Reminders hand off to the phone's own alarm clock.** An alarm is offered for
  anything at a known hour, both halves are offered when morning/evening is
  genuinely unclear, and the push notification leads with the soonest timed item.
- **Hindi / Urdu-script / Hinglish clock reading:** "kal paanch baje",
  "tomorrow at 6", "4 tomorrow", "7 in the morning". A bare hour resolves
  AMBIGUOUS on purpose — a 6 o'clock school run is not a 6 o'clock dinner.

Measurement: ~587 backend test functions across 39 files; the extraction eval
runs 9 cases at 33/33 on items, act, owner and date with zero spurious
extractions, at temperature 0 with a fixed seed. Single eval runs are not
trusted — one "8/8" turned out to be 1-in-3 flaky when repeated.

## What is broken, blocked or deliberately inert

- **The speaker model is unvalidated and cannot act.** The driver sits behind a
  Protocol with `trustworthy = False`, so `SpeakerMatch.is_owner` can never
  return true whatever similarity it computes. Measurement tooling and a
  recording protocol exist; what is missing is 8+ owner and 8+ impostor clips
  from the real device. Published 0.1–3% EER figures are clean-corpus and
  domain shift dominates. Until then most open loops land in `unattributed`.
- **Media suppression is a prompt rule**, one instruction competing with a
  dozen-plus others. The durable version is an audio classifier ahead of
  transcription, which also saves money.
- **Background recording with the screen off** is partly solved: the foreground
  service captures continuously, but the JS interval that rotates and uploads
  segments stalls at lock without the wake lock, producing one unbounded file.
- **JSON storage dies at the second process**, not the hundredth user.
- **The ESP32 band is deferred by decision**; the ingest API already accepts
  `source: "band"`, so it is a separate track.
- **Gmail drafting cannot ship** without restricted-scope verification and a
  CASA assessment.

## Where it is going

Priority order from `docs/ROADMAP.md`, re-priced after Neo Sapien shipped four
previous differentiators at ₹12,999 with no subscription:

1. Validate the speaker model on real audio — unlocks the ledger.
2. Repository conformance tests — cheap insurance for the Postgres migration.
3. Entity-scoped Ask and the rest of the "make memory answerable" path.
4. Deepen VAD — STT is ~94% of variable cost (~$2.40/user/month at 2h/day
   against $0.15 for all LLM work).
5. Media suppression → audio classifier.
6. Embeddings, last and deliberately, as a *ranker inside* the structured
   filter, never as the retrieval system: they are specifically bad at negation,
   time and who-said-it.
7. Then, on evidence: price-check card (the only item with revenue attached),
   weekly review, agentic voice commands, consent mode, an MCP server exposing
   the user's memory to Claude and ChatGPT.
8. Forced rather than chosen: Postgres + pgvector, a second STT provider
   (Groq's free tier is 7,200 audio-seconds/hour — one continuous user).

Roughly six weeks of focused work to the demo that matters: "what did Pulkit and
I decide that day", answered with citations.

## Explicitly not building

Summary templates (PLAUD's "10,000+" is an admission the product can't tell what
you need), always-on by default (deliberate capture is a product position),
voiceprinting every speaker (a biometric database of people who never consented),
and sending email (a wrong calendar event costs a correction; a wrong sent email
costs a relationship).

## How to work on it

- Read `docs/ARCHITECTURE.md` for design and phase history,
  `docs/MEMORY_ARCHITECTURE.md` for the retrieval plan, `docs/ROADMAP.md` for
  what to do next, `docs/COMPETITIVE_LANDSCAPE.md` for why, and
  `docs/BACKGROUND_CAPTURE.md` / `docs/DEV_BUILD.md` for the Android reality.
- `app/services/llm/prompts.py` is a product file. Never edit it without running
  `scripts/run_eval.py`, and never trust a single run.
- Measure on real speech before believing a diagnosis. Most bugs this month were
  found by following one real conversation through the pipeline, and more than
  one green test turned out to have locked a bug in.
- Run exactly one backend worker. Keep the JSON store single-process.
