# Chat over your own memory: the architecture

Written 2026-11-26, answering: should retrieval be RAG, an LLM, or both?

Short answer: **both, with a strict division of labour, and the LLM is
never allowed to remember anything.**

---

## Why naive RAG is the wrong default here

It is the obvious choice and it is wrong for this product specifically.

**Vector search returns "similar", not "true".** For a memory product the
characteristic failure — a plausible conversation that is not the one you
are thinking of — is not a bad result, it is the product failing at its
only job. Someone checking what they promised cannot use an answer that is
*probably* about the right meeting.

**The corpus is one person's life, which is tiny.** Embeddings earn their
keep at scale and across vocabulary drift. Over a few thousand sentences
they add an index to keep in sync, latency, and opacity, for recall the
keyword scorer already gets. `services/retrieval.py` says this plainly and
it is still right.

**Most memory questions are not semantic. They are structured.** "What did
Pulkit say at the office on Friday" is a filter over
person × time × place × act, and the deterministic parser already resolves
all four — for free, in code that can be unit-tested, with an eval that
runs in pytest without touching a model. Throwing that at a vector index
makes a solved problem probabilistic.

---

## The psychology, because it decides the design

**Human recall is cue-based reconstruction, not search.** Nobody queries
their memory. They narrow it: *"that meeting… with Pulkit… last week…
about the pitch."* Each phrase is a cue that constrains the search space.
A chat that mirrors this — progressive narrowing, with the constraints
visible — matches the machinery people actually have. A search box that
returns ten ranked results does not, which is why one-shot search feels
like work and conversation does not.

This is also why **clarification is a feature, not an error**. When a
friend says "which Friday?", they are helping you remember. The existing
CLARIFY branch is doing the psychologically correct thing and should
survive into chat unchanged.

**The real enemy is source-monitoring failure.** Human memory errors are
mostly not lost content; they are lost *provenance* — you remember the
fact and not where it came from, then fill the gap with something
confident. This is precisely what a language model does, and it is why a
memory product must bind content to source at every step. Retrieval
returns evidence with provenance; the model may compose from it and may
never recall. Citations are verified afterwards because a model that
invents a source number is making exactly the human error we are trying
to protect the user from.

**A chat has one new danger the one-shot version did not.** In
conversation people assume shared context — linguists call it common
ground — and stop restating it. If turn 4 silently still filters to
Pulkit and last week, the user reads the answer as being about
*everything*. That is the system confabulating scope on the user's behalf.

So the central rule of this design: **inherited context must be visible
and revocable on every turn.**

---

## The architecture

```
turn text + thread state
      │
      ▼
  parse()                    deterministic: person, time, place, act
      │                      no model, no cost, unit-tested
      ▼
  merge with thread          unspecified dimensions INHERIT
      │                      specified dimensions OVERRIDE
      ▼
  answer()                   filter utterances -> evidence with provenance
      │
      ├── nothing found ───►  say so. Never call the model.
      │
      ▼
  compose (LLM)              writes prose from the supplied evidence only
      │
      ▼
  verify citations           any source number out of range is dropped
      │
      ▼
  reply + active filters     what carried over, shown as removable chips
```

### The division of labour

| Job | Who | Why |
|---|---|---|
| person / time / place / act | code | exact, free, testable |
| ranking within the filter | keyword scorer | debuggable, no index |
| re-ranking (later) | embeddings | *inside* the filtered set only |
| resolving "he", "that", "then" | thread state, then model | state first; the model only when state cannot |
| writing the answer | model | it is good at prose and nothing else here |
| deciding what is true | **nobody but the evidence** | |

### Where embeddings do belong

As a **re-ranker inside the candidate set the filters already chose** —
never as the primary index. That keeps the guarantee that an answer can
only come from conversations matching the structured filter, while fixing
the one thing keywords genuinely miss: "pitch" not matching "investor
deck". That is phase F, and it is a ranking improvement, not an
architecture.

---

## Follow-ups are a delta, not a question

The insight that makes this cheap: `ResolvedQuestion` is already a
complete description of a search — people, a time range, a place, acts, a
text filter. A follow-up does not need a new parser. It needs the same
parser plus a merge:

```
"what did Pulkit commit to last week"   people=[Pulkit] time=last week acts=[commitment]
"what about Manav"                      people=[Manav]  time=last week acts=[commitment]
                                                        └── inherited ──┘
"and this week"                         people=[Manav]  time=this week  acts=[commitment]
"anything at the office"                people=[Manav]  time=this week  acts=[commitment] place=office
```

Each turn overrides what it mentions and inherits what it does not. That
is both how conversation works and how the data model already looks, so
the whole conversational layer is one merge function over a structure that
exists.

It also solves the open question left over from phase D: "that day" could
not resolve because nothing carried the previous answer's time range.
Now something does.

---

## What the UI has to do

**Show the filter, every turn.** A row of chips — `Manav` `this week`
`commitments` — each removable. This is not decoration; it is the only
defence against the scope confabulation described above. The user must be
able to see that they are still inside last week, and get out in one tap.

**Keep the evidence one tap away.** The composed sentence is a
convenience; the sentences actually said are the product. Every claim
keeps its citation.

**Never pretend.** When the filter matches nothing, say so and show the
filter that found nothing — which is usually the explanation.

---

## What this deliberately is not

**Not a general assistant.** It answers from recordings. Asked something
it has no evidence for, it says so rather than reasoning from world
knowledge, because a memory you cannot trust is worse than no memory.

**Not infinite context.** Threads carry the resolved filter, not a growing
transcript of the conversation. Sending the whole history to a model each
turn would be slower, more expensive, and would reintroduce the
source-monitoring failure the filter exists to prevent.
