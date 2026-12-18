# Adopting Omi: what we take, and in what order

Companion to [OMI_FEATURES.md](OMI_FEATURES.md) (what they have) and
[OMI_COMPARISON.md](OMI_COMPARISON.md) (what they have that we don't). This
document is narrower and more useful than either: **the engineering techniques
inside their backend that make our existing base stronger**, read from the
source rather than from their docs.

## Why this is worth doing

Their public documentation undersells the backend by an order of magnitude.
The repo contains ~1,450 Python modules under `utils/` alone, with in-tree
design documents (`utils/memory/ARCHITECTURE.md`, `utils/open_loops/README.md`,
`docs/memory/domain_model.md`, `utils/stt/ARCHITECTURE.md`) that read like the
output of a team that shipped, got hurt, and wrote down why. Those documents are
the real asset — not the code volume. Most of their code is Firestore/GCP
plumbing we do not want. **A minority is pure, dependency-free logic we can
lift verbatim**, and a larger slice is *design decisions we should copy and
re-implement* against our own JSON repository layer.

**Licence.** Omi is MIT. Copying code is permitted with the copyright notice
retained. Every file we derive from theirs carries a header naming the source
file and commit, and `NOTICE` records the attribution. Design ideas carry no
obligation, but we cite them anyway so future readers know where a rule came
from.

**What we deliberately do not take** is unchanged from
[ROADMAP.md](ROADMAP.md) §5: always-on capture, voiceprints for
non-consenting bystanders (their `recurring_voices.py` is exactly the
database we refuse), summary templates, sending email. Their scale machinery —
Firestore transactions, outbox workers, Typesense/Pinecone projections, cohort
flags, 2,200 lines of feature-flag registry — is correct for them and would be
cargo cult for us at one user.

---

## A. Memory and cross-conversation linking

This is where they are furthest ahead of us, and where the gap is design, not code.

### A1. Layers with an adjudication deadline — **built**

One store with `layer ∈ {short_term, long_term, archive}` as a **field**, not a
collection — a fact that moves between layers must not move between tables.
Every intake starts `short_term`. The TTL is **"an adjudication deadline, not a
delete timer"**: reaching it never hides an unadjudicated item, it only means
something must decide. Exactly one terminal route settles each pending item,
and "no generic batch pass, call-site promotion, or user-asserted fast track
may bypass consolidation".

`MemoryLayer` is now on every row, `ADJUDICATION_DAYS` is 7, and
`needs_adjudication` reports a row that is overdue a judgement without changing
anything the row answers — it is still current, still searchable, still
citable. `MemoryService.adjudicate` is the daily pass, and its promotion rules
are deterministic and in code, tried in order of evidence quality:

| Rule | Promotes on |
| --- | --- |
| `user_corrected` | a person edited it. Nothing outranks that |
| `corroborated` | two or more distinct conversations |
| `decided_and_dated` | a decided basis with a confident date — the one shape where a single hearing is already checkable |
| `user_confirmed` | `resolve_conflict` — a person settled it, and the keeper comes back out of the archive |

Everything else is **held**, which is not a rejection: it stays short-term,
stays visible, and is counted. `AdjudicationResult.overdue` is the number that
matters — a growing one means the rules are stricter than what extraction
actually produces, which is a prompt problem surfacing as a number rather than
as a user complaint.

**The terminal route was the real find.** Three code paths retired a memory —
the supersede path and the conflict path shared `_invalidate`,
`resolve_conflict` closed its rivals by hand, and `correct` did a third thing —
and two had already drifted: only one set `correction`, and none of them could
have set a layer. They are now one `_retire(old, new, reason)`, and the reason
(`superseded`, `corrected`, `resolved_against`) goes on the row, so "why is
this not current" is answerable from the row rather than inferred from which
fields happen to be set. `_promote` is the only writer of `long_term`, asserted
by a test that reads the module's own source — the behaviour is what a future
change would quietly break.

One counter did not survive contact. `already_settled` was meant to count rows
retired while they sat in short-term, and it can never fire: retiring a memory
always archives it, so the loop's first check skips them. It is now
`inconsistent`, described as what it is — a canary for a short-term row with a
closed interval, which no code path can produce and a partial restore could.

### A2. `basis`: decided / proposed / observed — **built**

A memory's `basis` is `decided` only for a commitment or decision **on tape by
the owner**, `proposed` for suggestions and plans without a decision, and
`observed` otherwise. Only `decided` may set a standing-attribute slot; sweep
candidates whose basis is `proposed` are dropped outright
(`dropped_basis_proposed`).

This is our speech-act classification applied to memory, which we never did. We
classified the utterance and then let any sufficiently-confident item become a
fact.

`MemoryBasis` now sits on `Memory` and `MemoryCandidate`, mapped from the act
in `BASIS_BY_ACT`: commitment and decision are `decided`; **assignment and
requirement are `observed`**, because "you should send it" and "we need it
sent" both describe work nobody present has taken on — which is the
distinction the open-loops ledger already rests on; everything else is
`proposed` and never admitted.

Their "only `decided` may set a standing attribute" has no slot in our schema,
so it became the rule that actually bites here: **an observed statement may
not close a decided one.** We found a real bug writing it. "We decided the deck
ships Tuesday" followed by "we need the deck by Friday" went down the conflict
path, invalidated the decision, and the restated need became the current answer
to when the deck ships. Both of the paths into closing a row — the
`supersedes` hint and same-key contradiction — are now gated by `_may_close`,
and a refused close **merges instead**: the mention still counts, the quote is
still kept, the decided row stays current.

Two cases stay open on purpose: a decision closing a decision is a real change
of mind and is what the bi-temporal rows exist for, and two observed statements
disagreeing is a genuine conflict where neither is authoritative, so neither
wins silently. A later commitment also **upgrades** an observed row, and a
restatement never downgrades a decided one — settledness is earned once.

### A3. Every memory names a subject — **adapted, and the drop refused**

`about` is mandatory. Subject-less, `unknown` and `uncertain` rows are omitted
(`dropped_subjectless`). Combined with owner attribution below, this is the
rule that stops "someone is worried about the timeline" from becoming a fact.

**We took the field and refused the drop, and the reason is a difference in
what our memories are.** Omi's facts are attributes of a person — "Based in
Seattle" — so one with no subject is meaningless. Ours are items of work, and
a work item always names its object in its own title. The failure mode the
drop guards against does not exist in our schema, while the rows it would
delete are real: an unowned requirement ("the enclosure still needs ordering")
is exactly what the open-loops ledger's unattributed bucket is for, and
[ROADMAP.md](ROADMAP.md) commits to `unknown` being a first-class answer rather
than a reason to discard.

So `Memory.subject` is recorded — project, else a named owner, else the work
itself — because "what is this about?" should be answerable without re-parsing
`content`, and because A5's entity pages will be built on it. Nothing is
dropped for lacking one.

### A4. Owner attribution requires unique speaker-cluster evidence — **built**

`utils/conversations/owner_attribution.py`: before a memory may claim
`about=user`, there must be a **unique owner speaker cluster**. Ambiguous or
absent clustering **demotes** the claim rather than rewriting it as a
third-party fact. "Owner attribution has no model override."

**We had the resolver and were not using it where it mattered.**
`services/attribution.py` resolves `self` against who was in the conversation
and returns typed evidence — `STATED_ALONE`, `SOLE_SPEAKER`, `NAMED`,
`UNRESOLVED_SPEAKER`, `UNKNOWN` — and `services/tasks.py` has always called it.
`services/memory.py` did not: it wrote `item.owner` straight through. The same
sentence therefore became an open question on the task and an asserted fact in
memory, which read "self committed to ..." for a conversation in which two
people could have been speaking.

Memory now resolves through the same function and records `owner_evidence` on
the row, so an owner the user stated and an owner nobody can evidence stop
looking identical. An unresolvable one is demoted to `unknown`, never
reassigned to the other person in the room, and a later conversation that names
the person repairs it — better evidence replaces weaker evidence, never the
reverse.

Their schema-field warning stands unaddressed and still applies to us: a
defaulted speaker id, once persisted, looks real after reload. That belongs
with item 8.

### A5. Knowledge-graph assertions — **built**

The graph needed **no new identity scheme**, which is why this came in well
under estimate. `Memory.key` was already a node name - `person:manan`,
`project:investor pitch`, `fact:investor pitch:send the forms` - so the nodes
existed before the graph did, and an edge is a relation between two keys.

**What is derived, and from what.** Their rule is that a model "may plan an
edge" but the writer "never writes graph documents directly and never parses
model output". `services/graph.py:derive` is a pure function over already
validated fields, returning typed `EdgePlan`s and nothing else:

| Predicate | Derived from |
|---|---|
| `about` | a fact's `attributes["project"]` |
| `owned_by` | a fact's owner, **only when `OwnerEvidence.is_attributed`** |
| `works_on` | the two above together |
| `spoke_with` | two person rows with `speaking == "true"` |

The owner gate is item 8 inherited whole, and it is the load-bearing part: the
point of making every triple citable is defeated if the citation is "a model
thought so". An unresolved speaker asserts no `owned_by` edge at all, while
its project edge still stands - because the project was not guessed.

Predicates match their `^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$`, and every stored
edge carries the `memory_ids` and `session_ids` that assert it. An uncited
edge is treated as a bug rather than a fact and is **never served**, which a
test enforces by writing one straight to the store, since no code path
produces one.

**On "atomically with the memory".** We keep the half that matters - edges are
derived in the same call that wrote the memories, from those memories, never
by a later enrichment job - and we cannot honestly claim the other half: the
JSON repository locks per file and has no cross-file transaction, so a crash
between the two writes leaves the ledger ahead of the graph.

That is survivable, and the reason is worth stating because it also decides
item 11: **the graph is a projection, not a source.** Every edge is derived
from fields still sitting on the memory rows, so `rebuild` reconstructs the
whole thing from the ledger and also drops edges an archived or corrected
memory no longer implies. Nothing in the graph is the only copy of anything,
so a torn write costs freshness and nothing else. A graph failure is caught
and logged rather than propagated: a projection is not worth losing a
commitment over.

**Traversal** (`core/traversal.py`) is pure, like `core/lineage.py`, and takes
their bounds as given: 2 hops, 25 edges per node, 60 triples. Three things
were worth doing differently:

- **Breadth-first, not depth-first.** When the budget runs out, what you have
  should be everything near the entity rather than one long thread away from
  it.
- **Edges are walked in both directions.** `owned_by` read backwards is "what
  does this person own", which is the question an entity page asks.
- **The bounds are reported, not applied silently** (`fanout_truncated`,
  `budget_exhausted`). A caller that cannot tell a complete answer from a
  truncated one will eventually present a truncated one as complete.

Cycle safety is not optional here and the lesson came straight from A6:
`spoke_with` is symmetric and walked both ways, so *every* two-speaker
conversation is a loop.

**Entity pages** keep their caps (30 related, 20 facts) but go **one hop, not
two**: a second hop brings in what is attached to the neighbours, which reads
as noise on a page even where it is useful in a prompt. `min_layer` is not
imposed - restricting pages to long-term memory would leave them empty
exactly when a new user has most to look at, since promotion needs
corroboration.

**A test bug it exposed.** `tests/test_api_utterances.py` had a `_record`
helper that closed a session without draining the pipeline, so six tests
raced the background worker. It had already failed once intermittently and I
had left it alone; the second failure made the cause legible. Fixed at the
helper, five clean randomised runs.

### A6. Alias collapse by lineage, cycle-safe — **built, with the premise corrected**

Their `canonical_lineage_root` walks `canonical_memory_id` / `superseded_by`
tracking visited positions, and on a cycle returns `min(path[cycle_start:])` —
the stable representative — with a comment explaining why the tail must be
excluded: `A→B→C→B` would otherwise resolve differently depending on where the
walk started.

I wrote above that "we need this the moment our bi-temporal chains get long".
That was half right and the wrong half was the premise. **I could not construct
a cycle through any current writer**: `superseded_by` is single-valued, `_retire`
only ever points an older row at a newer one, and `resolve_conflict` clears the
keeper's link, so every cycle I built broke itself. The cycle check is insurance,
not a bug fix, and `core/lineage.py` says so — stored rows outlive the
invariants of whatever wrote them, and a walk with no check does not return a
slightly wrong answer, it hangs the request.

The real gap was simpler and worse: **nothing walked the chain at all.** We
wrote `superseded_by` on every retirement and answered "which row is current"
by matching on `key` — which a user correction can change, after which the
chain is the only thing connecting the versions. `current_version` now follows
it, and `_collapse_hits` applies it to search, where three versions of one
deadline used to fill three of the user's twenty result slots. A match against
a superseded version still counts and resolves to the live one, which is the
useful behaviour rather than a concession: somebody searching "Friday" for a
deadline that has moved off Friday wants exactly that fact, and the answer they
need is its current version.

### A7. Rejections become negative examples, not just suppression — **built**

When the owner rejects a memory, `rejected_memory_feedback.py` feeds it back:
**up to eight** newest non-restricted rejections from the last **30 days**,
normalised to **180 chars each / 1,600 total**, injected at user-message
priority *after* the prompt-cache breakpoint, cached in-process for **5
minutes** and invalidated on any memory mutation.

Cheapest high-value item on this list, and every detail in it is a real
constraint. Ours is `backend/app/services/rejections.py`, with their caps kept
verbatim — they were measured in production and we have nothing better.

Three things the implementation added:

- **Deleting is overloaded, so it had to be split.** A user deletes because the
  fact was wrong, and also because the content should not exist anywhere.
  Keeping a rejection record for the second case preserves exactly what they
  asked to be rid of, so `delete` takes `remember_as_example`, exposed as
  `DELETE /v1/memory/{id}?feedback=false`.
- **Purging a session is not a rejection.** Deleting a conversation cascades to
  the memories only it supported, and that path ran through the same `delete`.
  The user removed a recording, not a reading of it: the fact may have been
  correct and simply has no evidence left. Caught by writing the test; it would
  have quietly taught extraction to avoid facts nobody called wrong.
- **The block is empty, not absent-but-formatted.** `USER_TEMPLATE` is written
  so a user with no rejections gets a byte-identical prompt to the one that
  existed before the feature. A prompt that differs between users with and
  without history is a prompt whose regressions cannot be reproduced — pinned
  by a test that renders both and compares.

The framing of the block itself is ours, and it is the part most likely to be
got wrong: these are statements a person said no to, not a taxonomy of error,
because we do not know *which part* was wrong. "Do not record facts like these"
would be the wrong instruction — a near-identical sentence may be exactly right
in another conversation. What transfers is scepticism, not a ban.

`GET /v1/memory/rejections` lists them with `in_use`, so "why has it stopped
recording X" has an answer, and so does "why is it still recording Y" — the
record is kept forever, but only the newest handful inside the budget is
teaching anything.

### A8. Duplicate suppression the model can cite — **already covered**

The extraction prompt is handed existing memory ids prefixed in the lookup
rows; the model may mark a candidate `duplicate_of: <id>`. A marker citing a
real lookup hit skips the candidate (`skipped_duplicate_lookup`); **a non-empty
marker that is not one of those ids is ignored and the candidate is treated as
new**. That last clause is the whole trick — a hallucinated id cannot silently
delete a real observation.

They need this because their extraction is free text. Ours is not:
`MemoryCandidate.key` is a normalised `kind:project:title`, and `_resolve`
merges a re-mention deterministically, with no model involvement and no id to
hallucinate. Building the lookup would mean handing the extractor the user's
memory list on every conversation — real cost, real prompt-cache churn — to
reach a worse version of what the key already does.

The transferable half is the defensive clause, and we already hold it: the
`supersedes` hint is free text matched by similarity against stored facts, and
a hint that matches nothing above the threshold stores the candidate as new
rather than guessing. Same discipline, arrived at for the same reason.

### A9. Indexes are projections, never authorities

"Keyword/vector results are candidates only and must hydrate against the
universal repository before return." Restricted, archived, superseded and
tombstoned items stay excluded even when a provider row lags. Restricted items
are **delete-only** in every index: their content never reaches the keyword,
embedding or vector provider.

*We have no index yet, so this costs nothing now and saves us later.* The rule
to write down before we add embeddings: retrieval returns ids; the repository
returns content.

### A10. Deletion that cannot be resurrected

Tombstones and overrides are **committed before** cleanup, so a retry or a
cleanup outage can never resurrect or duplicate content. Conversation delete
cascades to `tombstone_source` on linked short-term items. Account deletion
closes over items, evidence, operations, reviews, assertions, outbox,
projections, overrides and task sidecars, and **account-generation fences**
stop an old lease from resurrecting a recreated account.

### A9/A10 as built — the rule caught a bug I had just written

A9 was filed as costing nothing now and saving us later, on the grounds that we
had no index. That was wrong by the time we got here: **item 9's graph is an
index**, and it had precisely the hazard A9 describes.

**Two live violations, both found by applying the rule rather than reasoning
about it.**

*The graph served archived memories.* `rebuild` drops edges the ledger no
longer implies, but only when it runs. Between writes, an archived or deleted
memory kept asserting its edges, so an entity page showed a neighbour that had
been retired - the projection lagged and the reader trusted it. A probe
confirmed it before any fix: two related items before archiving, two after.

*Search returned facts retired with no successor.* The lineage collapse from
A6 resolves a superseded match to its live version, which is the documented and
desirable behaviour. It cannot help when there is no successor to resolve to -
a fact retired as `resolved_against` has been settled *against*, and answering
with it presents a closed question as an open one.

**The fix is the rule, stated literally: the index proposes, the ledger
disposes.** `GraphService._live_memory_ids` hydrates every edge on read, and
an edge is served only while at least one memory that asserts it is still
live. That makes the projection's lag invisible rather than wrong, and it is
cheaper than it looks because the entity page was already reading the ledger
to hydrate names.

It also gives A10 for free, and more robustly than cleanup can. **A deleted
memory cannot be resurrected by a stale edge, whatever happened to the
cleanup**, because serving is gated on the ledger rather than on the
projection being current. Deletion still cascades to the graph, but for
hygiene only - a key like `fact:investor pitch:send the forms` is itself
content, and should not sit at rest after the user asked to be rid of it.

**A10's ordering was already correct**, which is worth recording: `delete`
commits the rejection tombstone *before* removing the memory, so a crash
between them leaves the fact suppressed rather than resurrectable. There is
now a test that asserts the order of those two operations, because the
guarantee is entirely in the ordering and nothing else makes it visible.

Not adopted: account-generation fences and the account-deletion closure over
outbox and sidecars. Both are multi-tenant cloud concerns, and we have one
store per deployment with no outbox and no leases to fence.

### A11. Decision-path telemetry

`canonical_memory_decision_path.v1` emits, per decision, the route taken and
counters: `dropped_subjectless`, `dropped_basis_proposed`,
`demoted_owner_untrusted`, `skipped_duplicate_lookup` — **with no memory or
transcript text**. Extraction becomes measurable without becoming a privacy
hazard. We have `log_event` already; we lack the vocabulary.

---

## B. Question answering and retrieval

### B1. BM25 + Reciprocal Rank Fusion  `utils/retrieval/hybrid.py`  — **built**

85 lines, no dependencies, no index: over-fetch candidates, score them with
Okapi BM25 (`k1=1.5, b=0.75`) in memory, and fuse the keyword rank with the
semantic rank by RRF (`1/(k + rank)`, `k=60`). Their comment states the reason:
"Pure vector search misses exact-keyword queries (a phone number, a specific
name, an acronym) where the literal token matters more than semantic
similarity."

Our `services/retrieval.py` scored a hit by term presence × field weight. No
inverse document frequency, so a word in every conversation was worth as much
as a word in two; no length normalisation, so a long transcript beat a precise
title on volume.

**What we actually built, and why it is not what this entry first said.**
Fusing BM25 with the existing scorer was measured against twenty
near-identical conversations plus one that held the answer, and it moved the
answer from 21st to 9th — still outside a window of eight. Two findings came
out of that:

1. **Fusing ranks does not repair a broken ranking, it only outvotes it** — and
   against a crowd that the first ranker likes, the vote is lost. The defect
   was *inside* the scorer, so that is where the fix belongs.
2. **Tied scores must not share a rank.** The first implementation gave a tie
   group its best position, which makes twenty tied documents each carry
   first-place weight and renders their fused score unbeatable. Ranks must be
   ordinal, with ties broken on a stable row id — never on list position,
   which would make the eval set depend on repository iteration order.

So `core/ranking.py` provides BM25's two primitives (`idf`, `saturation`) and a
`Scorer` that multiplies them by the field weight a hit deserves — which is
BM25F — and `services/retrieval.py` projects conversations, memories and tasks
into the same four fields (title / content / quote / transcript) so each field
is normalised against the average length of *that* field. Document frequency is
measured over the query's candidate set, including rows that will score zero.
One explainable number, with the matched surface forms reported beside it.

On the measured case the answer now scores 2.295 against the crowd's 0.207,
and a query of only the ubiquitous term collapses to the priors, as it should.
`rrf` and `ordinal_ranks` stay in the module, unwired, as the seam for phase
1e — with the tie-group finding pinned by a test so it cannot be lost.

### B2. Fail-closed scope  `utils/retrieval/ARCHITECTURE.md`

"An active `chat_scope` is fail-closed: a tool that cannot honour the scope
refuses rather than falling back to searching all memory. **An empty date
intersection is an error, not a widened query.**"

*We already refuse to silently inherit filters in `services/chat.py` — the chips
are the feature.* This is the server-side half of the same principle, and we
should state it as an invariant before we add tools.

### B3. A miss is not proof

"A miss cannot prove that the user never said something because full transcript
text is not consistently indexed." Their `transcript_recall.py` enforces one
evidence policy: **no-evidence follow-on text is withheld and replaced by a
fixed unverified answer.**

*We do this for the empty case* (`NO_MATCH_ANSWER`, and we never call the model
with nothing). What we do not do is distinguish "nothing matched" from "nothing
matched **and the index cannot answer this kind of question**". Our utterance
index is complete, so for us the honest sentence is different from theirs — but
the sentence must be deliberate either way.

### B4. Stable, ordered tool registry

"`CORE_TOOLS` remains stable and ordered so prompt-cache prefixes remain
reusable." Tool calls receive the authenticated uid from request configuration
and **never infer identity from user text**. Results are bounded before model
invocation (`tool_result_boundaries.py`), with caps of 10 tool calls, 500k
context tokens, 30s per external call.

*Directly relevant to our MCP decision (A2 in the pick list).* Tool order is a
cost decision, not cosmetics.

### B5. Date resolution before search

Relative dates resolve in the user's timezone **before** the search runs, and
tool-supplied bounds are *intersected* with the request's scope. We resolve
dates deterministically in code already (`core/dates.py`, `core/when.py`) —
this confirms the design and adds the intersection rule.

---

## C. Open loops — **built, and half of it refused**

Their `backend/utils/open_loops/` is the same feature as our ledger with three
PRs of hardening on top. Reconciling the two was the whole job, and the first
finding was that **half their module solves a problem we do not have.**

Their loops are extracted separately from their action items and matched back
by token overlap, which is why the store carries a stable `who + what + kind`
hash, a Jaccard ≥ 0.6 **and** containment ≥ 0.8 loop↔task match, a second pair
of thresholds at 0.7/0.8 for merging duplicates, and a rule that a matching
task is linked rather than dropped. Ours needs none of it: `services/loops.py`
is a projection over open tasks, so **the task is the loop** and its id is the
stable key. Whether the work is done is `Task.status`, which the ledger, the
briefing and search already read. "Strong-link completion" is likewise moot —
there is no weak link to guard, because there is no link.

What we had instead was the opposite gap: no surface at all. The ledger showed
every open loop forever, with no notion of having asked. So the adopted half is
the lifecycle, now `services/review.py` (pure) and `models/review.py`:

| Their rule | What it became here |
| --- | --- |
| Expiry with no signal: 7 d, own_commitment 10 d, owed_to_user 14 d | `DORMANT_AFTER_DAYS` by `LoopSide`: shared/unattributed 7, mine 10, theirs 14. A dormant loop stays in the ledger and stops earning cards; a second conversation lifts it at once |
| Terminal retention, no revival | `ReviewState.DROPPED` is terminal, and reopens only on a re-mention **and** 14 days (`REMENTION_COOLDOWN_DAYS`). Either alone is refused — one lets the week's chatter undo the answer, the other reopens a loop nobody has spoken about since |
| Re-ask cooldown 2 days, re-armed by due_soon | `RE_ASK_COOLDOWN_DAYS`, re-armed only while the deadline is *near* |
| 3 slots a day, value ≥ 3 | `MAX_SLOTS` / `MIN_VALUE`, over a scored `value_of` that returns its reasons |
| Self-contained card: who, what, which conversation, weekday, why now, ≤180 chars, no relationship/medical/legal inference | `build_card`, a template over stored fields only. There is no model in the path, so there is nothing to infer with — the cost is plainer wording, which is the right way round |
| 70-day synthetic replay | `test_a_loop_nobody_answers_is_asked_a_bounded_number_of_times` |

Two things changed in the writing. **"Due soon" had to mean near the deadline
on either side, not merely past it** — re-arming the cooldown on any overdue
date meant a six-week-old deadline earning a card every single day, which is
the exact nagging the budget exists to prevent. And **reading the queue must
not record that we asked**: `GET /v1/tasks/review` marks nothing unless the
caller passes `mark_asked`, because a client that prefetches or re-renders
would otherwise silence cards the user never saw.

Answering is three buttons and no free text. `done` completes the task rather
than recording completion on the review — there is one answer to "is this
done", and it belongs where the rest of the app already looks for it.

## D. Transcription, diarization, identity

### D1. Real VAD — **blocked on a prerequisite I had not checked**

Silero VAD v6 ONNX, and the constants that are otherwise a day of debugging:
16 kHz, **512-sample windows (32 ms)**, a **64-sample context tail prepended to
each inference call**, recurrent state shape **(2, 1, 128)** passed per call.
Their comment: "The context is critical — without it the recurrent state cannot
track speech across chunks and probabilities stay near zero."

**Those constants are not the work, and this item was mis-scoped at 2–3 days.**
Silero consumes raw 16 kHz PCM, and nothing in this product has any:

- Android capture uses `MediaRecorder`, whose only acoustic output is
  `getMaxAmplitude()` — a peak meter. Running a model on-device means moving
  capture onto `AudioRecord`, owning the encoder that `MediaRecorder` currently
  provides, and adding onnxruntime plus the model asset. One microphone client
  at a time, so it cannot run alongside.
- The backend holds encoded blobs and has no decoder, no numpy and no
  onnxruntime. Running it server-side means adding all three to a service whose
  dependency list is ten lines on purpose.

Either is a real project, and neither is verifiable in a session with no device
and (until this item) no mobile test runner. The constants above are recorded
here so the day of debugging is not paid twice; the prerequisite is **a capture
path that yields PCM**, and that is the next decision, not this one.
It has since been made: **on-device, in Kotlin, via `AudioRecord` at
16 kHz** — see [PCM_CAPTURE_DECISION.md](PCM_CAPTURE_DECISION.md), which
also settles the MIT licence question and records the model constants.

### D1a. The gate the second line needed — **built instead**

What the investigation did turn up was a defect in the gate that actually runs,
and it is the same lesson as `min_speech_duration_ms`:

**The device gate decides on peak amplitude over a whole segment.** One door
slam anywhere in forty-five seconds keeps the lot. There was no
minimum-speech-*duration* rule on the native path at all — which is precisely
what `vad.ts` was raised to −35 dBFS to achieve on the other path, after a
morning where six near-silent segments of eight came back as Whisper
inventions, one of them a fabricated commitment. The native service already
samples every 500 ms and `getMaxAmplitude()` resets per call, so **each tick is
a 500 ms window with its own level** — and all of it was being thrown away to
keep a running maximum.

**And `peak` never left the phone.** The Kotlin comment says it is stored "so
the threshold can be tuned from real recordings rather than from taste", and
nothing uploaded it, so those numbers could not exist.

So: the recorder now counts its loud windows (with two thresholds, for the same
reason Silero enters at 0.5 and leaves at 0.35 — one threshold cuts a sentence
at every unstressed syllable), and reports `peak` and `speech_ms` with the
segment. `services/transcription/gate.py` applies the duration rule *before*
the STT request, which is the 94% cost. A segment arriving with no measurement
is transcribed, because absent evidence is not evidence of absence.

**The strict rule lives on the server, deliberately.** The device drop deletes
the file and cannot be reconsidered; a server skip keeps the audio, keeps it
re-transcribable, and can show the user what was measured. Given this gate is a
weaker instrument than Silero, the irreversible half stays conservative.

`SegmentStatus.SKIPPED` is a third state, and the capture receipt now reports
`skipped_s` separately from `silent_s` and never folds one into the other:
*silent* claims the audio held no speech, *skipped* says we chose not to look.
Only one of those is a claim about the world.

### D2. Gate behaviour — **not applicable as written**

`finalize()` as a soft pause, a 2 s wall-clock idle flush, max-context not
forcing a flush. These govern a *streaming* gate that holds partial speech
between inferences. Ours does not stream: segments are fixed 45-second files
and are never split at a pause, exactly so a sentence cannot be cut in half.
The rules protect against a failure our shape cannot have. The one transferable
piece — two thresholds rather than one, so a gate does not chatter — is in
`CaptureService.kt` above.

### D3-D5. Clustering and re-diarization — **blocked with item 7**

Two operating points (strict enrolment verification with a margin, permissive
in-session clustering); bounded greedy clustering capped at **8** centroids
where the nearest absorbs an over-capacity clip *even when it misses the
threshold*, returning `capped=True` and keeping the miss out of the running
mean; conversation-local speaker ids re-diarized after the fact by a pure
function over per-segment embeddings.

All three consume **speaker embeddings**, and our transcript has no speaker
labels at all: `TranscriptSpan` is `start_s`, `end_s`, `text`, because Groq's
`whisper-large-v3-turbo` does not diarize. `models/analysis.py` says so
outright — "the model cannot obey it: the transcript has no speaker labels" —
and `SpeakerMatch.trustworthy` is `False` because no real speaker model is
wired up at all. This is the same prerequisite as §D1 plus an embedding model
on top, so it is one decision, not two.

Worth noting what we *do* already have, since it is half of D3: `models/voice.py`
carries two thresholds with an **UNCERTAIN band between them** (0.72 / 0.45),
owner-only enrolment, and `is_owner` gated on `trustworthy` so an unvalidated
model cannot attribute a commitment to anybody. D3's warning is against
conflating verification with clustering; we have the verification operating
point and no clustering to conflate it with.

### D6. Manual assignment is authority — **built, and it was not**

A human correction outranks every inference, and a weighted tally records
*how* each label was earned. Their storage doc adds the companion rule:
"Speaker names require identity evidence or a manual correction: **a contact
name or meeting roster alone does not identify a voice**."

This needed no model, and checking it against our code turned up three
defects, in rising order of severity.

**One: an answered question kept being asked.** `TaskService.update` set the
owner string and left `owner_evidence` reading `unresolved_speaker`, so a task
a person had already settled still carried its candidate list and still
answered `should_ask`. Two blocks below in the same method, a date the user
sets is marked CONFIDENT "by definition" — the right instinct, applied to one
field and not the other. There is now an `OwnerEvidence.USER_ASSIGNED`, the
strongest value, and `is_authoritative` to name what makes it different.
Clearing the owner records `UNKNOWN` instead: "I do not know either" is an
answer, but it is not an attribution and must not claim to be one.

**Two: inference could overrule a person.** `current.edited` guards the owner
*string* against re-extraction; the `owner_person_id` branch beside it guarded
nothing, so a later conversation naming somebody else reassigned the person
link on a task the user had settled. It is now gated on `is_authoritative`,
and an unsettled task still learns from a later mention — only a human answer
is protected.

**Three, and the worst: a correction did nothing where it was aimed.**
Correcting the owner set the string and left `owner_person_id` pointing at
whoever it named before. `services/loops.py` reads the link *first*
(`classify_person(person) or classify(...)`), so the correction looked right
in the task list and changed nothing in the open-loops ledger — the one screen
it was made for. The link now follows the name.

**And the measurement that was promised.** `LabelEvidence` counts
attributions per person by how they were earned — `auto_named`,
`auto_matched`, `user_assigned`, `user_corrected`, `voice_confirmed` — with
their rule enforced: a name match is `auto_matched`, never `voice_confirmed`,
because knowing Pulkit was in the room is not knowing which sentences he said.
`GET /v1/tasks/attribution` rolls it up with `resolvable_by_owner_voice`: open
work where somebody took something on and the only question was whether that
somebody was the user.

That number is the point. [ROADMAP.md](ROADMAP.md) justifies building the
ledger before enrolment because it "makes the value of enrolment measurable
rather than assumed", and `services/loops.py` repeats it — and nothing
measured anything, so the case for enrolment rested on the intuition it was
meant to test. It is a count of stored rows, and it claims only what enrolment
would have had the *chance* to resolve, never what it would have got right.

### D7. Language detection honesty

A provider language code is used only when **all final tokens in a segment
agree**. Otherwise `langdetect` runs off the event loop, requires **≥24
letters**, and needs a **0.95 top-probability floor** before it will call
anything a mismatch. Only normalised codes reach logs; the private
provider-language field is stripped before persistence.

---

## E. Storage, data types, privacy

### E1. Per-user key derivation  `utils/encryption.py`

HKDF-SHA256 over a 32-byte master secret with **the uid as salt** and
`info=b'user-data-encryption'`, derived keys cached in a `TTLCache(10_000,
86_400)` behind a lock, AES-GCM with a 12-byte random nonce prefixed to the
ciphertext, base64 out. ~60 lines. Refuses to start if the secret is missing or
short.

*We have `core/crypto.py`; this is the shape to converge on,* and the
start-up refusal is the part most codebases skip.

### E2. Derived blobs: compress, encrypt, mark

Their loop store writes "the whole loop dict as one derived JSON blob,
zlib-compressed and AES-encrypted for every user, **plus a plain
`status`/`last_activity_at` triage mirror**", with a
`*_compressed` marker field so a reader knows the shape. "The collection is
streamed whole and filtered in code — no queries, no new indexes; expiry,
terminal retention and the open cap keep it small."

*That is our JSON repository's exact posture,* arrived at independently and for
the same reason. The transferable parts are the **plain triage mirror** beside
the encrypted blob, and the marker field.

### E1/E2 as built — derivation where the data is actually per-user

**The awkward part first.** Per-user keys buy nothing on their own in our
layout: the master secret derives every user's key, so anyone holding it still
holds everything, and our JSON stores keep all users' rows in one file -
`memories.json` is not one user's memories. Encrypting those per user is not
possible without partitioning them first, and *that* - not the derivation - is
the real prerequisite for cloud storage. Building HKDF and leaving it uncalled
would have been the same mistake as `CARRIED_FIELDS` in §E8.

So it was applied where our data genuinely is per-user: **audio blobs**, the
most sensitive artefact we hold and the first thing that would ever go to a
bucket. `blob_key` now leads with the owner (`manan/sess/seg.wav`), and
`LocalBlobStore` derives that user's key from the key itself, so no read path
had to grow a parameter.

What it actually buys, stated without inflation:

- **A tenancy bug fails loudly.** Audio sealed for one user raises
  `DecryptionError` in another's context rather than returning bytes. The
  worst bug a product like this can have - one person's conversation served
  to another - stops being silent.
- **One user's audio is one subtree**, which is what makes it possible to hand
  a single user's recordings to a backup without handing over everyone's.

It is *not* isolation from the operator, and saying so matters in a module
whose own docstring warns against "the dangerous kind of security theatre".

**Migration.** `Segment.blob_key` is persisted and never recomputed, so
existing two-part keys keep arriving at the store unchanged. The store decides
by key shape: three parts means a derived key, two means the master key. Same
posture as the `AUDX1` prefix itself - old data stays readable, new data is
better protected, nothing is rewritten in one risky pass.

**The start-up refusal, which was the real gap.** The plan called this "the
part most codebases skip", and we skipped it. A malformed key was already
fatal, with better reasoning than theirs; a *missing* key was silently
plaintext. `require_encryption` now makes that fatal too. It stays off by
default - plaintext on a laptop is a documented choice here, not an accident -
but the failure it prevents is silent and permanent: a month of transcripts
written in the clear while the operator believed otherwise. Omi refuses
outright; we let the operator choose, and refuse to let them choose it by
accident.

**E2** needed nothing. "Streamed whole and filtered in code - no queries, no
new indexes" is already our JSON repository's exact posture, arrived at
independently. Their `*_compressed` marker is our `AUDX1` magic prefix, which
does the same job and additionally makes the plaintext-to-encrypted migration
survivable. The plain triage mirror beside the encrypted blob is a concession
to querying inside an encrypted document store; we filter in code after
loading, so there is nothing to mirror.

### E3. Server-only fields that never reach the wire

`open_loop_extractions` lives on the conversation document as "a top-level
server-only field, **never on the `Conversation` client wire model** (the
pydantic model filters it on every read path)". Write semantics are specified
for all three cases: content → payload; parsed-but-empty → explicit `null` so a
reprocess *clears* a stale value; skipped → field omitted so a merge *keeps* the
previous value.

*That three-way distinction is a bug we would otherwise write.* We have the
same reprocess path in `services/pipeline.py`.

### E4. Episodes  `docs/storing-conversations.md`

Episodes close after **30 minutes of recorded quiet** with a **four-hour span
cap**. Delayed audio keeps its *recorded* start and end — "upload completion
does not extend the recording's duration". Episode ownership uses recorded time
across devices, including closed episodes from earlier in the day; with no
covering episode, delayed audio forms a **closed historical episode**.

### E5. Out-of-order merge

The sync intake transaction "joins compatible adjacent intervals **in either
direction** and stores transcript offsets relative to the earliest capture. A
later-arriving earlier chunk can still join the same conversation across
uploads." When a conversation cannot accept more speech within its document
budget, speech continues in a **separate** conversation, split at
transcript-segment boundaries, **without truncation**.

*Our Android capture queue uploads segments that can arrive out of order* and we
have no stated merge rule.

### E6. The honesty rules, stated as data contracts

Three sentences from their storage doc that belong in ours verbatim:

- "A recording's location describes its owner; **it does not establish where
  remote participants were**."
- "Matching wall-clock windows alone **is not proof of shared speech**, and
  unmatched speech must remain available."
- "A stored recording and its generated notes are separate results. A recording
  can remain available in history while generated summaries, memories, or
  action items are absent."

And from the screen-activity contract, the generalisable one: **query
completeness is separate from capture completeness**, and when the system
cannot tell, it reports `unknown`. That is our capture-integrity receipt
(captured / gap / silent) expressed for a different surface — independent
arrival at the same idea, which is the strongest evidence it is right.

### E7. Client projections bound to a content hash

A desktop on-device summary may be displayed only if its `transcript_sha256`
(encoding v5, **including speaker identity and attribution**) matches the
response's segments; binding it "does not modify canonical `structured` or
create authoritative tasks or memories", and an enriched canonical overview
always wins over a retained projection.

### E8. Task identity across reprocess  `utils/conversations/action_item_identity.py`

Reprocessing replaces a conversation's tasks. Recreating them under fresh ids
dropped the `exported` marker, so every reprocess re-offered unchanged tasks to
Todoist/Asana/ClickUp. Their fix is deliberately **non-fuzzy**: a new item is
the same task only when it is the same conversation and the `identity_key`
values are equal and non-empty, where the key is an exact canonical form of the
description — Unicode width/typography normalised, case-folded for ordinary
text, zero-width/BOM removed, sentence punctuation and whitespace collapsed,
but **internal punctuation, numeric signs and Unicode joiners retained because
they can change meaning**, and case retained in code-bearing descriptions.
"Nothing fuzzy: no embeddings, no similarity threshold, no cross-conversation
lookup." Equal keys pair one-to-one; ties prefer same due instant, then an
exported row, then the oldest. A kept row lends its id and export marker; every
other field is the new extraction. A reworded task is new.

They also document the case they deliberately do **not** cover (Apple
Reminders) and why keeping the link would be worse than a duplicate.

*We re-extract on reprocess too.* We will hit this the day we add any outbound
task integration, and `CARRIED_FIELDS` is the right shape.

### E3/E4/E5/E8 as built — one real bug, three already right

Checking these against our code mattered more than building them.

**E3 — server-only fields.** Already correct: `dedupe_key` is on `Task` and
not on `TaskResponse`. The DTO also makes the *opposite* call deliberately,
with better reasoning than their rule has - `owner_evidence` and
`owner_candidates` are sent to the client on purpose, because "an attribution
the user cannot interrogate is one they have to take on trust, and this is the
claim the whole product rests on".

Their three-way reprocess semantics (content → payload, parsed-empty →
explicit null, skipped → omitted) is **not built, because we have no reprocess
path at all** - there is no `reprocess` anywhere in the backend. Building write
semantics for a call site that does not exist would be inventing the hazard.
What does exist, `TaskService._merge`, only ever *improves* a field and never
clears one, which is the conservative half of their rule.

**E4 — episodes.** Not applicable, and worth saying why rather than
implementing it badly: their episodes are automatic groupings closed by 30
minutes of quiet, where our sessions are explicit - the user taps start and
stop. There is no grouping for us to infer. The sub-rule underneath *does*
apply and is already honoured: `ingest_segment` stores the client's
`started_at`, so a segment that sat in the outbox for an hour still describes
when it was recorded. Locked down by test.

**E5 — out-of-order merge.** Already satisfied: the transcript is assembled in
`seq` order, so a chunk that arrives second but was recorded first reads
first. Locked down by a test that uploads seq 1 before seq 0, which is what a
retried outbox actually does.

**E8 — task identity. This one was a live bug.** `task_dedupe_key` built the
title part with `core/text.normalise`, which strips punctuation. Right for
matching, wrong for identity:

| description | old key |
|---|---|
| `Transfer -50 units` | `transfer 50 units` |
| `Transfer 50 units` | `transfer 50 units` |

A refund and a charge shared one key, so one of two different pieces of work
was silently dropped - the same class of defect the code's own comment
describes having already fixed once for dates ("merging them lost one of them
silently").

`core/identity.py` implements their canonical form: Unicode width and
typography normalised, sentence punctuation and surrounding quotes collapsed,
case folded for prose but **kept for code-bearing text**, and **numeric signs,
internal punctuation and separators retained because they change meaning**.
Nothing fuzzy - equal or not equal, no threshold.

One departure is ours rather than theirs. Their rule strips zero-width
characters and the BOM wholesale while retaining "Unicode joiners"; those
overlap, since U+200D is both. We strip only the artefacts - BOM and
zero-width space - and keep U+200C and U+200D, which carry meaning in
Devanagari and in emoji sequences. **For a product whose default timezone is
Asia/Kolkata, dropping a zero-width non-joiner is dropping a letter.**

What we did *not* adopt is their "same conversation only, no cross-conversation
lookup". Ours is cross-conversation on purpose: `_same_thing_already_open`
exists because over six days of real use one interview was described five
different ways and became five tasks. Their design does not need that - their
conversations are discrete units, ours are a continuous day. Their non-fuzzy
rule governs the *exact* path, which is where it now applies.

**`CARRIED_FIELDS` is deliberately not built.** Their kept-row-lends-its-id
rule exists to stop a reprocess re-offering unchanged tasks to Todoist. We have
neither a reprocess nor an outbound task integration, so the right artefact is
a note saying where to look on the day we add one, not machinery with no
caller.

---

## The order

Ranked by (value to our base) ÷ (days), with dependencies respected. Days are
ours, not theirs — we are re-implementing against a JSON repository, not
Firestore.

### Now

| # | Item | Why first | Days |
|---|---|---|---|
| ~~1~~ | ~~**Field-weighted BM25** (B1)~~ — **done** | Fixed the real defect in `services/retrieval.py`; `rrf` left unwired for phase 1e | 1 |
| ~~2~~ | ~~**Rejection feedback loop** (A7)~~ — **done** | Closed the only missing loop in extraction | 1 |
| ~~3~~ | ~~**Memory admission gates** (A2–A4, A8)~~ — **done** | Used signals we already extracted; found a real bug where a restated need overturned a decision | 2 |
| ~~4~~ | ~~**Decision-path telemetry** (A11)~~ — **done** | Counters on `MemoryWriteResult` and in `memory.written`; text-free by construction | — |

### Next

| # | Item | Why | Days |
|---|---|---|---|
| ~~5~~ | ~~**Open-loops lifecycle** (C)~~ — **done** | Half of it we did not need; the half we did had no surface at all until now | 2 |
| ~~6~~ | ~~**Memory layers + single terminal route + lineage collapse** (A1, A6)~~ — **done** | Three retirement paths became one; search stopped returning the same fact three times | 2 |
| ~~7~~ | ~~**Silero VAD** (D1, D2)~~ — **partly done, and re-scoped** | Silero needs raw PCM nothing in the product has. The second-line gate it was meant to feed is built | 2 + blocked |
| ~~8~~ | ~~**Speaker pass** (D3–D6)~~ — **D6 done, D3–D5 blocked with item 7** | D3–D5 need speaker embeddings; D6 needed no model and held three real defects | 1 |

### Then

| # | Item | Why | Days |
|---|---|---|---|
| ~~9~~ | ~~**Knowledge graph + bounded traversal + entity pages** (A5)~~ — **done** | Needed no new identity scheme: `Memory.key` was already a node name. Fixed a racy test it exposed | 1 |
| ~~10~~ | ~~**Storage contracts** (E3, E4, E5, E8)~~ — **done** | One live bug (the identity key dropped numeric signs); the other three were already satisfied and are now locked down | 1 |
| ~~11~~ | ~~**Index-as-projection + tombstone-before-cleanup** (A9, A10)~~ — **done** | Not theoretical after all: item 9's graph had the exact hazard, and search returned terminally retired facts | 1 |
| ~~12~~ | ~~**Per-user key derivation + derived-blob shape** (E1, E2)~~ — **done** | Applied to audio, which is the data that is actually per-user. E2 was already our posture | 1 |

**Progress.** Items 1-6 are built; items 7 and 8 are partly built and partly
blocked on the same prerequisite. Item 8:
`OwnerEvidence.USER_ASSIGNED` and `is_authoritative` in
`services/attribution.py`, the authority fixes and
`attribution_quality` in `services/tasks.py`, `LabelEvidence` / `LabelMeans` /
`AttributionQuality` in `models/people.py`, `record_label` in
`services/people.py`, `GET /v1/tasks/attribution`,
`backend/tests/test_attribution_authority.py` (new, 16 cases).

Items 1-6 are built; item 7 is partly built and partly blocked
on a prerequisite named below. Item 7:
`backend/app/services/transcription/gate.py` (new), `SegmentStatus.SKIPPED`
and the acoustic fields on `Segment`, skip reporting in
`services/integrity.py`, the gate call in `services/pipeline.py`,
`speechMs` in `CaptureService.kt` and through the mobile outbox,
`backend/tests/test_transcription_gate.py` (new) with receipt and ingest
tests, 19 cases.

Items 1-6: Item 6:
`backend/app/core/lineage.py` (new), `MemoryLayer` / `AdjudicationResult` and
the layer fields in `models/memory.py`, `_retire` / `_promote` / `adjudicate` /
`current_version` in `services/memory.py`, `POST /v1/memory/adjudicate`,
`backend/tests/test_lineage.py` and `backend/tests/test_memory_layers.py`
(both new, 33 cases).

Items 1-5: Item 5:
`backend/app/models/review.py` and `backend/app/services/review.py` (both new),
routes on `backend/app/api/v1/tasks.py`, wiring in `container.py`, `deps.py`
and `services/sessions.py`, `backend/tests/test_loop_review.py` (new, 37 cases).

Items 1-4: Items 3 and 4:
`backend/app/models/memory.py` (`MemoryBasis`, `subject`, `owner_evidence`, the
three counters), `backend/app/services/memory.py` (`BASIS_BY_ACT`, `_may_close`,
owner resolution, merge rules), `backend/app/models/dto.py`,
`backend/tests/test_memory_admission.py` (new, 22 cases).

Item 2:
`backend/app/services/rejections.py` (new), `backend/app/models/memory.py`
(`Rejection`), `backend/app/services/memory.py`, `backend/app/services/analysis.py`,
`backend/app/services/llm/prompts.py` (`REJECTED_BLOCK`),
`backend/app/models/dto.py`, `backend/app/api/v1/memory.py`,
`backend/app/api/deps.py`, `backend/app/container.py`,
`backend/tests/test_rejections.py` (new, 20 cases), `backend/tests/test_api_memory.py`.

Item 1: `backend/app/core/ranking.py` (new),
`backend/app/services/retrieval.py` (rewritten around it),
`backend/app/models/ask.py`, `backend/tests/test_ranking.py` (new, 22 cases),
`backend/tests/test_ask.py`. 1,071 tests pass, the question eval set included.
Attribution is in `NOTICE`.

Everything in §B2–B5 and §E6 is documentation, not code: one pass over
`ARCHITECTURE.md` and the retrieval/storage docstrings, folded into whichever
item touches that file.

**Total: roughly five to six weeks** — close to the ROADMAP's own estimate for
reaching the demo, but spent on hardening the thing we already have rather than
on breadth. Items 1–4 are a single week and change the product's accuracy
immediately.
