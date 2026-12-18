# Stages: becoming something you would not go without

Agreed 2026-12-17. [ROADMAP.md](ROADMAP.md) is the engineering order; this is
the product order, and it decides what to build next.

## The aim

**"I can't imagine going back to life without it."** Indispensable, not
addictive. Phones are kept because of the jobs they do, not because of the
tricks that get them opened. The risk for a wearable is the drawer, not
overuse.

**The promise:** never forget, never drop a promise, and the boring half of
the work is done for you. Not "you don't have to think": memory and admin are
worth handing over, judgement is not.

## Stage 1: a win on the first day

- [ ] Straight after a talk, show what it caught and offer the next step
- [ ] Morning brief on the phone. Built without Firebase: the server keeps what
      it could not push and the phone asks for it, about every 15 minutes with
      the app closed. A test notice arrived on
      the phone, app open and closed (2026-12-17); the morning one is unseen
- [x] "Close the day", in the evening. Set by the phone itself at 21:00, only
      on days with talks, so it needs no push service
- [x] Feedback on every answer and draft, turned into preferences it follows

## Stage 2: it does the boring half

- [x] After each talk, a drafted follow-up to the person, sent through the
      phone's share sheet once approved
- [x] Chasing: "Priya said she'd send the invoice, 5 days ago. Nudge her?" One
      draft per late promise, once ever, at most two a day, before the brief
- [ ] Approving does it: an alarm in the clock app, an entry in the phone's
      calendar. Built 2026-12-17, not yet tried on a real phone
- [ ] WhatsApp or the mail app opened with the message written. Built the same
      day, same caveat. The user still picks the person and presses send:
      sending for them needs the WhatsApp Business API, or a decision not to

**Measured by:** actions approved per person per week. That number is "half
the work done for you".

## Stage 3: it speaks at the right moment

- [ ] Before a meeting, in the ear: what is open with this person
- [ ] A live spoken conversation with your own memory (Ask, then Start talking).
      Built 2026-12-17 on Gemini Live, not yet tried on a real phone. It
      searches, reads tasks and can only put a reminder in Approvals. The
      always-on recording pauses meanwhile, so its voice is never remembered
- [ ] The morning brief spoken, and the day closed by talking it through

## Stage 4: the device, and other people

- [ ] A wearable that lasts all day and is comfortable enough to forget
- [ ] Summaries sent to the others who were there
- [ ] Shared spaces for families and teams

## What we measure

| Number | Why |
|---|---|
| Days worn per week | If it is not worn, nothing else happens |
| Retention at 1, 7 and 30 days | Whether the first day worked |
| Recalls and actions approved per week | Whether it is doing a job |
| "Very disappointed" if it were gone | 40% is the usual bar |

## Lines we do not cross

Each would lift usage for a while and then end the product:

- fake urgency in notifications;
- streaks and guilt;
- holding anyone's data hostage: the export stays complete;
- acting without approval;
- quietly steering what people decide.

## Later, on evidence

Learning which suggestion to show, and when (contextual bandits), once there
are a few weeks of real feedback. A small model tuned on one person's accepted
and rejected drafts, after about six months of them. Neither before the data
exists.
