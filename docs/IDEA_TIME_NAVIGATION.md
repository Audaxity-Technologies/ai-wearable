# The clock of the past: rating and design

Ideation only. Nothing here is built. Written 2026-11-26 in response to:

> "a clock of the past, through which we can go to past as this device will
> be recording all time... a clock or calendar of the past which takes me
> there and helps me understand what all did we do there."

---

## Rating: the idea is two ideas, and they score differently

**As a navigation surface — 8/10.** Strong, cheap, and it answers a class of
question Recall structurally cannot.

**As "takes me there and helps me understand" — 5/10.** The ambition is right
and the phrase oversells what recordings can give back. That gap is a design
problem, not a reason to skip it, but building for the 8 and shipping copy
that promises the 5 is how a good feature earns bad reviews.

### Why the navigation half is strong

**Recall is pull. A clock is browse. You can only Recall what you can
phrase.** Every question-answering interface assumes the user already knows
what they are looking for. A calendar assumes nothing — you point at Tuesday.

That matters because the most valuable memory questions are often
unphraseable:

- "Why does this week feel like nothing happened?"
- "What was I doing around the time the deal went quiet?"
- "I know I agreed something at that café. What was it?"

None of those survive being typed into a search box, and all of them are
answerable by pointing at a region of time.

**And we already hold everything it needs.** Not a single new capture
mechanism:

| Needed | Where it already lives |
|---|---|
| absolute time per sentence | `Utterance.started_at` (phase C) |
| where you were | `Utterance.place` (phase A) |
| what mattered and why | `Utterance.act` (phase 3 + C) |
| who was there | `Session.participants` |
| what was *missed* | the capture receipt |
| what you believed then | `memory/as-of` (phase E) |

This is mostly a rendering problem over data already stored, which is the
cheapest kind of strong feature.

---

## What a day actually renders today

Measured against the real store, not imagined:

```
Fri 20 Nov   23:02-23:03   1 conversation, 19 sentences
             talking 38s of 40s elapsed (95% covered)
             4 discussion, 2 assignment, 2 suggestion
             no place captured · with Pulkit

Sat 21 Nov   21:49-21:52   2 conversations, 7 sentences
             talking 76s of 234s elapsed (33% covered)
             6 commitments
             ACADEMIC BLOCK · with Manav, Pulkit

Thu 26 Nov   00:39-00:41   2 conversations, 5 sentences
             talking 39s of 121s elapsed (32% covered)
             2 commitments, 1 assignment
             ACADEMIC BLOCK · nobody labelled
```

Two things jump out of that, and both shape the design.

**The coverage numbers swing wildly: 95%, 33%, 32%.** That is not noise, it
is the most honest column in the table — and no competitor can render it,
because they do not distinguish a gap from a silence. A day view that draws
only what it has would be lying by omission.

**The days are thin.** Seventy-six seconds of speech is not a Saturday. This
is the real constraint on the "takes me there" ambition, and pretending
otherwise is how the feature disappoints.

---

## The version worth building

### Three zoom levels, each answering a different question

**Month — "what was that month like?"**
A grid of days. Each cell is not a number of recordings but a *shape*: a thin
bar for how much was captured, a dot per commitment or decision, a tint for
the dominant place. Empty days read as **"not recorded"**, never as a blank —
because blank implies nothing happened, and the truth is we were not
listening.

**Day — "what happened on Tuesday?"**
A single horizontal strip from first to last capture, with:

- **place as bands** along it, so moving between places is visible as
  movement
- **conversations as blocks**, sized by duration
- **acts as marks** on the blocks — a commitment is a different mark from a
  decision, which is the whole point of storing speech acts
- **gaps drawn as holes**, explicitly, with the receipt's own distinction
  between *missed* and *silent*

Tapping a block opens the sentence-by-sentence timeline that already exists.

**Moment — "what was going on at 4pm?"**
The utterance timeline, plus the thing below, which is the actual
differentiator.

### The part that makes it ours rather than a feed

**The clock should navigate beliefs, not just speech.**

`GET /v1/memory/as-of` already answers "what was believed true at this
moment". So standing at 3 March, the screen can say:

> On 3 March you thought the launch was in June.
> It is now October. It moved three times after this day.

That is a time machine for your own understanding, and it is strictly more
interesting than a transcript archive. It is also **structurally impossible
for every competitor**: they store the current answer, so they can show you
what was said on 3 March but never what you thought on 3 March.

A transcript feed is a worse Bee. A belief timeline is something nobody has.

---

## What I would push back on

### 1. "Takes me there" is the wrong promise

Recordings capture *speech*, not experience. The most important part of most
days — a nod, a room, a mood, the thing you decided while walking and never
said aloud — is not in there. At 33% coverage, the day is a third of the
talking and none of the rest.

So the copy should promise what it delivers: **"what was said, and where you
were"**, not "relive your day". The capture receipt is the honest instrument
here — showing *33% covered* on the day view sets the expectation in the one
place the user is about to form it.

### 2. The rumination risk is real, and it is a design input

A browsable record of your own past is also an instrument for dwelling on it.
An argument, a bad meeting, a day you would rather not revisit — all become
infinitely re-readable, which is a different object from searchable.

This is not hypothetical hand-wringing; it changes concrete decisions:

- **No infinite scroll backwards.** Reaching the past should require naming
  a date, not idle swiping.
- **No "on this day last year" surfacing**, ever, unasked. That pattern is
  designed to generate re-engagement, and here it would generate
  re-engagement with grief.
- **Purposeful entry, not ambient.** The clock should be a thing you open to
  answer something, not a feed on the home screen.

### 3. A browsable life is a worse breach than a searchable one

Search requires knowing what to look for. A timeline hands whoever is holding
the phone the whole thing, in order. That argues for a device-lock on this
screen specifically — the only screen in the app that would have one — and it
is a cheap thing to add at the start and awkward to retrofit.

### 4. It is the query that forces Postgres

A month view scans every utterance in the range on every open. The JSON store
reads and parses whole files per query, so this is the first feature whose
*normal use* is a full scan. It will feel fine on 26 sentences and badly on
a year of them.

That is not a blocker; it is a sequencing fact. See
[SCALING_AND_HOSTING.md](SCALING_AND_HOSTING.md) — this moves Postgres from
"when forced" to "before the clock ships at scale".

---

## Hard problems, honestly

| Problem | Why it is hard | Direction |
|---|---|---|
| **Density** | 8 hours of wear is thousands of utterances. Scrolling them is not navigation. | Aggregate at every level above *moment*; never render a list longer than a screen. |
| **Gaps** | Drawing only what exists overstates coverage. | Gaps are first-class marks, and *missed* is drawn differently from *silent*. |
| **Thin days** | Most days have one short conversation. | The shape-not-content design degrades gracefully; a day with one block still shows place, people and acts. |
| **Travel** | "Tuesday" shifts with timezone. | `Session.tz` is already stored per conversation; render in the zone the day was lived in, not the current one. |
| **Deleted sessions** | A hole in the timeline with no explanation reads as a bug. | Say "deleted" rather than drawing nothing. |

---

## Effort

| Piece | Estimate |
|---|---|
| Day strip (places, blocks, acts, gaps) | 3–4 days |
| Month grid | 2 days |
| Belief overlay via `as-of` | 1–2 days |
| Screen lock | 0.5 day |
| **Total** | **about a week and a half** |

No new capture, no new model, no new provider. All of it renders data already
in the store.

---

## Where it belongs on the roadmap

**Above everything except VAD.** The reasoning:

1. **It is the best thing we would have to show someone who is not you.**
   Recall needs the visitor to think of a question about a life they did not
   live. A clock needs a finger. For a demo, that difference is everything.
2. **It makes four existing investments visible at once** — place capture,
   speech acts, the capture receipt and bi-temporal memory all surface in one
   screen. Phase A in particular has been sitting unused since it shipped,
   and this is what it was captured for.
3. **VAD still goes first** because it is 94% of the bill, and because a
   clock over VAD-filtered audio is a clock over *conversations* rather than
   over hours of silence — which makes the day strip better, not just
   cheaper.

One honest caveat on sequencing: the belief overlay has **nothing to show
yet**. `changed_facts` currently returns nothing, because no recorded
conversation has yet contradicted an earlier one. The feature is correct and
idle. It becomes the best part of this screen the first time you change your
mind about something on the record.

---

## Verdict

Build the navigation. Drop the word "relive".

The strongest version is not a transcript feed with a date picker — that
exists and is unloved. It is a **shape of your day** that only this product
can draw, because only this product stores what each sentence *was*, where
you were, what it missed, and what you believed at the time.
