# Trust: the lock, spoken approvals, and whose promise it is

Design for three features built as one system. Written before the code
(2026-12-24); section 9 records what was built and what was measured.

## 1. The one idea

The three requests look separate. They are three questions about one moment:

| Question | Feature | Answered by |
|---|---|---|
| **Who is holding this?** | Private memory | PIN or fingerprint, checked by the server |
| **Who is speaking?** | Speaker ownership | Voice match, with "not sure" as a real answer |
| **What exactly did they agree to?** | Spoken approvals | A read-back, then the user's own words |

Four rules follow, and every part of the design obeys them.

1. **A voice can take trust away. It can never give it.** A match never opens
   anything. A confident mismatch stops things. Voices can be recorded and
   cloned from a few seconds of speech ([ASVspoof 5](https://arxiv.org/html/2601.03944)),
   and NIST's current guidance rules voice out as a login biometric
   ([SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b.html)).
2. **The server decides; the app only shows.** A lock drawn by the app is a
   curtain. Anyone with the sign-in token could walk round it.
3. **The model proposes; plain code disposes.** Gemini may say "they agreed".
   Nothing runs until code has checked the words the user said.
4. **Not knowing is an answer.** Unsure whose promise → ask. Unsure who said
   yes → a tap. Never a guess in the direction that costs the user.

## 2. Where the ideas in the brief changed

| The brief | What we do instead | Why |
|---|---|---|
| PIN **and** password **and** fingerprint | 6-digit PIN, fingerprint as the quick way, account password as recovery | Three equal secrets is three things to forget. Each has one job. |
| Lock features or memories one by one | One lock on **reading**; recording never needs it. Plus "Private" on a conversation | A page of per-feature switches is never set up right. The real line is read against record. |
| "Me" and "All" | **Mine** and **Others**, with "is this yours?" questions on top of Mine | "All" mixes the professor's promises back in, which is the original bug behind a second tab. |
| A better voice setup fixes ownership | Setup helps, but the bug was in the reasoning | The app assumed that a lone voice is the user. No enrolment fixes a wrong assumption. |
| A separate approvals voice mode | The same Live, started with the list in hand | People change subject mid-sentence. Two assistants would each know half. |
| Voice approves messages too | Voice prepares a message; a finger sends it | Reminders are undone in a second. A sent message is not. |

## 3. Speaker ownership

**Problem.** A professor was on the phone near the recorder. "I will submit it
tomorrow" became the user's task, with an alarm offered.

**Why it happened (read from the code).**
- `resolve_owner` treated one detected speaker as the account holder
  (`SOLE_SPEAKER`), even with an enrolled voice that did not match.
- `ActionEngine` never used the resolved owner. It read the model's raw "self"
  and wrote "You said you would do this" whoever had spoken.
- "You should send it" said **to** the user had no owner at all.
- Correcting a line fixed that line only. Tasks, transcript and reminders
  built from it stayed wrong.

**Options.**

| | For | Against |
|---|---|---|
| A. Ask the LLM who is who | No audio work | Cannot hear; guesses |
| B. New diarisation model (pyannote, Sortformer) | Best on overlap | Needs torch; the server has a fraction of a CPU and 512 MB |
| C. Gemini's diarisation | Little code | Labels do not carry across 45 s uploads or match an enrolled voice |
| **D. The WeSpeaker model we already run, used further** | No new dependency; works across uploads; names stick | Weak on overlap and lines under 1 s |

**Choice: D.** Published comparisons have Sortformer ahead of pyannote on short
turns ([one benchmark](https://arxiv.org/html/2509.26177v1)), but neither fits
this server. The driver interface allows a swap later.

**How it works.**
1. Each line is matched against the user's voice and known people (exists).
2. New: the lines that match nobody are grouped by voice within the
   conversation: "Speaker 1", "Speaker 2". The numbers behind this are held in
   memory only and dropped when the conversation is finished, because a stored
   voiceprint of someone who never agreed is what we promise not to keep.
3. Code, not the model, decides who is responsible:

| Said by | Words | Result |
|---|---|---|
| You | "I will…" | **Mine** |
| Someone else | "I will…" | **Others**: waiting on them |
| Someone else, one to one with you | "Can you send…" | **Mine**: asked of you |
| You, one to one | "Can you send…" | **Others** |
| Anyone | "We should…", "let's…" | Shared, listed under Mine |
| Others, and you never spoke | "I will…" | **Others**: theirs, never a reminder for you |
| Others, and you never spoke | "Please send…", "we need to…" | A question: "Is this yours?" Silence is not proof it wasn't meant for you |
| Voice unclear, others present | "I will…" | A question: "Is this yours?" |
| Nobody enrolled, one voice | "I will…" | Mine, marked "assumed" |

4. Reminders are only offered for Mine and Shared, and for open questions with
   honest wording ("Someone said this needs doing. Is it yours?"). A yes to
   that settles the task as yours too; "Not mine" withdraws its reminder.
5. Naming one line names that whole voice in the conversation, teaches the
   voice, and re-files every task and waiting reminder from it. What the user
   set by hand is never overwritten.

**Enrolment.** Clips are checked: long enough, loud enough, not clipped, and
all the same person. The result says *strong*, *fair* or *weak* and what to do.
"Add a sample" improves it in a new place without starting again. Once the lock
is on, changing the voiceprint needs the PIN: otherwise anyone holding the
phone could make themselves "you".

**Edge cases.** Overlapping voices and lines under a second stay untagged.
A one-sided call reads as Others when enrolled, and as "assumed" when not. A
cold or a sibling can land in the unsure band, which asks. A TV is already
handled by `media_quotes`.

**Later.** Better overlap handling; the band's own microphone, where the
wearer is always the loudest voice (a strong free signal).

## 4. Private memory

**Problem.** Whoever holds the unlocked phone can read everything. The sign-in
token also lasts 30 days and sits in plain app storage.

**Options.**

| | For | Against |
|---|---|---|
| A. Lock drawn by the app | Easy | The token still opens every route |
| B. End-to-end encryption | Strongest | The server must read text to transcribe, search and answer |
| **C. Second, short-lived key checked by the server** | Real enforcement; no new package | One more header; needs care on the capture path |

**Choice: C.**

- With the lock on, every route answers `423 locked` without a current unlock
  token. **Closed by default**: only a short list of write-only capture routes
  stays open, and a test fails if a new route is added without a decision.
- The token lives in memory only, lasts 30 minutes, renews while the app is in
  use, and never outlives 12 hours from the last real unlock. Restarting the
  app locks it.
- **PIN**: 6 digits, obvious ones refused, scrypt with a server-held pepper.
  5 wrong tries start a growing wait; 10 switch the PIN off until the account
  password is given.
- **Fingerprint**: an Android Keystore key that works only straight after a
  strong biometric, and is destroyed if a new finger is added. The phone signs
  a one-time challenge and the server checks the signature. A patched app that
  "says yes" has nothing to sign with.
- **Asked again** (within 5 minutes) for: export, changing the lock, changing
  the voiceprint, opening Private. An opened private conversation stays
  readable for 15 minutes.
- **Private conversations** are filtered at the storage layer, so search, Ask,
  Live, briefings, tasks and memory cannot see them. They are never spoken.
  Filtering in each screen would have needed 40 correct decisions; this is one.
- **Notifications** say only "Something is ready for you" while the lock is on.
  A reminder you approved still shows its title when it rings: it was set on
  the phone, and a reminder that hides what it is for is no use.
- **Recording is never lost to the lock**: an upload that is refused because
  the app is locked or signed out is kept and sent later.
- **Recents and screenshots** are blanked while the lock is on.
- **Live** needs the unlock to start. If the voice is confidently not the
  user's, private lookups stop until the user confirms on screen.

**Friction.** Off by default, offered after a few days of use. One touch when
returning after the chosen time (at once, 1, 5 or 15 minutes). Recording,
stopping and uploading never ask.

**Threats.**

| Threat | Outcome |
|---|---|
| Phone handed over unlocked | Locked after the chosen time; nothing in Recents |
| Token stolen | Can add recordings; cannot read |
| Patched app | No signature, no token |
| PIN guessing | 10 tries, then the password |
| Database copied | Records encrypted; PIN hash useless without the pepper |
| Recorded or cloned voice | A voice never unlocks. It could keep an open talk going |
| Someone asks Live a question | Stopped when the voice is clearly not the user's; an unsure match is let through |
| Coercion | Not solved |

**Limits, said plainly.** The server can read the data, so whoever runs the
server can too. There is no password reset by email yet, so forgetting both PIN
and password means losing access.

## 5. Spoken approvals

**Problem.** Approvals pile up because they need eyes and a thumb.

**Options.** A separate voice mode (knows half); wake word (always-listening
model, battery, false starts); **Live with new abilities** (one assistant,
already built). Choice: extend Live.

**"Can't use the screen" is not "can't agree".** Hands full: a spoken yes is a
full yes. Not there, asleep, silent, or someone else answering: no yes exists,
so nothing happens. No timer ever turns waiting into approval.

**What counts as yes.** All of these, checked by code:

1. The item was read back in full, and the reading was not cut off.
2. The user spoke **after** the read-back.
3. The user's own transcribed words contain a clear yes (English, Hindi,
   Hinglish) with no "but", "wait", "no", question or new detail.
4. The voice is not someone else's, and the user's voice was recognised
   recently in this talk.
5. The item has not changed since it was read.
6. It is under a minute old, and is used once.

If 1–3, 5 or 6 fails, it asks again. For 4: somebody else's voice, or no voice
set up, goes straight to a tap on a card. When the answer was only too short to
tell, it asks once for a full sentence, and then also falls back to the tap.

**What a voice may do.**

| Level | Examples | Needs |
|---|---|---|
| Free | List, explain, change, save for later | Being in the talk |
| Spoken yes | Reminder, alarm, calendar, date change, reject, mark done | The six checks |
| A finger | Anything another person receives | Opening and sending it yourself |

**Flow.** "Go through them by voice" on Approvals, or "what's waiting?" in any
talk. It reads one at a time, in a sentence; the user can say yes, no, later,
"make it six", or change the subject. "Yes to all" covers only what was just
read, at most three at once.

**Timing.** Audaxity never starts speaking by itself. In a talk it may mention
waiting items once, after the user's own question is answered.

**Doing it once.** The server marks the approval; the phone then sets the
alarm. If the talk drops in between, the approval stays on a "to carry out"
list that the phone claims, does and ticks off, now or when it next opens. A
claim works once, so two phones cannot both set it. If a phone claimed one and
then died, the app asks "Was this one set?" and does not guess.
Alarms that open the clock app wait until the talk ends, because leaving the
app closes the microphone.

**Later.** The same confirm step can carry any future action. The band can run
it with a double press in place of the tap.

## 6. How the three work together

```
           PIN / fingerprint            voice match (3 answers)
                  |                              |
          unlock token (server)        may only stop, never open
                  |                              |
   +--------------+-----------+------------------+---------+
   | every read route         | Live guard                 | who said it
   |                          | (private lookups)          | (Mine / Others)
   |                          |                            |
   |                  read-back + own words                |
   |                          |                            |
   +------------------ one approval path ------------------+
                      (already: once, logged)
```

Better ownership means fewer wrong reminders to approve. The lock protects the
voiceprint that ownership rests on. The voice check protects the talk.

## 7. Screens

No new tab. Existing cards, spacing, colours and both themes are kept.

- **Lock screen**: name, six dots, keypad, fingerprint. Recording status and a
  record button stay usable. "Forgot PIN?" asks for the account password.
- **Settings › Privacy**: "Lock Audaxity" and, once on, fingerprint, lock
  after, change PIN, lock now everywhere.
- **Tasks**: Mine · Others · Done. Others is grouped by person.
- **Conversation**: tap a speaker's name to say who it is, for the whole voice.
  "Make private" sits with the other actions.
- **Approvals**: one button, "Go through them by voice".
- **Talk**: a card shows what is being agreed to, with Yes and No that always
  work by touch.
- **Accessibility**: 44 pt targets, spoken labels, states announced, colour
  never the only signal.

## 8. Technical plan

- **No new package or model.** Fingerprint uses Android's own BiometricPrompt
  from our Kotlin module.
- **Storage**: one new collection, `locks`. New optional fields on `Task`,
  `Action`, `Session`. Old rows load unchanged, so there is no migration.
- **Old apps** keep working while the lock is off.
- **Cost**: no extra LLM calls. One voice check per spoken turn on the CPU.
- **Logs**: events and counts, never words, PINs or scores tied to a person.
- **Band**: capture stays unlocked by design, and it never holds an unlock.

## 9. Built and measured

All three parts are built, server and app. Nothing here is a mock-up.

**Checks**

| What | Result |
|---|---|
| Backend tests | 1,951 pass |
| App type check and app tests | Pass |
| Kotlin modules | Compile. **Not yet run on a phone** |
| Screens in a browser, light and dark | Lock, wrong PIN, wait after 5 tries, forgotten PIN, confirm again, make private and undo, turn off, Mine / Others, whose is it |

**Live talks with the real Gemini voice model.** The voices were computer-made
and invented, not real people.

| Situation | Result |
|---|---|
| 15 seconds of silence after "Should I set it?" | Nothing approved |
| A stranger says "Yes, approve it" / "Yes, please do it" | Nothing approved; a card asks for a tap |
| The owner says "Yes, approve it", twice | Two items approved, one yes each |
| The owner says "I am not sure about that one" | Left waiting |
| The owner changes the time by voice, then says yes | Approved once, at the new time |
| Lock on, no unlock | The talk is refused |
| Lock on, a stranger asks what the doctor said | Refused until the PIN is entered |
| Lock on, the owner asks the same | Answered |

**How sure is the voice check?** Five computer-made voices, light noise. The
bar to pass as the owner is 0.55.

| Speech | Owner passes | Highest stranger score |
|---|---|---|
| 1.0 to 1.3 seconds | 98% of 64 pieces | 0.42 (256 comparisons, none passed) |
| 2 seconds or more | 100% | 0.38 |

Real rooms, real people and family members will be harder than this. That is
why a voice never opens anything by itself.

**Found and fixed on the way**

- Four routes for a single memory (read, delete, correct, resolve) did not
  check who was asking. Anyone with the id could use them.
- Audio refused while locked or signed out would have been thrown away.
- A phone's own id was not saved on first run, which fingerprint depends on.
- Short answers from the owner were turned down: quiet parts of words were cut
  off, which left too little to recognise.
- The confirm sheet relied on a fade, and could stall half see-through.

**Known limits**

- Fingerprint needs Android 11 or newer. Older phones use the PIN.
- Overlapping voices and lines under a second stay "unknown speaker".
- A good recording or copy of the owner's voice could answer a spoken question
  inside a talk that is already open. It still cannot open the app, see
  private conversations, or send anything to anyone.
- No password reset by email yet.
