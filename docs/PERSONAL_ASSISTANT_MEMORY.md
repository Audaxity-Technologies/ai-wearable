# Memory for a personal assistant: design and measurements

*2026-12-16. Extends [MEMORY_ARCHITECTURE.md](MEMORY_ARCHITECTURE.md); it does
not replace it. Read that first: L0 episodes as ground truth, the L1 utterance
index, the typed L2 graph and bi-temporal facts all stay.*

## The change of aim

Until now memory existed to answer "what did I commit to, and when". The aim
now is an assistant that knows the person: it learns their habits, takes work
off their hands, and helps them decide **from their own experience**:

> "In February you paid FrameWorks the full ₹1.2 lakh upfront. The video came
> two weeks late, after demo day, and cost ₹1.6 lakh. Afterwards you said:
> 'never pay an agency a hundred percent upfront. Milestones only.' In August
> you shot it in-house in three days and said it was better. Pay Sana in
> halves, as you already agreed."

Each clause of that answer is a different memory problem:

| Clause | What it needs | Have it? |
|---|---|---|
| "In February you paid..." | find a conversation from a question with none of its words | **no**: keyword ranking only |
| "...came two weeks late, ₹1.6 lakh" | link a decision to an outcome said weeks later, in other words | **no** |
| "you said: 'never pay...'" | keep the person's own words, cited | yes (L0, citations) |
| "In August you shot it in-house" | know that a later decision applied the lesson | **no** |
| "as you already agreed" | current state, not the first thing ever said | partly (bi-temporal facts) |
| spoken back | text-to-speech | **no** |
| and never: "you said X" when they didn't | abstention, citation checks | yes, for chat |

## Memory types, and where each lives

Cognitive science's split is useful here because each type has a different
lifetime and a different way it goes wrong.

| Type | What it is here | Store | Lifetime | Status |
|---|---|---|---|---|
| Sensory | raw audio | blob store | days, user-set (default: not kept) | built |
| Working | the current chat or voice turn, its filters and chips | request and session | minutes | built |
| Episodic | what was said: transcript spans with time, place, speakers | L0 + L1 | **forever** | built |
| Semantic | facts about people, projects, places: who works where, what costs what | bi-temporal facts + L2 graph | forever, superseded rather than overwritten | built (facts, graph) |
| Prospective | tasks, promises, deadlines, open loops | memory items | until done or dropped | built |
| **Experiential** | decision, then outcome, then lesson, with citations | **new: experience records** | forever | **this doc** |
| **Autobiographical** | preferences, values, goals, how they decide | **new: cited profile** | forever, revisable | **this doc** |
| **Procedural** | habits and routines: Monday standup at ten, calls Maa on Sundays | **new: routines mined from timestamps** | while the habit holds | **this doc** |

The advisor is the experiential layer. Omi has none: its persona clone
(`utils/llm/persona.py`) condenses memories into a system prompt with no
retrieval and no citations, and its daily profile lines are uncited. That is
the gap Audaxity can win on: **every opinion traceable to a moment the user
can replay.**

## What was measured

The algorithms were not chosen from papers. They were compared on a bench
built for this question, `backend/evals/memory_bench/`:

- `life_corpus.md` holds 46 conversations from ten fictional months of a
  founder's life. It includes decisions whose outcomes arrive weeks later, a
  launch date that moves three times, a price change, an office move, people
  joining and leaving, small talk, a doctor's visit, and planted secrets.
- `questions.json` holds 44 questions in seven kinds:
  - fact
  - paraphrase (no shared words)
  - multi-session
  - knowledge update ("what is it *now*")
  - advice
  - abstention (never discussed)
- `run.py` runs the comparison. Every model is local and cached; nothing is
  downloaded.

**Caveat:** the corpus is synthetic and small. One question moves a per-kind
score by 0.1 to 0.25. These numbers choose between designs; they do not
predict accuracy on real recordings, which is why the bench is kept and will
be re-run on real data.

| Ranker | All hit@3 | Paraphrase | Multi rec@5 | Update | Advice rec@5 | Current first | Abstain AUROC |
|---|---|---|---|---|---|---|---|
| bm25 (production today) | 0.74 | 0.30 | 0.42 | 0.80 | 0.52 | 0.40 | 0.75 |
| dense: MiniLM, line | 0.82 | 0.50 | 0.81 | 0.80 | 0.54 | 0.60 | 0.68 |
| **dense: bge-small, line** | **0.92** | **0.80** | 0.75 | **1.00** | 0.44 | 0.60 | 0.81 |
| bge-small, line under a when/where/who header | 0.84 | 0.60 | 0.81 | 0.80 | 0.69 | 0.20 | 0.74 |
| bge-small, 3-line windows under a header | 0.82 | 0.80 | 0.81 | 0.60 | 0.55 | 0.60 | 0.84 |
| hybrid: RRF(bm25, bge-small) | 0.76 | 0.40 | 0.81 | 0.80 | 0.61 | 0.40 | 0.64 |
| hybrid + recency as a third ranking | 0.76 | 0.40 | 0.65 | 0.80 | 0.63 | 0.40 | 0.58 |
| hybrid + cross-encoder rerank (bge-reranker-base) | 0.82 | 0.50 | 0.73 | 1.00 | 0.64 | 0.20 | 0.74 |
| **bge-small, line + experience records** | 0.89 | 0.70 | 0.75 | 1.00 | **0.67** | 0.60 | 0.81 |
| bm25 + experience records | 0.76 | 0.40 | 0.54 | 0.80 | 0.61 | 0.40 | 0.71 |

`results.md` beside the bench has the full table and the missed questions.

### Findings

1. **Semantic embeddings are the biggest single gain.**
   - Paraphrase hit@3 rises from 0.30 to 0.80.
   - Overall hit@3 rises from 0.74 to 0.92.
   - The model is `bge-small-en-v1.5`: 33M parameters, 129 MB, 384 dimensions, on CPU. It is already cached on this machine.
   - Keyword search fails where people talk naturally. Asked "When did I fall ill from overwork?", it cannot find "This is burnout… fever for four days".

2. **Fusing keyword and dense rankings made things worse** (0.92 to 0.76).
   - `core/ranking.py` already predicted this in a note left beside its unused `rrf`: "fusing two rankings is not a fix for a broken ranking — it only outvotes it".
   - On this corpus, keyword ranking is the weaker ranker for most questions, so equal-weight RRF drags the dense ranking down.
   - BM25 stays, for two jobs: exact names and numbers, and the "matched words" explanation users can check. It does not stay as an equal voter.

3. **Prepending context to each line hurt** (0.92 to 0.84).
   - The context was date, place, people and meeting title, as in Anthropic's contextual retrieval and Omi's chunk headers.
   - With a small model, a header shared by every line of a conversation dilutes what the line itself says.
   - Time and place are already handled precisely by the question parser's filters (`core/when.py`). They do not belong in the embedded text.

4. **Recency cannot be fixed in the ranker.** For "what is the launch date *now*", every ranker showed an outdated conversation first at least 40% of the time. Adding recency as a ranking signal made the other kinds worse.
   - "Current" is a property of the memory: a fact superseded by a later one.
   - The bi-temporal fact store already models it (`valid_to`, `superseded_by`).
   - The answer step must ask that store, not rely on rank order.

5. **The cross-encoder reranker did not pay.**
   - The cost is 280 MB and about 30 model calls per question.
   - It helped update questions but lost overall (0.82).
   - Do not add it now. Revisit on real data.

6. **Advice needs a layer that retrieval cannot supply.** No ranker over lines got past 0.69 rec@5 on advice.
   - A decision and its outcome are separate conversations weeks apart that share no words.
   - Indexing LLM-written experience records raised bge-small's advice score from 0.44 to 0.67.
   - The advice questions that still fail are exactly the two lessons the consolidation pass never wrote.

7. **Consolidation by LLM is useful and unreliable in measurable ways.** One pass of `gpt-oss-120b` over the corpus (`experiences.json`) produced:
   - **Recall:** it wrote 7 records but missed 2 of the corpus's lessons (burnout; pitching too early).
   - **Citations:** 3 of 7 records cited fewer conversations than they used. One quoted a lesson from c14 without citing c14.
   - **A corrupted number:** "seven ninety nine" (₹799) became **"₹7.99"**.
   - **Links:** of 2 later decisions that applied an earlier lesson, it linked 1.

   The number error is the failure the 2026 LAPSE study measured: memory writers rephrase the speaker's words and lose what mattered. Its recommendation was to keep the user's wording as evidence, and this result is why the design below keeps it.

8. **The top score cannot say "you never talked about that".**
   - The AUROC separating answerable questions from never-discussed ones by top score is 0.58 to 0.84. Even the best is not a threshold to trust alone.
   - Abstention stays where it is now: the answer must cite spans, and citations are checked after generation.
   - Hard-deleting "stale" memories is no fix either. A 2026 study found that deletion helped when the staleness labels were right, but **reduced accuracy when they were wrong**. It recommends keeping memories without labels as the safe default.

9. **Secrets arrive spoken.** The corpus's OTP was said aloud, "It's four eight two nine one three", in the line *after* the question. Its wifi password was "lumen at twenty twenty six". Omi's secret patterns are written for typed text (`otp is 482913`, `password: …`) and catch neither. A voice product needs its own redactor.

## Architecture

### Write path

```
audio ─► STT (groq large-v3 translate; gemini-transcribe-1 when keyed)
      ─► L0 episode (immutable) ─► L1 spans ─► secret redaction (new, P2)
      ─► embeddings per span (new, P1)              ┐
      ─► extraction: tasks, facts, people (built)    ├─ same evening
      ─► nightly consolidation (new, P3):            ┘
           experiences ─ decision ▸ outcome ▸ lesson, verbatim quote, sources
           links       ─ led_to / applies / contradicts between experiences
           profile     ─ preferences, values, goals: each line cited (P6)
           routines    ─ recurring time/place/person patterns (P6)
```

Rules for consolidation, each traceable to a measurement above:

- **Verbatim or nothing for numbers and quotes.**
  - A record stores the span it quotes, not its own rewording. This follows Finding 7 (₹7.99) and LAPSE.
  - A quote that does not occur in a cited span is rejected.
- **Citations are repaired or the record is rejected, deterministically.**
  - Sources are checked against the record's own text and quote (the bench's `repaired_sources`).
  - A record is never trusted on its own say-so.
- **Incremental, per thread.**
  - Consolidate around a person or project at a time, not the whole life in one prompt. The single pass missed two of the corpus's lessons.
  - Omi's dream agent works this way too: bounded, tool-using, journaled, and undoable for 30 days.
  - A kind of change stops auto-applying when users undo it more than 20% of the time. Adopt that rule as it is.
- **Proposed, not decided.** A new experience enters as `basis=PROPOSED` (existing model) until the user confirms it or it is cited by a later outcome.

### Read path

```
question ─► parser (core/when.py: time, place, person filters)       built
         ─► candidates: dense similarity within the filters            P1
            + bm25 for exact names/numbers (boost, not equal vote)     P1
            + experiences similar to the situation                     P3
         ─► current-state check against bi-temporal facts              built
         ─► answer, every claim cited; uncited claims dropped          built
         ─► advisor mode (P4) / TTS (P5)
```

**Advisor mode** is case-based reasoning made literal: *retrieve* the past cases closest to the situation, *reuse* their lessons, *revise* for what is different now, and *retain* the new decision as a case whose outcome is yet to come. Its answer has a fixed shape:

1. The precedents, each with a date and a citation the user can replay. Three at most.
2. What happened each time, in their own words where possible.
3. A recommendation, labelled as following from those cases.
4. **"You haven't faced this before"** when no case clears the bar. The model's general opinion is never presented as the user's experience.

When the user then decides, that decision becomes an open experience, and the assistant follows up when its outcome is mentioned. That loop is how it gets better at being *this* person.

## What to keep, what decays, what is deleted

The principle: **forgetting lowers salience; it does not destroy evidence.** The person's own record is kept unless they delete it. What fades is how often a memory is surfaced. ACT-R's base-level activation, `B = ln Σ tⱼ^-0.5` over the times a memory was used, is the model: recent or often-used memories come first, and old ones fall back without disappearing.

| What | Keep | Decays (surfaced less) | Deleted |
|---|---|---|---|
| Audio | user-set days (default 0) | n/a | after retention window |
| Transcripts (L0/L1) | **forever** | ranking weight by activation | only when the user deletes (DPDP right to erasure) |
| Secrets heard (OTP, passwords, card numbers) | never | n/a | **redacted before any derived layer is written** |
| Short-term memories | until adjudicated (7 days, existing) | n/a | rejected ones are tombstoned; the last 8 rejections teach extraction (Omi) |
| Facts | forever | superseded ones leave default answers | never; superseded is archived, "what did we think in March" stays answerable |
| Experiences and lessons | **forever**; this is the asset | lessons contradicted by later outcomes are flagged, not removed | user delete only |
| Profile lines | while cited evidence holds | lines whose evidence was superseded are re-derived | when the user removes one, it never returns (Omi rule) |
| Routines | while the pattern holds | stop being suggested after weeks of absence | n/a |
| Hallucinated or looped transcript text | no | n/a | dropped at ingest (STT confidence filter, built) |
| Embeddings, indexes, digests | derived | n/a | dropped and rebuilt freely: never the source of truth |

## Storage

Size at one heavy user, 2 hours of speech a day:

- That is about 1,500 spans a day, or about 550,000 a year.
- At 384 float32 dimensions, the vectors come to about **0.8 GB a year**, or 0.2 GB as int8.

Brute-force cosine over a year of one person's vectors takes milliseconds with numpy, so **no ANN index is needed for a single user**.

The JSON repository cannot hold this: it rewrites one whole file shared by all users on every write. The plan, through the existing `Repository` protocol:

1. **P1:** a per-user, encrypted vector file beside the existing stores. It is rebuildable from L1, so losing it loses nothing.
2. **P7:** Postgres 18 with **pgvector**, both already installed on this machine. This is the target in [SCALING_AND_HOSTING.md](SCALING_AND_HOSTING.md). Migrate when the triggers listed there are hit. The per-user file makes the move mechanical.

## Speech, both ways

- **STT:** done in `20297ea`. Groq `whisper-large-v3` in translate mode, with confidence filtering. `gemini-transcribe-1` is built for Hinglish code-switching and waits for its key; it will be measured on the same three recordings.
- **TTS:** a driver protocol mirroring STT (`gemini` / `kokoro` / `fake`):
  - **Gemini TTS** is what Omi and Audaxity_backend use, streaming 24 kHz PCM over SSE. It is cloud-based and good at Hindi, and needs the key.
  - **Kokoro-82M** runs locally and is Apache-2.0. Its weights and an English voice and a Hindi voice (`af_heart`, `hf_alpha`) are already cached here. It needs the `kokoro` Python package and espeak-ng installed. It is free, private, and fast enough on CPU for sentence-at-a-time playback.
  - **Voice ask:** hold to talk, then STT, then the ask pipeline (advisor mode when the question is a "should I…"), then TTS streamed sentence by sentence. Citations remain on screen while it speaks.

## Build order

**P1 shipped 2026-12-16.** `RetrievalService` ranks by bge-small similarity (MaxP over each conversation's sentences), with BM25 as a 0.05 boost. Measured through the shipped retriever (`evals/memory_bench/production.py`), keyword-only against P1:

| | hit@3 | paraphrase | multi | update | advice | abstain AUROC |
|---|---|---|---|---|---|---|
| keywords (before) | 0.74 | 0.30 | 0.52 | 0.80 | 0.63 | 0.68 |
| P1 | **0.92** | **0.80** | **0.79** | **1.00** | 0.60 | **0.86** |

Notes:
- Advice is unchanged within noise, as predicted: that is P3's job.
- The floor (0.5) and boost (0.05) were chosen by `--sweep`.
- The model loads in the background at startup: about 45 s on this laptop, against 42 s for a cold first query before that change.
- The chat path (`QuestionParser`, filter-based) does not use embeddings yet. Its `contains` filter is still a substring match.

**P2 shipped 2026-12-16.** Secrets said aloud are removed before a segment is first stored (`app/services/redaction.py`), so no copy is ever written: not the transcript, the utterance index, a vector, or anything derived.

What it catches:
- one-time codes and PINs, with a cue within two spans or 60 characters, read from spelled-out digits as well as figures;
- stated passwords, and short answers to "what's the password?";
- Luhn-valid card numbers and Verhoeff-valid Aadhaar numbers, with no cue needed;
- cued bank account numbers;
- typed API keys.

What it measured:
- On the bench corpus, it redacted exactly its two planted secrets.
- It found nothing on the two eval corpora or the real store.
- Its tests list the ordinary numbers it must leave alone: amounts, phone numbers, times, years, and talk *about* a password.

`redaction_sweep.py` applies the same rules to what was stored earlier, once per rules version, at startup.

Not covered:
- Text the user types into chat.
- Secrets spoken in Hindi that Whisper's translation turns into something other than digits or the cue words.

**P3 shipped 2026-12-16.** Conversations become *experiences*: a decision, what came of it, and what the person concluded (`app/services/experiences.py`). Each is written as *proposed*; the person confirms or rejects it (`/v1/experiences`).

How a pass works:
- One pass per conversation, oldest first. Each night at 2 am local time, it reads everything not read before, so a missed night is caught up.
- Each pass shows the model the new conversation, the four most similar earlier ones (found by P1 retrieval), the existing experiences citing those, and the person's eight most recent rejections.
- Every line is labelled. The model cites labels only; evidence text is copied from the stored line.

What the code enforces after the model answers:
- A record with no real decision line is rejected.
- An outcome said before its decision is dropped.
- A lesson marked "said" becomes the person's own line, verbatim.
- An inferred lesson needs an outcome to rest on.
- A figure in the model's prose that is not in the cited lines is replaced by the lines themselves.
- A repeated decision updates the existing record.
- A rate limit waits and retries, then stops the night rather than skipping ahead, because order matters.

Retrieval offers experiences as a fourth source kind, with the lesson quoted first. An experience must clear the meaning floor; one shared word is not enough. On the bench, "where do we work from?" had admitted "two days off work for the surgery".

Measured on the bench's 13 decision threads (`experiences_gold.json`, written before any output was seen), with gpt-oss-120b on Groq:

| | |
|---|---|
| threads found | 13/13 |
| outcome linked to the right decision | 6/11 |
| lesson kept in the person's words | 4/9 on the right record, 7/9 on some record |
| "applies an earlier lesson" linked | 4/7 |
| figures corrected | 6 |
| records matching no thread | 19 (errands, family plans) |

| | hit@3 | rec@5 | paraphrase | multi | update | advice | abstain AUROC |
|---|---|---|---|---|---|---|---|
| P1 | 0.92 | 0.73 | 0.80 | 0.79 | 1.00 | 0.60 | 0.86 |
| P3 | **0.95** | **0.79** | **0.90** | 0.79 | 1.00 | **0.71** | 0.85 |

Notes:
- The first full run hit Groq's 8,000 tokens-a-minute free tier: 38 of 46 passes failed with 429s. Hence the retries.
- A run takes about 12 minutes for 46 conversations.
- One LLM run is one sample. Advice moved between 0.64 and 0.71 across two runs.

Weak spots, for P4 to work on:
- Outcomes and lessons sometimes attach to a follow-up step instead of the original decision: "give Precision one more batch" took the supplier's outcome.
- The 19 records matching no thread are noise that the person has to reject.

**P4 shipped 2026-12-16.** "Should I ...?" is answered from your own precedents: what you did, what happened, what you said you learnt, and so what to do now (`ADVISE_SYSTEM_PROMPT`).

How a question is routed and checked:
- `app/services/intent.py` recognises an advice question deterministically, in English, Hinglish and Devanagari. It caught all 7 bench advice questions and none of the other 37.
- `/v1/ask` takes `mode: auto | answer | advice`.
- Two rules are enforced in code:
  - Advice citing no supplied source is replaced by "I haven't seen you face this", because general advice is not this assistant's job.
  - Words in quotation marks must appear in a source. Otherwise they are reported in `unverified_quotes`, and the answer is not confident.
- When nothing is retrieved, no model is called.

Measured on 8 advice questions (one in Hinglish) and 5 with no precedent in the corpus (`evals/memory_bench/advice.py`, stances in `advice_gold.json`). The answerer was gpt-oss-20b, because gpt-oss-120b was out of its 100 requests a day; the judge was qwen3.8-27b, a different model family:

| | precedent cited | stance agrees | unsupported claims | invented quotes | said "no precedent" when there was none |
|---|---|---|---|---|---|
| P1 sources | 8/8 | 6/8 | 4 | 0 | 5/5 |
| P3 experiences | 8/8 | **8/8** | **0** | 0 | 5/5 |

The experiences are why it works: without them the model stitched a story out of scattered lines, and four of those stitches were wrong, for example "they started work immediately, and that worked fine".

Known weaknesses:
- The Hinglish question got an English answer. The prompt now asks for the user's own language, but that is not yet re-measured.
- "Is it too early to pitch investors?" was answered from the first pitch, although a later one had gone well. The prompt now asks for the current state, also not re-measured.
- An answer slipped into "I" for the user's history once.

**P5 shipped 2026-12-16.** Answers can be heard, and questions asked aloud.

- **Speaking.** `app/services/speech/` speaks with Gemini first (`gemini-3.8-flash-tts`, the Minutes tutor's voice: Sulafat, Indian English). Orpheus on Groq is the fallback (`canopylabs/orpheus-v1-english`, voice hannah). Orpheus is English-only and takes at most 200 characters a request, so:
  - every answer arrives already cut at sentences (`AskResult.speech_parts`, at most 200 characters each);
  - Hindi script goes to Gemini only.
- **Playback.** The app plays part one while part two is being made, so the wait is for one sentence, not the whole answer. `POST /v1/speech` takes the text in the body and returns an id; the player streams `GET /v1/speech/{id}`. No answer text ever sits in a URL. The audio is held in memory for ten minutes, per user, and never written to disk.
- **Asking aloud.** `POST /v1/ask/voice` transcribes the question, shows back what it heard ("Heard: ..."), answers it, and speaks the answer. The question's audio is discarded: it is a question, not a conversation to remember.
- **The app.** The Ask tab's button reads "Speak" when the box is empty, and every answer has Listen and Stop. The audio mode is never changed, so listening cannot stop the always-on recording.

Not yet done:
- Nothing has been heard yet. Gemini needs `GEMINI_API_KEY`. Orpheus needs its terms accepted once, by the Groq organisation's admin, in the Groq console. Until then Groq answers `model_terms_required`, the chain skips it, and health still shows it as configured, because only a paid request can tell.
- Asking aloud while the always-on recording runs may find the microphone busy; the app then says so. This has not been tried on a phone.
- Kokoro, a voice that runs on the device, needs a package install that has not been approved.

**P6 shipped 2026-12-16.** The assistant knows your rhythms, and who you are, and every line says why.

- **Routines** (`services/routines.py`) are counted from each conversation's time, place and people. No model is involved.
  - The rule: at least three meetings, in three different weeks, on the same weekday, within an hour of the same time.
  - A person and the place you meet them merge into one routine.
  - A routine with no fixed weekday must recur at least every two weeks. On the bench, "around four, varying days, every five weeks" was just afternoons at the office.
  - A routine unseen for twice its usual gap is *lapsed*, and kept. One that moved says so: "Tuesdays around 10:00 with Pulkit ... before that, Mondays until August".
- **Profile lines** (`services/profile.py`) are written by the model from labelled sources only: experiences, routines, the people talked with most, and lines where someone states a rule or preference. The code then checks every line:
  - it must cite a source it was shown;
  - a figure must be in its sources (small spoken numbers count: "a hundred percent" covers "100%");
  - a quote must say something like the line it is attached to (measured: the model pinned the agency lesson to "you took five days of rest");
  - it must not be like a line the person removed (Omi's rule);
  - the same thing again adds evidence instead of a new line.
- **Rules you said yourself are never lost.** When the model leaves out a rule the person stated in their own words, the code adds it, quoted from the transcript. Only lines known to be theirs count: with no self in People, nobody's words are assumed to be theirs.
- **Refresh.** It runs nightly after consolidation, or via `POST /v1/profile/refresh`. A night with nothing new makes no model call. Deleting a conversation takes its quotes out of the profile, and its routines are re-counted.
- **Where it shows.** Ask can find and cite routines and profile lines. The app has an "About you" screen: tap a line to see its quotes and open the conversation, then "That's right" or "Remove".

**Traits, not events (sharpened the same day).** Asking the model not to write one-off events did not stop it, so the code decides. A line must rest on at least one of:
- a rule or preference someone said (an L line);
- a rhythm, or who someone talks with;
- a lesson drawn from an experience;
- the same kind of choice in at least two experiences.

One decision alone ("you offered Meera a full-time position") is dropped as "one event, not a pattern".

People lines now see what each person's conversations were about (their titles: "Call with Maa", "Papa's surgery day"), so they can say who someone is rather than only how often you talk.

A quote is tied to a line when the two share 30% of their words, or one distinctive word (six letters or more, after crude stemming: "underpricing" and "underprice" are the same word).

Bench (`python -m evals.memory_bench.profile_eval`, fictional corpus, gpt-oss-120b):

| check | first version (gpt-oss-20b) | sharpened |
|---|---|---|
| routines (Tuesdays with Pulkit now, Mondays until August) | 2/2 | 2/2 |
| must say: milestones, trial before hiring, not underpricing, Pulkit, Maa | 5/5 | 5/5 |
| Ishaan's "I hate the follow-ups" put on Kabir | 0 | 0 |
| lines supported by their evidence (judge) | 30/30 | 15/15 |
| about Kabir / generic | 30/30 / 0 | 15/15 / 0 |
| lasting rather than one-off (judge) | 16/30 | 11/15 |
| one-off events dropped by the code | - | 5 |

The judge's 4 "not lasting" are the two rhythms (it reads a dated routine as an event), Ishaan, who has since left, and one supplier comparison. A people line can still state something it learnt from the titles without citing the experience that shows it.

Also fixed on the way:
- gpt-oss on Groq spent its 2,048-token default on reasoning and never closed the JSON (`json_validate_failed`), every time. The last fallback now runs with `reasoning_effort: low`, and a malformed-JSON answer counts as retryable.
- Gemini's voice added a "hmm" to the text it was given, and read a longer instruction aloud. It now gets a one-line "Say warmly, in a natural Indian English voice:" directive. Three test sentences, one of them Hinglish, came back from Gemini transcription word for word.

**P7 built 2026-12-16.** Records and vectors can live in Postgres 18 + pgvector. The JSON files stay the default until `.env` says otherwise. Details are in [SCALING_AND_HOSTING.md](SCALING_AND_HOSTING.md), "P7: what was built".

## Providers: Gemini first, Groq as the fallback

For the LLM and for speech to text alike, `app/services/fallback.py` tries Gemini, then Groq. This is the Minutes backend's chain, with its lessons kept:
- A provider without a key is skipped.
- A rate-limited provider is left alone for as long as it says ("try again in 14m24s"), or an hour for a daily limit, instead of being asked on every call.
- "Every provider failed" is retryable if any failure was.

Why this matters was measured today: the Groq free tier allows gpt-oss-120b **100 requests a day**. Two bench consolidation runs used them up, and with them every LLM feature of the app until the window rolled over. Gemini's model is `gemini-3.8-flash`, which the Minutes backend runs on.

Speech to text through Gemini keeps Hindi as Hindi; Groq translates to English. A conversation transcribed during a Gemini outage therefore comes out in English, and its transcript records which provider made it.



Each step ends with the bench re-run, and with the real-data spot check once enough real conversations exist.

| # | Step | Why this order |
|---|---|---|
| P1 ✓ | Embeddings in retrieval: bge-small per span, per-user vector file, dense candidates inside the parser's filters, bm25 as exact-match boost | largest measured gain; everything after builds on it |
| P2 ✓ | Speech-aware secret redaction: spoken digits, cross-turn "what's the OTP / it's…", passwords said aloud | must land before more derived copies of transcripts exist |
| P3 ✓ | Experience records + nightly consolidation: verbatim quotes, citation repair, `led_to/applies` edges, proposed basis, undo | the advisor's material; measured +0.11 on advice through the shipped retriever |
| P4 ✓ | Advisor answer mode + advice eval on the bench (does it cite the right cases; does it say "no precedent") | turns P3 into the product |
| P5 ✓ | TTS driver (Gemini, Orpheus on Groq as fallback) + voice ask | "ask him and he replies" |
| P6 ✓ | Cited profile + routine mining | habits and preferences, each line traceable |
| P7 ✓ | Postgres + pgvector migration | built; switch with STORAGE_BACKEND |

## Sources

Measured here: `backend/evals/memory_bench/` (bench, corpus, generated experiences, results).

Read for this design:

- Omi `backend/docs/canonical_memory_architecture.md` (short-term → TTL audit → one consolidation route; rejections as negative feedback)
- Omi `backend/docs/runbooks/dream-agent.md` and `utils/dream_agent.py` (nightly bounded agent, two verifiers, journaled undo, 0.2 undo-rate demotion)
- Omi `utils/llm/ai_user_profile.py` (daily profile under 2,000 characters; removed facts never reintroduced)
- Omi `utils/llm/persona.py` (uncited persona clone: what not to copy)
- Omi `utils/conversations/transcript_chunks.py` (8/6-line chunks with headers)
- Omi `config/memory_secret_patterns.py` (typed-text secret patterns)
- [Memory Consolidation Flattens the Temporal Shape of User Facts](https://arxiv.org/abs/2609.36457) (LAPSE; "keep the user's wording as evidence")
- [When Should LLM Agents Forget?](https://arxiv.org/abs/2611.17338) (hard deletion hurts when staleness labels are wrong)
- [Situated Memory for Future Agent Decisions](https://arxiv.org/abs/2611.37601) (retention by expected future need; its own main gain did not replicate)
- [Always-On Agents: a survey of persistent memory](https://arxiv.org/abs/2606.30306) (forgetting as decay in accessibility; undo for decay)
- [Mem0: State of AI Agent Memory 2026](https://mem0.ai/blog/state-of-ai-agent-memory-2026) (vendor figures; unpublished configuration)
- Anderson's ACT-R base-level learning, Park et al.'s Generative Agents (recency/importance/relevance), and Aamodt & Plaza's case-based reasoning cycle
