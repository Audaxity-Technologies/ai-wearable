# Omi — the complete feature list

Every feature, capability, setting, data type and endpoint Omi documents, as
of 2026-12-14. Sources: `github.com/BasedHardware/omi` (MIT), `docs.omi.me`
(including `llms.txt`, their full nav index, and the developer changelog) and
`omi.me`. Numbered so items can be picked off directly; see
[OMI_COMPARISON.md](OMI_COMPARISON.md) for which ones we should take.

**(claim)** = their marketing figure, unverified. **(undoc)** = named
somewhere but not specified anywhere in their docs. Three pages 404'd
(`choose-your-path`, `open-source-and-omi-cloud`, the Mac onboarding page),
so Mac-app detail is thinner than the rest and is marked.

---

## A. Hardware

| # | Feature |
|---|---|
| A1 | **Omi pendant (CV1)**, $129, 2.5 × 1.5 cm, worn on a chain, clipped, or sat on a desk |
| A2 | nRF5340 dual-core BLE SoC |
| A3 | nRF7002 Wi-Fi 6 chip **present but "Wi-Fi is not enabled in current CV1 firmware"** — note the site advertises "Bluetooth + Wi-Fi" |
| A4 | Dual T5838 top-port PDM microphones ("hears you and the room") |
| A5 | 4 Gbit / 512 MB soldered SD NAND, used as a **raw audio ring buffer** |
| A6 | 2–3 day battery **(claim)**; "longer battery on all-day days" on Pro |
| A7 | On-device offline recording with later sync ("records offline, syncs later") |
| A8 | **omiGlass** — open-source smart glasses, XIAO ESP32-S3 Sense, 3D-printed frame, 7-cell battery pack; dev kit, "treat battery life and stability as unvalidated" |
| A9 | omiGlass **first-person photo capture** via the onboard camera (no resolution, format or trigger documented) |
| A10 | Legacy DevKit 1 / DevKit 2 (XIAO nRF52840 Sense, SoftDevice S140) |
| A11 | Accessories: wrist band $29.99, wireless charger $29.99 (one in the box), **firmware developer kit $59.99**, gift cards $150/$300/$500 |
| A12 | In the box: device, silicone case, lanyard, USB-C magnetic charging cable, quick-start guide, charger |
| A13 | Open hardware: KiCad 9 sources, Gerbers, STEP files, BOM, assembly guide, parts list, "build your own Omi" — MIT |
| A14 | Community hardware mods: adding a speaker to CV1/DevKit1, painting guide |
| A15 | 1-year limited warranty, 30-day money-back, worldwide shipping, 1–4 business-day processing |
| — | **Not documented anywhere:** button behaviour (single/double/long press), LED behaviour, haptics, speaker, dimensions-vs-battery-capacity, how the audio ring is read out |

## B. Device integration (the published BLE protocol)

| # | Feature |
|---|---|
| B1 | App scans for BLE devices advertising the name `Omi` |
| B2 | **Battery service** `0x180F`, characteristic `0x2A19`; notifications need firmware ≥ 1.5 |
| B3 | **Device information service** `0x180A` (since 1.0.3): `0x2A29` Manufacturer ("Based Hardware"), `0x2A24` Model ("Omi"), `0x2A27` Hardware Revision, `0x2A26` Firmware Revision |
| B4 | **Audio service** `19B10000-E8F2-537E-4F6C-D104768A1214`, with `...0001` Audio Data (notify stream) and `...0002` Codec Type |
| B5 | Codec table: `0` PCM 16 kHz/16-bit mono · `1` PCM 8 kHz · `10` µ-law 16 kHz · `11` µ-law 8 kHz · `20` **Opus 16 kHz (default since 1.0.3)** |
| B6 | Packet framing: 160 samples per packet, 3-byte header (bytes 0–1 little-endian packet counter wrapping at 65535, byte 2 index), split across notifications when > MTU−3, all little-endian |
| B7 | **"Integrate your own wearable"** — any device implementing B1–B6 works with their app |
| B8 | OTA firmware update in-app: Settings → Device Settings → Product Update |
| B9 | Firmware discovery API: `GET /v2/firmware/latest` (`device_model`, `firmware_revision`, `hardware_revision`, `manufacturer_name`, optional `device_id` = SHA-256 of the normalised serial — raw serial must not be sent) and `GET /v2/firmware/version`; releases can be blocked (404) and rolled out partially via `rollout_percent` |
| B10 | Signed-boot recovery: CV1 ships a qualified bootloader, rejects unapproved boot regions, HEX validated with `cv1_bootloader.py` against `omi.signed.bin`; stock MCUboot must never be flashed |
| B11 | Wired recovery over J-Link/SWD; legacy kits update by UF2 drag-and-drop |
| B12 | **BLE simulator** for testing device discovery with no hardware |

## C. Capture

| # | Feature |
|---|---|
| C1 | Pendant capture over BLE to the phone |
| C2 | **Phone-mic capture, no wearable needed** |
| C3 | **Mac app capture** — meetings and "screen context" |
| C4 | **Windows app** (run from source; no installer, no download badge) |
| C5 | **Web app** at `h.omi.me` |
| C6 | Audio streamed to the backend **over WebSocket** |
| C7 | GPU **VAD service** in front of transcription |
| C8 | "Transcribe Later" — deferred processing through the same pipeline |
| C9 | Offline / synced recordings (including Limitless Pendant WAL imports) replayed into the pipeline |
| C10 | Out-of-order uploads **merged by capture time**; skewed capture times rejected with a typed `invalid_capture_time` |
| C11 | Very long recordings **auto-split at segment boundaries** into several conversations, each separately summarised |
| C12 | Conversation **closes on silence** ("when nobody has spoken for a while" — threshold unpublished) |
| C13 | Photos attached to a conversation (`photos` field); screen frames stored alongside |
| C14 | Geolocation on a conversation (`latitude`, `longitude`) — precise, plus cached location for chat tools (30 min) |
| C15 | In-app states and warnings: "Omi connected", "Listening", "Recording pauses in the background", "Your storage is full", "Your battery is at 10%" |

## D. Transcription, diarization, identity

| # | Feature |
|---|---|
| D1 | **Live transcription** — words appear as you speak (Pro tier) |
| D2 | Segment fields: `text`, `start`, `end`, `speaker`, `speaker_id`, `speaker_name`, `is_user`, `person_id`, `recurring_voice_id` |
| D3 | `speaker_id` documented as a per-conversation storage key, "not a name or a head count" |
| D4 | **GPU speaker diarization** — splits voices within a conversation |
| D5 | **Owner speech profile** — each voice compared against the user's enrolment; `is_user` set when the owner spoke |
| D6 | **Naming a voice creates a person** under the user's account, recognised in future conversations |
| D7 | **Recurring voice profiles** — unnamed voices that recur get private profiles at batch finalisation (no name, no person) |
| D8 | Display-name resolution order: owner → named people → neutral labels |
| D9 | Person **rename with the old name kept as an alias**; **dismiss/soft-hide** a person |
| D10 | 25+ languages **(claim)** |
| D11 | **Custom vocabulary** per user |
| D12 | "Fewer missed words" and "Omi's best AI on every conversation" on Pro (model unnamed) |

## E. Structuring (what one conversation becomes)

| # | Feature |
|---|---|
| E1 | `structured.title` |
| E2 | `structured.overview` |
| E3 | `structured.emoji` |
| E4 | `structured.category` |
| E5 | `structured.action_items[]` — `{description, completed}`, plus `due_at` on the typed API |
| E6 | `structured.events[]` — calendar events extracted from speech |
| E7 | **Memories** extracted selectively, skipping mundane detail and near-duplicates |
| E8 | **Mind maps** **(claim — no detail anywhere)** |
| E9 | `apps_results[]` / `apps_response[]` — output of installed apps stored on the conversation |
| E10 | Low-content conversations marked **`discarded`, not deleted** |
| E11 | `visibility`: `private` / `shared` / `public` |
| E12 | Calendar meeting context attachable when creating from segments |

## F. Data types

| # | Type | Detail |
|---|---|---|
| F1 | **Conversation** | `started_at`, `finished_at`, `source` (wearable/phone/desktop), `transcript_segments`, `structured`, `apps_results`, `photos`, `audio_files`, `geolocation`, `visibility`, `folder_id`, `folder_name`, `discarded` |
| F2 | **Memory** | one short fact; categories `interesting`, `system`, `manual` (API also exposes `core, hobbies, lifestyle, interests, habits, work, skills, learnings, other`); tags; source conversation |
| F3 | Memory **scoring** | `sort=scoring_desc / created_desc / updated_desc / manual_first` |
| F4 | Memory **review state** | `reviewed`, `manually_added` flags |
| F5 | **Locked / sensitive memories** | truncated to 70 characters in API responses; `include_sensitive` flag |
| F6 | Activity memories | focus/screen-derived, excluded by default via `include_activity` |
| F7 | **Action item** | `description`, `due_at`, `completed`, source conversation, priority (in day summaries) |
| F8 | **Goal** | first-class type with create/update/delete, **history** and **progress** endpoints |
| F9 | **Folder** | conversation grouping |
| F10 | **Person** | recognised speaker, with samples, aliases |
| F11 | **Daily summary** | `headline`, `overview`, `day_emoji`, `stats{total_conversations, total_duration_minutes, action_items_count}`, `highlights[]`, `action_items[]`, `unresolved_questions[]`, `decisions_made[]`, `knowledge_nuggets[]`, `locations[]` |
| F12 | **Screen activity** | synced desktop/Rewind observations, by app/date/hour; completeness reported as `unknown` |
| F13 | **Chat messages** | the assistant's own history, readable via API |
| F14 | **User profile** | cached profile summary |
| F15 | **X/Twitter posts** | imported tweets and bookmarks, separately searchable |
| F16 | **Deleted conversations** | `{id, deleted_at}` list with a watermark |

## G. Recall, chat and search

| # | Feature |
|---|---|
| G1 | One assistant across phone, Mac and the Mac "notch" |
| G2 | Decides whether context is even needed (greetings answered directly) |
| G3 | **Agentic tool use** — searches conversations by meaning or date, looks up memories and action items, reads connected sources such as the calendar; several tools per question |
| G4 | **Streaming answers with citations** linking to the conversations used |
| G5 | **Relative dates resolved in the user's timezone** before searching |
| G6 | Caps on tool calls per question and on waiting for external services |
| G7 | **Semantic search over summaries** (vector) **+ keyword index over titles and overviews**, with a `match_basis` label on every hit |
| G8 | **Literal transcript search** (`search_transcripts`), located to the segment, up to 50 conversations per call |
| G9 | Progressive reading of long conversations: `view=outline`, `offset`/`max_segments` windows, compact `format=lines` |
| G10 | "Ask Omi" metered by question count (30/month free, 1,000/month Pro) |
| G11 | Ask *within* a conversation (`conversations/ask`) |
| G12 | Vector search over memories (`memories/search_vector`) as well as keyword |
| G13 | **Daily recaps** surfaced in-app and through the API |
| G14 | Home tab showing the day's calendar events beside recaps |
| G15 | Search box over tasks |

## H. Acting and integrations

| # | Feature |
|---|---|
| H1 | Google Calendar |
| H2 | Gmail |
| H3 | **Telegram** — text Omi, get answers in chat (Pro) |
| H4 | Apple Health sync |
| H5 | Apple Reminders |
| H6 | Todoist |
| H7 | ClickUp |
| H8 | Asana |
| H9 | Google Tasks |
| H10 | ChatGPT (via MCP / connectors) |
| H11 | Claude (via MCP) |
| H12 | Push notifications, including **AI-generated proactive** ones |
| H13 | Shareable conversation links (summary + transcript, no sign-in) |
| H14 | Shareable task links (description + due date only) |
| H15 | Third-party apps acting on conversations automatically — **no approval step** |

## I. App platform (third-party apps)

| # | Feature |
|---|---|
| I1 | **Prompt-based apps, no server** — published straight to the app store |
| I2 | **Chat prompt** injected into the system context for the whole chat while enabled |
| I3 | **Memory prompt** run over the finished transcript, result saved beside the conversation |
| I4 | **Persona apps** — character voice, own prompt, limited tools |
| I5 | **Integration apps** with a developer-hosted webhook |
| I6 | Trigger: **memory creation** — full conversation object POSTed on close (`?uid=`) |
| I7 | Trigger: **real-time transcript** — segment arrays during a live session (`?session_id=&uid=`); a returned `message` > 5 chars is shown to the user on HTTP 200 |
| I8 | Trigger: **audio bytes** — raw PCM16 mono (`application/octet-stream`), `?sample_rate=&uid=`, interval set per URL (`https://host/audio,5`) |
| I9 | Trigger: **day summary** — once per day at the user's notification hour, rich `summary_json`, Redis-locked against duplicates, skipped on silent days or with no FCM token |
| I10 | **Chat tools** — manifest at `/.well-known/omi-tools.json`: `{name, description, endpoint, method, parameters (JSON Schema), auth_required, status_message}` |
| I11 | Chat-tool invocation payload: `uid`, `app_id`, `tool_name`, params, optional `geolocation{latitude, longitude, address, google_place_id, location_type}`; response `{"result"}` or `{"error"}` |
| I12 | **Proactive notifications** — the app's webhook returns a *prompt template*, Omi fills scoped variables `{{user_name}}`, `{{user_facts}}`, `{{user_context}}`, `{{user_chat}}` and generates the push; 1 per 30 s per user per app |
| I13 | Direct notifications: `POST /v2/integrations/{app_id}/notification?uid=&message=` with the app secret |
| I14 | Proactive chat messages into the app's thread or the main thread, 10/hour/app/user |
| I15 | **OAuth** for apps needing a user's third-party account; `auth_required` gates use until connected |
| I16 | App submission fields: Webhook URL, Setup Completed URL (`{"is_setup_completed": bool}`), Auth URL, Setup Instructions |
| I17 | **App store** with review, public/private visibility, and "open source your app" |
| I18 | Developer mode in-app, webhook test triggers from a memory's 3-dot menu |
| I19 | Example apps: Hey Omi, Slack, GitHub, Zapier, RingCentral |
| I20 | `community-plugin-stats.json` — published app statistics |
| I21 | Apps receive only the data their granted scopes allow |

## J. Import API (writing other users' data in)

| # | Feature |
|---|---|
| J1 | `POST /v2/integrations/{app_id}/user/conversations?uid=` — `text` (required), `started_at`, `finished_at` (default +5 min), `text_source` (`audio_transcript\|message\|other_text`), `text_source_spec` (`phone_call\|sms\|email\|social_post`), `language`, `geolocation`; async |
| J2 | `POST /v2/integrations/{app_id}/user/memories?uid=` — either `text` for extraction or `memories[{content, tags[]}]` directly |
| J3 | `GET /v2/integrations/{app_id}/conversations` — `limit` (max 1000), `offset`, `include_discarded`, `statuses` |
| J4 | `GET /v2/integrations/{app_id}/memories` |
| J5 | Per-app API keys (`sk_...`), shown once, bound to the `app_id` in the URL; the user must enable the app |
| J6 | Typed errors 400/401/403 (app not enabled or missing capability)/404/422/429 with exponential backoff from 1 s |

## K. Developer API (`api.omi.me/v1/dev`)

| # | Feature |
|---|---|
| K1 | Bearer keys `omi_dev_...`, self-service creation at `app.omi.me/developers`, Firebase ID token required to mint |
| K2 | **Per-scope grants**: `memories:read/write`, `conversations:read`, `action_items:read/write`, `goals:read/write`, `people:read`, `profile:read`, `screen_activity:read`, `chat:read` |
| K3 | **Read-only keys**, and agents able to mint narrowed keys; narrowed scopes preserved across rotation |
| K4 | Key management: `GET /v1/dev/key`, `GET/POST /v1/dev/keys`, `DELETE /v1/dev/keys/{id}` — list, create, revoke |
| K5 | Memories: list, create, **batch create (≤ 25)**, update, delete, search, vector search, get |
| K6 | Action items: list, create, **batch create (≤ 50)**, update, delete, complete |
| K7 | Conversations: list, get, **create from text**, **create from segments** (accepts `folder_id` + meeting context), update, delete, ask, search |
| K8 | Folders, Goals (incl. history + progress), Daily summaries, People, Profile, Screen activity |
| K9 | **Documented per-hour rate limits** (memory reads 120, memory writes 120, batch writes 15, 30/min single-create burst, conversation reads 60, transcript fetch 25, conversation writes 25, from-segments 30, Ask 25, action items 120, goals 120) with `Retry-After` |
| K10 | Error envelope `{"detail": {"code", "message"}}` with named codes |
| K11 | **Opaque cursor pagination**, `X-Next-Cursor` header, `X-Omi-List-Truncated: true` |
| K12 | Up to 10 s list caching, documented |
| K13 | **Metadata projections** and **conditional version checks** on list endpoints |
| K14 | Deleting a conversation **purges its photos, screen frames and search vectors** |
| K15 | Published OpenAPI specs: `app-client-openapi`, `integration-public-openapi`, `openapi` |

## L. MCP server

| # | Feature |
|---|---|
| L1 | Hosted at `https://api.omi.me/v1/mcp` (MCP spec 2026-07-28), `/v1/mcp/sse` kept as an alias |
| L2 | **OAuth** (ChatGPT, Claude cloud) or `omi_mcp_...` keys; refresh-token rotation with a tolerated replay window |
| L3 | `tools/list` returns only what the grant allows — per-tool scopes |
| L4 | **Local stdio server** `mcp-server-omi` with the memory/conversation subset |
| L5 | Installs a routing-only `omi` skill when connecting Claude Code or Codex from the Mac app |
| L6 | Server instructions telling clients to check claims against source records and avoid unrequested writes |
| L7 | Memories: `get_memories`, `search_memories`, `create_memory`, `create_memories` (1–25, per-item `created\|duplicate\|error`), `edit_memory`, `delete_memory` |
| L8 | Conversations: `get_conversations`, `search_conversations`, `get_conversation_by_id`, `get_conversations_by_ids` (1–20, with `not_found`), `get_deleted_conversations`, `search_transcripts` |
| L9 | Action items: `get_action_items`, `search_action_items`, `create_action_item` (identical retry returns the existing row), `complete_action_item`, `update_action_item`, `delete_action_item` |
| L10 | People: `get_people`, `rename_person`, `dismiss_person` (`people.cleanup`, **not granted by default**) |
| L11 | Other reads: `get_goals`, `get_chat_messages`, `get_user_profile`, `get_daily_summaries`, `get_screen_activity`, `get_x_posts`, `search_x_posts` |
| L12 | Feature-flagged, unadvertised: `process_recent_conversations` |
| L13 | Structured errors: `invalid_arguments`, `not_found`, `paid_plan_required`, `authorization_denied`, `rate_limited`, `unavailable`, `internal` |
| L14 | Unknown category filters and unparseable dates **error instead of returning silently wrong results**; upstream failures surface as tool errors, not successful bodies |
| L15 | MCP and the Developer API share one search-and-read contract, so results match |

## M. CLI (`omi-cli`)

| # | Feature |
|---|---|
| M1 | `pipx install omi-cli`; browser OAuth or developer-key sign-in |
| M2 | `omi app events` / `omi app serve` (local harness on 127.0.0.1:8787) |
| M3 | `omi app send memory_created --to <url>` — fire a real trigger payload at your endpoint |
| M4 | `omi app verify --to <url>` — refuses private/loopback hosts, does not follow redirects, treats > 30 s as failed |
| M5 | `omi chat` — streaming answers sharing the app's history, plus task commands |
| M6 | **Export recipes**: conversations as TSV, action items as CSV/TSV, goals as a Markdown checklist |
| M7 | **Batch import** of memories from JSONL or CSV |
| M8 | `--timeout` per operation, JSON output and exit codes for agents |
| M9 | Talks to both the Developer API and a **local Desktop API** |

## N. SDKs

| # | Feature |
|---|---|
| N1 | **Python SDK** — BLE connection, Opus decode, realtime transcription via Deepgram |
| N2 | **Swift SDK** — native iOS/macOS, **local Whisper** transcription |
| N3 | **React Native SDK** — BLE |
| N4 | **Go** device SDK and **Rust** SDK (changelog: Whisper streaming fixes) |
| N5 | Multi-language protocol implementation shipped in `sdks/` |

## O. Bring-your-own-keys and custom transcription

| # | Feature |
|---|---|
| O1 | **BYOK (Mac only)** — user's own OpenAI / Anthropic / Gemini / OpenRouter key for memory and insight features; desktop chat uses Anthropic keys |
| O2 | Keys stay on the Mac, sent per request; Omi stores only a fingerprint; BYOK stays active 7 days after the last successful check |
| O3 | **Custom STT (phone)** — OpenAI Whisper, OpenAI GPT-4o Transcribe Diarize, Deepgram, Google Gemini (all with the user's key) |
| O4 | **Local Whisper** against the user's own Whisper-compatible server |
| O5 | **On-device Whisper** on the phone, model sizes tiny → large-v2 |
| O6 | **Custom realtime endpoint** speaking their documented custom-STT WebSocket protocol |
| O7 | **"Send raw audio to Omi" toggle** — off stops raw audio upload; transcripts and cloud features still go to Omi |
| O8 | Limits stated plainly: live transcription only; synced/offline audio, summaries, titles, memories and chat still run on their servers and still meter. "Neither one makes Omi fully local." |

## P. Privacy, storage and trust

| # | Feature |
|---|---|
| P1 | TLS in transit, AES-256 at rest **(claim)** |
| P2 | **"Enhanced data protection"** — extra encryption of stored content, opt-in |
| P3 | **"Store Audio on Phone" / "Store Audio on Cloud"** toggles |
| P4 | **JSON export** of conversations |
| P5 | Delete a single conversation, or the whole account, from the app |
| P6 | Cascade purge of photos, screen frames and search vectors on delete |
| P7 | `get_deleted_conversations` watermark so integrations can stay in sync |
| P8 | Revocable, per-scope developer keys and MCP grants; read-only possible |
| P9 | "Never used for training without your permission" **(claim)** |
| P10 | Open source as the trust argument: "Anyone can check the code on GitHub" |
| P11 | "Run it locally" **(claim)** — contradicted by O8 |
| P12 | Local database on the Mac for the desktop app |
| P13 | Named processors in their privacy policy: OpenAI, Anthropic, Google, OpenRouter, Perplexity, Soniox, Modulate, Deepgram |
| P14 | Collects **precise GPS, background location and screen snapshots** |
| P15 | Compliance: "aligned with SOC 2 and HIPAA" **(claim)** — no certificate, no audit named |
| — | **No published retention period, no data-residency choice, no bystander-consent feature** |

## Q. Plans, commerce, support

| # | Feature |
|---|---|
| Q1 | **Free forever**: records everything, transcript + recap + to-dos "ready later", search, 30 Ask questions/month |
| Q2 | **Pro $29.99/mo or $269/yr**: live transcript, best model all day, fewer missed words, "know who said what", 1,000 questions/month, ChatGPT+Claude on every conversation, longer battery, Telegram |
| Q3 | **Conversation-processing allowance** — when it runs out, conversations keep transcripts but get no summary until reset or upgrade |
| Q4 | Bundles: 1 for $129, 2 for $238, 3 for $327 |
| Q5 | **Omi Enterprise** tier |
| Q6 | Help centre `help.omi.me` (device setup, charging, pairing, subscriptions), Discord, support email |
| Q7 | 300,000+ professionals, 500+ verified reviews, Forbes/TechCrunch/Wired/Verge/WSJ coverage **(all claim)** |

## R. Open source and community

| # | Feature |
|---|---|
| R1 | **MIT**, apps + backend + firmware + hardware designs, 14.2k stars, 2.7k forks, ~60k commits |
| R2 | A second, undocumented **Go backend** in-tree |
| R3 | `PRODUCT.md` with product direction and "invariants" |
| R4 | **Paid bounties** on issues labelled "Paid Bounty 💰" |
| R5 | Contribution guide, issue-triage guide, code of conduct, security policy, PR quality bar |
| R6 | **`AGENTS.md` and `CLAUDE.md` in the repo root** — the codebase is set up for coding agents; `.cursor`, `.gemini`, `.amp`, `.agents` configs too |
| R7 | Self-hostable full stack (`backend/.env.template`, `uv`, `./run.sh`), Firebase emulator, local harness on port 8000 |
| R8 | Public developer changelog, scoped to API/MCP/SDK/CLI/firmware changes only |
| R9 | Published OpenAPI specs and contract tests |
| R10 | Codemagic CI for mobile builds, OpenTofu infrastructure, pre-commit hooks |

## S. Shipped in the last three months (their changelog)

| # | Item |
|---|---|
| S1 | Nov: conversation search now hits summary vectors **and** the keyword index every call, with `match_basis` on each hit |
| S2 | Nov: `search_transcripts` for literal phrase search |
| S3 | Nov: deleted-conversation listing by `deleted_at` |
| S4 | Nov: progressive reading of long conversations (`view=outline`, windowed segments, `format=lines`) |
| S5 | Nov: CV1 recovery packaging with bootloader region checks |
| S6 | Oct: typed `invalid_capture_time` on skewed sync uploads |
| S7 | Oct: metadata projections and conditional version checks on lists |
| S8 | Oct: Whisper streaming fixes across Go, Rust and Python SDKs |
| S9 | Oct: CLI export recipes and JSONL/CSV memory import |
| S10 | Oct: `--timeout`, local Desktop API support |
| S11 | Oct: delete purges photos, screen frames and vectors |
| S12 | Oct: create-from-segments accepts `folder_id` and meeting context |
| S13 | Oct: read-only key minting, scope narrowing preserved |
| S14 | Oct: one shared search/read contract for MCP and the Developer API |
| S15 | Oct: `omi app` local webhook harness |
| S16 | Oct: OAuth refresh-token rotation hardening |
| S17 | Oct: `omi chat` streaming with shared history, task commands |
| S18 | Oct: People rename and cleanup tools |
| S19 | Sep: hosted MCP on the current spec at the canonical URL |
| S20 | Sep: filter errors instead of silently wrong results |
| S21 | Sep: upstream failures surface as tool errors |
| S22 | Sep: BLE simulator |
| S23 | Sep: daily recaps exposed through the Developer API |

---

## What is conspicuously absent from Omi

Worth listing, because these are the holes a competitor aims at:

1. **No speech-act classification.** Everything collapses into
   `action_items[{description, completed}]`.
2. **No owner per extracted item**, and no honest `unknown`.
3. **No source quote on an extracted item**, and so no way to verify an item
   was ever said.
4. **No confidence** anywhere in the extraction output.
5. **No approval step.** Apps and integrations act on their own.
6. **No capture-integrity reporting** — nothing distinguishes a gap in
   coverage from a quiet room. Their own copy admits "recording pauses in the
   background".
7. **No temporal validity on facts.** A memory is current or absent; nothing
   answers "what was true in March".
8. **No conflict preservation.** Contradictions are not modelled.
9. **No bystander consent feature**, and no media/entertainment suppression —
   with always-on capture, the loudest known failure mode in this market.
10. **No published retention period** and no data residency.
11. **No button/LED/haptic specification**, so capture state is not
    verifiable by the person being recorded.
12. **No weekly review, no prep brief, no "what do I owe whom" view.**
