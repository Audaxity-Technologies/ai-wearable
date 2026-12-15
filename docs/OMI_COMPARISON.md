# Omi, in detail — and the pick list

Researched 2026-12-14 from `github.com/BasedHardware/omi`, `docs.omi.me`
(including `llms.txt`, the full nav index) and `omi.me`. Figures marked
**(claim)** are theirs. Two documentation inconsistencies found and noted
inline; where their own pages disagree, both readings are given.

This sits beside [COMPETITIVE_LANDSCAPE.md](COMPETITIVE_LANDSCAPE.md), which
covered Omi in one paragraph. This is the full read, because Omi is the only
competitor whose entire implementation is readable, and therefore the only one
we can copy from rather than guess at.

---

## 1. What Omi actually is

Not a wearable company with an app. **A capture platform with a wearable
attached.** The pendant is one of four capture sources (pendant, phone, Mac,
web); everything that matters is the backend and the third-party surface on
top of it.

### Repo anatomy (MIT, 14.2k stars, 2.7k forks, ~60k commits on main)

| Directory | What it is | Stack |
|---|---|---|
| `app/` | Mobile app, iOS + Android | Flutter/Dart |
| `backend/` | The API | Python, FastAPI, Firestore, Redis, GPU services |
| `backend-go/` | A second backend, unmentioned in the README | Go |
| `desktop/macos/` | Mac app + a local Python desktop backend | Swift, SwiftUI |
| `desktop/windows/` | Windows app (run from source, no installer) | Node |
| `omi/` | Pendant firmware | nRF, Zephyr, C |
| `omiGlass/` | Camera+audio glasses | ESP32-S3, C |
| `sdks/` | Device SDKs | Python, Swift, React Native |
| `mcp/` | The MCP server | — |
| `web/personas-open-source/` | Persona web app | Next.js |
| `plugins/`, `contracts/`, `contract_tests/` | App platform, API contracts | — |
| `infrastructure/opentofu/` | IaC | OpenTofu |

Backend components named in their architecture diagram: **Listen (REST),
Pusher (WS), VAD (GPU), Diarizer (GPU), STT, Firestore, Redis, LLMs.** Note
what has a GPU next to it: VAD and diarization are services, not prompt rules.

### The product, as sold

- **Pendant $129**, 2.5 × 1.5 cm, 2 mics, BT + Wi-Fi, 2–3 day battery,
  **records offline and syncs later**, iOS 15+/Android 7+/Mac/web **(claim)**.
- Free: records everything, transcript + recap + to-dos "ready later", search,
  **Ask Omi 30 questions/month**. **Pro $29.99/mo or $269/yr**: live
  transcript, better model, "know who said what", 1,000 questions/month,
  ChatGPT/Claude access to every conversation, Telegram.
- Accessories: wrist band $29.99, charger $29.99, **firmware dev kit $59.99**.
- 25+ languages, custom vocabulary, 30-day money-back, 1-year warranty,
  300,000+ professionals **(claim)**.
- Privacy copy: TLS + AES-256 at rest, no training without permission, delete
  anytime, "run it locally" **(claim)** — though their own BYOK page says
  plainly: *"Neither one makes Omi fully local."*

---

## 2. How it works, stage by stage

**Capture** — BLE from pendant to phone, or phone mic, or Mac. Devices with
storage record standalone and sync ("Transcribe Later" goes through the same
pipeline).

**Transcription** — the app streams audio to the backend **over WebSocket**;
the backend decodes, calls STT, and streams segments back in near real time.
Segment fields: `text`, `start`, `end`, `speaker_id` (a per-conversation key,
explicitly "not a name or a head count"), `is_user`, `person_id`,
`recurring_voice_id`.

**Diarization and identity** — a GPU diarizer splits voices inside one
conversation; each voice is compared against the owner's enrolled speech
profile; naming a voice stores it under the user's `people` for future
recognition. Unnamed voices that recur get private `recurring_voice`
profiles at batch finalization. Display names resolve owner → named person →
neutral label.

**Close** — the backend closes a conversation when "nobody has spoken for a
while" (no threshold published). Then: title, overview, category, action
items, calendar events, memories, vector indexing, then installed apps fire.
Empty conversations are marked `discarded`, **not deleted**. Out-of-order
uploads merge by capture time; very long recordings split at segment
boundaries into several conversations.

**Store** — Firestore + vector embeddings (`backend/database/vector_db.py`).
Neither the vector store nor the embedding model is named in the docs.

**Chat** — one agent across phone, Mac and a menu-bar "notch". It decides
whether context is needed, calls tools (semantic/date search over
conversations, memories, action items, connected calendar), streams the
answer **with citations**, and resolves relative dates in the user's timezone
before searching. Capped tool calls per question.

### Their data model

| Type | Meaning |
|---|---|
| **Conversation** | one stretch of talk: `started_at`, `finished_at`, `source`, `transcript_segments`, `structured{title, overview, category, action_items, events}`, `apps_results`, `photos`, `audio_files`, `geolocation`, `visibility(private/shared/public)` |
| **Memory** | "one short fact" — preference, habit, mention. Categories `interesting` / `system` / `manual`, plus MCP-visible `core, hobbies, lifestyle, interests, habits, work, skills, learnings, other`. Has scoring, `reviewed`, `manually_added`, locked/sensitive |
| **Action item** | `description`, `due_at`, `completed`, source conversation; shareable by link |
| **Goal** | first-class type with history and progress endpoints |
| **Folder** | conversation grouping |
| **Person** | recognized speaker, with aliases, rename, dismiss |
| **Daily summary** | headline, overview, stats, highlights, action items, unresolved questions, decisions made, knowledge nuggets, locations |
| **Screen activity** | synced desktop/Rewind observations, queryable by app and date |

### The developer surface — this is the actual moat

1. **Developer API** at `api.omi.me/v1/dev`, keys `omi_dev_...`, **per-scope**
   (`memories:read/write`, `conversations:read`, `action_items:*`, `goals:*`,
   `people:read`, `profile:read`, `screen_activity:read`), self-service key
   creation, documented per-hour rate limits (120 memory reads, 25 conversation
   writes, 25 Ask, …), `{"detail":{"code","message"}}` errors, cursor
   pagination, `X-Next-Cursor`, `X-Omi-List-Truncated`, 10s list caching.
2. **MCP server** at `/v1/mcp`, OAuth or `omi_mcp_...` keys, ~30–40 scoped
   tools: `get_memories`, `search_memories`, `create_memory(ies)`,
   `edit_memory`, `delete_memory`, `get_conversations`,
   `search_conversations`, `get_conversation_by_id`, `get_conversations_by_ids`,
   `get_deleted_conversations`, `search_transcripts`, `get_action_items`,
   `search_action_items`, `create/complete/update/delete_action_item`,
   `get_goals`, `get_people`, `rename_person`, `dismiss_person`,
   `get_chat_messages`, `get_user_profile`, `get_daily_summaries`,
   `get_screen_activity`, `get_x_posts`, `search_x_posts`. Plus a local stdio
   `mcp-server-omi` with the memory/conversation subset.
3. **Four webhook triggers** for third-party apps: **memory creation** (full
   conversation object POSTed on close), **real-time transcript** (segment
   arrays during a live session), **audio bytes** (raw PCM16 16 kHz mono,
   `?sample_rate=&uid=`, interval configurable per URL), **day summary** (once
   daily at the user's notification hour, with the rich `summary_json` above,
   Redis-locked against duplicates).
4. **Prompt-based apps** — no server at all: a *chat prompt* injected into the
   system context, and a *memory prompt* run over the finished transcript, its
   result saved beside the conversation. Published to an app store.
5. **Chat tools** — a developer-hosted manifest at
   `/.well-known/omi-tools.json` declaring `{name, description, endpoint,
   method, parameters(JSON Schema), auth_required, status_message}`. Omi
   function-calls it mid-chat with `uid`, `app_id`, `tool_name`, params and
   optional `geolocation`. Plus proactive chat messages, 10/hour/app/user.
6. **Proactive notifications** — the app's webhook returns a *prompt template*,
   Omi fills scoped variables (`{{user_name}}`, `{{user_facts}}`,
   `{{user_context}}`, `{{user_chat}}`) and generates the push. 1 per 30s per
   user per app.
7. **Import API** — `POST /v2/integrations/{app_id}/user/conversations` and
   `/memories` with `text`, `text_source` (`audio_transcript|message|other_text`,
   or `email|social_post|other`), `text_source_spec` (`phone_call|sms|email|
   social_post`), geolocation. Anything textual becomes a conversation.
8. **CLI** `omi-cli`: `omi app events`, `omi app serve`, `omi app send
   memory_created --to <url>`, `omi app verify` (refuses loopback, no
   redirects, 30s timeout).
9. **SDKs** — Python (BLE + Opus decode + Deepgram realtime), Swift (local
   Whisper), React Native (BLE); a published app-device BLE protocol and an
   "integrate your own wearable" path.
10. **BYOK and custom STT** — Mac app takes the user's OpenAI/Anthropic/Gemini/
    OpenRouter key; the phone takes OpenAI Whisper, GPT-4o Transcribe Diarize,
    Deepgram, Gemini, a local Whisper server, **on-device Whisper (tiny →
    large-v2)**, or a custom realtime endpoint speaking their protocol. Plus a
    "Send raw audio to Omi" toggle. Live transcription only — summaries,
    memories and chat still run on their servers and still meter.
11. **Storage controls** — "Store Audio on Phone" / "Store Audio on Cloud",
    "enhanced data protection" for extra at-rest encryption, JSON export,
    per-conversation or whole-account delete, revocable per-scope keys.
12. **Integrations shipped** — Google Calendar, Gmail, Telegram, Apple Health,
    Apple Reminders, Todoist, ClickUp, Asana, Google Tasks, ChatGPT, Claude, MCP.
13. **Community machinery** — app store, paid bounties on labelled issues,
    `community-plugin-stats.json`, contribution and triage guides, and
    `AGENTS.md` / `CLAUDE.md` so coding agents can work the repo.

Two inconsistencies in their own docs, worth knowing before copying: the audio
trigger is described as WebSocket on one page and HTTP POST chunks on another
(the detailed page says POST), and notifications are documented at both
`/v1/integrations/notification` (JSON body, `aid`) and
`/v2/integrations/{app_id}/notification` (query params, app secret).

---

## 3. How this aligns with what we are building

**Same thesis, opposite end of the barbell.**

Both products are: ambient capture → transcript → structure → memory → chat
over your own history, with a wearable that is deliberately *not* on the
critical path (their phone and Mac capture; our ARCHITECTURE §0 "the band is
one of three clients"). Both chose FastAPI. Both separate the capture client
from the ingest API. Both ended up at an utterance/segment grain with speaker
fields, a memory type with provenance to its source conversation, a daily
summary, and a cited chat over your own corpus. Several of our design calls
are independently confirmed by theirs: resolving relative dates in code
against the user's timezone before search, selective memory extraction that
skips mundane chatter, citations on every chat answer, and keeping
low-content conversations flagged rather than deleted.

**Where the paths diverge, and it is not a detail:**

- Omi sells **capture + recall breadth**. We sell **judgement**: speech acts
  (`commitment | assignment | suggestion | decision | requirement | question |
  discussion`), an owner that may honestly be `unknown`, a verified
  `source_quote` on every item, approval before any action executes, the
  open-loops ledger, bi-temporal facts, the capture-integrity receipt. Omi
  flattens all of that into `structured.action_items[{description, completed}]`
  — a to-do list.
- Omi is a **platform first**: webhooks, MCP, an app store, an import API, a
  CLI, SDKs, bounties. We have a single-tenant JSON store and no third-party
  surface at all.
- Omi is **always-on by default and GPU-backed**; we are deliberate-capture
  with an energy gate on the phone and a prompt rule where they have a
  classifier service.
- They collect what we refused to: precise GPS, **screen snapshots**, and a
  processor list a page long. We round place twice and capture no screen.

The honest summary is unchanged from the landscape doc, with more evidence:
**we are behind on breadth and surface area, ahead on judgement.** The useful
thing about Omi being MIT and documented is that the breadth half is now a
reading exercise rather than a research one.

---

## 4. Feature-by-feature

✅ built · 🟡 partial · 📋 planned, not built · ❌ absent · — not applicable

### Capture

| | Omi | Us |
|---|---|---|
| Phone mic capture | ✅ | ✅ |
| Background / screen-off capture | ✅ (copy warns "recording pauses in the background") | 🟡 native Android foreground service; iOS on the old Expo path |
| Wearable | ✅ pendant $129, shipping | ❌ band deferred; ingest accepts `source:"band"` |
| Glasses / camera | ✅ omiGlass dev kit | ❌ |
| Desktop capture (meetings, no bots) | ✅ Mac + Windows | ❌ |
| Web app | ✅ | ❌ |
| Offline record + later sync | ✅ device-side | 🟡 phone outbox (SQLite) + journal; no device storage |
| Client-side gating of silence | ✅ GPU VAD service | 🟡 energy gate in `mobile/src/recording/vad.ts` |
| Segment rotation, resumable upload, idempotent ingest | ✅ | ✅ |
| Photos attached to conversations | ✅ `photos` field | ❌ |
| Screen capture / screen activity | ✅ queryable type | ❌ (deliberate) |

### Transcription and identity

| | Omi | Us |
|---|---|---|
| Live streaming transcript | ✅ WebSocket, Pro tier | ❌ segment batch; SSE for status only |
| Languages | 25+ **(claim)** + custom vocabulary | 🟡 whatever Whisper detects, untested breadth |
| Diarization | ✅ GPU service | ❌ **our largest known defect** |
| Owner voice profile | ✅ enrolment, recognition | 🟡 built, `trustworthy=False`, no model wired |
| Naming a voice → a person | ✅ creates/updates a person | 🟡 participant labelling, user-asserted, no voice link |
| Recurring unnamed voices | ✅ private recurring profiles | ❌ |
| Person aliases / rename / merge / dismiss | ✅ | ✅ (phase B) |
| Three-way owner verdict (owner/other/uncertain) | ❌ binary | ✅ |
| Hallucination filtering | not documented | ✅ `transcription/hallucination.py` |
| Pluggable STT providers | ✅ 7 options incl. on-device Whisper | 🟡 Groq + local Whisper behind a Protocol |
| Second provider for rate limits | ✅ effectively | 📋 roadmap 2c |

### Structure and memory

| | Omi | Us |
|---|---|---|
| Title / overview / category | ✅ | ✅ |
| Action items | ✅ flat `{description, completed, due_at}` | ✅ |
| **Speech acts as data** | ❌ | ✅ |
| **Owner per item, `unknown` allowed** | ❌ | ✅ |
| **Verified source quote, item dropped without one** | ❌ | ✅ |
| Confidence per item | ❌ | ✅ |
| Date resolution in code, ambiguity surfaced | partial (chat only) | ✅ + `needs_clarification` |
| Media / bystander suppression | ❌ | ✅ prompt rule 13 (marginal; 📋 classifier) |
| Dropped-item receipt | ❌ | ✅ |
| Memory with provenance | ✅ source conversation | ✅ `source_session_ids[]` |
| Memory categories | ✅ ~10 | 🟡 entity types |
| Memory scoring / review state / locked-sensitive | ✅ | ❌ |
| Conflicts preserved, not overwritten | ❌ | ✅ |
| **Bi-temporal validity** | ❌ | ✅ phase E |
| Calendar events extracted | ✅ | ✅ |
| Goals | ✅ first-class, history + progress | ❌ |
| Folders | ✅ | ❌ |
| Mind maps | ✅ **(claim)** | ❌ (skip) |
| Long recording auto-split | ✅ | ❌ |
| Out-of-order merge by capture time | ✅ | 🟡 seq-ordered within a session |
| Empty conversation `discarded`, kept | ✅ | 🟡 |

### Recall

| | Omi | Us |
|---|---|---|
| Chat with citations | ✅ | ✅ |
| Semantic / vector search | ✅ | ❌ keyword + metadata; 📋 phase F as ranker |
| Literal transcript phrase search | ✅ `search_transcripts` | 🟡 utterance index |
| Utterance-grain index | partial (segments) | ✅ phase C |
| Question parser, clarifies instead of guessing | ❌ | ✅ phase D |
| Retrieval eval set | not published | ✅ phase G |
| Entity-scoped ask ("what has X committed to") | ❌ cannot — no acts/owners | 🟡 people + loops; 📋 3b |
| Daily recap | ✅ + rich `summary_json` | ✅ briefing / day |
| Weekly review | ❌ | 📋 3c |
| Prep brief before a meeting | ❌ | ✅ noticing engine |
| **Open-loops ledger** | ❌ | ✅ |
| **Capture-integrity receipt** | ❌ | ✅ |

### Acting

| | Omi | Us |
|---|---|---|
| Approval before execution | ❌ apps act on their own | ✅ the signature feature |
| Idempotent execution | partial (identical create returns existing) | ✅ keyed |
| Google Calendar / Gmail | ✅ | ✅ calendar; Gmail drafts off by default |
| Task apps (Todoist, ClickUp, Asana, Google Tasks, Reminders) | ✅ | ❌ |
| Telegram as a chat surface | ✅ | ❌ |
| Apple Health | ✅ | ❌ |
| Push notifications | ✅ + AI-generated proactive | ✅ basic |
| Voice commands | ❌ | 📋 3d |

### Platform

| | Omi | Us |
|---|---|---|
| Scoped developer API keys | ✅ | ❌ user JWT + device token only |
| Documented rate limits, cursors, error envelope | ✅ | ❌ |
| MCP server | ✅ ~40 scoped tools + local stdio | 📋 3f |
| Webhooks (conversation, transcript, audio, day) | ✅ 4 triggers | ❌ |
| Prompt-based apps | ✅ | ❌ |
| Chat tools manifest | ✅ | ❌ |
| App store + review + monetisation | ✅ | ❌ |
| Import API (email, SMS, social, text) | ✅ | 🟡 share-intent → `saved`, no extraction |
| X/Twitter import | ✅ | ❌ |
| CLI for developers | ✅ | ❌ |
| SDKs | ✅ Python/Swift/RN | ❌ |
| Published BLE device protocol | ✅ | ❌ |
| Open source | ✅ MIT, hardware too | ❌ private |
| Bounties / community | ✅ | ❌ |

### Trust

| | Omi | Us |
|---|---|---|
| Audio retention control | ✅ phone vs cloud toggles | ✅ 7-day default, user setting |
| Enhanced at-rest encryption option | ✅ | 🟡 `core/crypto.py` |
| JSON export | ✅ | ❌ |
| Deleted-object sync watermark | ✅ `get_deleted_conversations` | ❌ |
| Cascade delete | ✅ | ✅ |
| Shareable conversation / task links | ✅ `visibility` | ❌ |
| Compliance certification | "aligned with SOC 2 and HIPAA" **(claim)** | ❌ |
| Consent mode / bystander handling | ❌ | 📋 3e |
| Collects GPS + screen snapshots | ✅ | ❌ place rounded twice |

---

## 5. The pick list

Ordered by value per day of work, against *our* thesis. Nothing here asks us
to become Omi; the point of each item is either (a) table stakes we are
visibly missing, or (b) surface area that makes our judgement reachable from
outside the app.

### Tier A — take these now

| # | Item | Why | Est. |
|---|---|---|---|
| A1 | **Scoped API keys + API hygiene** — `aud_...` keys, per-scope grants, per-hour rate limits, `{"detail":{"code","message"}}` envelope, opaque cursors, `X-Next-Cursor`, truncation header | Everything else in this tier needs it, and it is a day of work against our existing auth. Copy their scope names and error codes verbatim; there is no reason to invent a second vocabulary. | 1–2 d |
| A2 | **MCP server** (roadmap 3f) — read tools over sessions, utterances, memory, people, tasks, loops, receipts; writes limited to tasks and memory | Our *actual* differentiator is answerable from Claude: "what has Pulkit committed to" is a tool call. Their tool list is a free specification — mirror `get_*`/`search_*`/`get_*_by_ids`, their scope split, and their "check claims against source records" server instruction. | 2–3 d |
| A3 | **Live transcript over WebSocket** | The single biggest first-five-minutes gap. Today a user records and waits; theirs shows words as they speak. We already have SSE plumbing and segment upload — this is a transport change, not an architecture one. | 3–4 d |
| A4 | **Import API** — text → conversation, with `text_source` / `text_source_spec` | Cheapest corpus expansion in the product. Email, WhatsApp export, SMS, a pasted call note all become first-class conversations and run the same extraction. Our share-intent already catches them and only stores them. Copy their field names. | 2 d |
| A5 | **Export + deletion watermark** — JSON export, `GET /v1/deleted?since=` | Export is a trust claim we currently cannot make, and the watermark is what lets any client or integration stay in sync without us pushing. Both are small. | 1 d |

### Tier B — right after

| # | Item | Why | Est. |
|---|---|---|---|
| B1 | **Webhooks: `session_closed`, `transcript_segment`, `day_summary`** | Turns us from an app into something that can be built on, and is the cheapest way for *us* to build the next three features without touching the pipeline. Steal their day-summary payload shape wholesale — `headline, overview, stats, highlights[], action_items[], unresolved_questions[], decisions_made[], knowledge_nuggets[], locations[]` is better than our current briefing, and `unresolved_questions` + `decisions_made` are natural homes for what we already extract. | 3 d |
| B2 | **Task-app executors: Google Tasks, Todoist, Apple Reminders** | The approval executor and its idempotency keys already exist; each driver is a few hours. This is where an approved commitment should land, and "it goes into the to-do app I already use" removes the main objection to the approvals screen. | 2–3 d |
| B3 | **Pluggable STT, user keys, on-device Whisper, "send raw audio" toggle** | Three wins in one: the rate-limit escape hatch roadmap 2c already wants, a real cost lever, and the strongest privacy position available to us — stronger than Neo Sapien's "we delete the audio", because the audio never leaves the phone. | 3–4 d |
| B4 | **Semantic search as a ranker** (phase F) | They have it, we planned it, and our keyword retrieval will keep missing paraphrases. Build it the way the roadmap already specifies: inside the structured filter, never as the retrieval system. | 2–3 d |
| B5 | **Folders, sharing links, `discarded` state, long-recording split, out-of-order merge** | Five small conversation-lifecycle behaviours that users notice only when they are missing. The split and the merge are correctness, not polish: a six-hour recording currently becomes one unreadable session. | 3 d |

### Tier C — once there are users

| # | Item | Why | Est. |
|---|---|---|---|
| C1 | **Desktop capture for online meetings** | Table stakes now — Omi, PLAUD, Bee and Neo Sapien all ship it, and it is where the highest-value conversations actually happen. Big, though: a second client. | 1–2 w |
| C2 | **Prompt-based apps + an app store** | Their smartest cheap idea: a "memory prompt" over a finished transcript with the result stored beside the conversation needs no third-party server. For us it is a second extraction pass that cannot corrupt the first. | 1 w |
| C3 | **Chat tools manifest** (`/.well-known/`-style, JSON Schema params) | How third parties extend the assistant without us integrating anything. Note their gap and do not copy it: they document no request signing. Sign ours. | 4–5 d |
| C4 | **Proactive notifications from scoped context** | Their design is good — the app returns a *prompt template*, we fill scoped variables — because the third party never sees the user's facts. 1-per-30s throttle included. | 3 d |
| C5 | **Goals** | The one data type they have that we lack entirely, and the one our bi-temporal facts would make better than theirs: progress a user *said* out loud, not progress they typed. | 3–4 d |
| C6 | **CLI + SDKs + published ingest protocol** | Only worth it the day someone outside the two of you is building against us. Their `omi app verify` (refuses loopback, no redirects, 30s timeout) is worth copying exactly. | 1 w |
| C7 | **Telegram surface** | A chat surface with no app install, and the cheapest way for a user to reach their memory from a laptop. | 2 d |
| C8 | **Memory review state, scoring, locked-sensitive** | Their memory UX is ahead of ours: reviewed/unreviewed, sortable, and sensitive rows truncated to 70 chars in any API response. That last one is a good idea we should adopt before we have an API to leak through. | 2 d |

### Not taking, and why

- **Screen capture / screen activity.** Their biggest data grab and the thing
  most at odds with our position. A product that records your screen cannot
  also be the one that does not collect more than it needs.
- **Mind maps.** A feature in a bullet list; no evidence of use.
- **Personas.** Entertainment. We are selling judgement, and a persona is the
  opposite of a verified quote.
- **Always-on by default.** Already refused in the roadmap; Omi's own copy
  ("Recording pauses in the background", "Your storage is full") shows the
  cost of promising it.
- **Identifying every speaker by voiceprint.** Unchanged: their
  `recurring_voice_id` is exactly the biometric database of non-consenting
  bystanders we decided not to build. Their own naming of it as a *private*
  profile that does not create a person is a tell that they know it too.
- **Open-sourcing the backend.** Theirs is a distribution strategy backed by
  a hardware margin and a $29.99 subscription. We have neither yet.

### Small things worth stealing outright, almost free

- Idempotent create that **returns the existing row** rather than erroring.
- `include_sensitive`, `include_activity` defaults that exclude, not include.
- `speaker_id` documented as "not a name or a head count" — ours should say
  the same, for the same reason.
- Explicit batch endpoints with hard caps (25 memories, 50 action items).
- Short list caching (10s) with a documented staleness window.
- `AGENTS.md` / `CLAUDE.md` in the repo root so agents can work the codebase.

---

## 6. The one-line read

Omi has built, in public, every piece of breadth on our roadmap and several we
had not thought of — and none of the four things we are actually selling. The
right move is not to match them feature for feature; it is to take their
**platform surface** (A1–A5, B1), which is where a judgement layer becomes
useful to anyone outside this room, and to keep refusing the parts of their
product that only work because nobody is asking where the data went.
