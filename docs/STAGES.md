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
- [ ] It knows whose words are whose: three lines read aloud in the welcome,
      skippable. Taught on a real phone 2026-12-31, after a fault that had kept
      every phone's recordings from being sent. Marking a real talk by voice is
      not yet seen
- [ ] It learns the person: decisions and why, likes, dislikes, habits, wants,
      worries and moods, or they tell it themselves. What is kept and for how
      long is in `WHAT_TO_REMEMBER.md`. Built and tried on made-up talks
      2026-12-31; not yet on real ones

## Stage 2: it does the boring half

- [x] After each talk, a drafted follow-up to the person, sent through the
      phone's share sheet once approved
- [x] Chasing: "Priya said she'd send the invoice, 5 days ago. Nudge her?" One
      draft per late promise, once ever, at most two a day, before the brief
- [x] Approving does it: an alarm in the clock app, an entry in the phone's
      calendar. Tried on a real phone 2026-12-31: the alarm rang on the minute
- [x] The plan: a day-by-day page in Tasks with the phone's calendar, timed tasks
      and the gaps between them. Tasks can be added by hand, with a length, and a
      reminder that overlaps something says so before it is approved and offers
      other times for either one. It warns and never refuses. "Am I free
      Thursday at 4?" is answered aloud and in Ask, a new plan that lands on an
      old one is said right after the talk, and it can draft the message asking
      the other person to move. The calendar is read on the phone: only free or
      taken hours are sent, to answer aloud, never what an entry is called.
      Built and tried on a real phone 2026-12-31. Its edit page can remove a
      thing, and a reminder set in Live opens and can be removed too. Still
      missing: changing the time of one set in Live
- [ ] WhatsApp or the mail app opened with the message written. Tried
      2026-12-31: WhatsApp opens on its list of people and the phone offers its
      mail apps; the words arriving in either were not checked. The user still
      picks the person and presses send:
      sending for them needs the WhatsApp Business API, or a decision not to

**Measured by:** actions approved per person per week. That number is "half
the work done for you".

## Stage 3: it speaks at the right moment

- [ ] Before a meeting, in the ear: what is open with this person
- [x] A live spoken conversation with your own memory (Ask, then Start talking).
      Built 2026-12-17 on Gemini Live; tried on a real phone 2026-12-31, when a
      reminder agreed aloud set its alarm and calendar entry. It searches, reads
      tasks, and sets nothing without a yes. The
      always-on recording pauses meanwhile, so its voice is never remembered
- [ ] The morning brief spoken, and the day closed by talking it through

## Stage 4: the device, and other people

- [ ] A wearable that lasts all day and is comfortable enough to forget
- [ ] Summaries sent to the others who were there
- [ ] Shared spaces for families and teams

## Next steps (agreed 2026-12-22)

The basics come before more integrations: people depend on an app that never
misses. Twenty real people using it daily for two weeks decide which segment
to build for, not guesses.

### Now: make it unbreakable (finish Stage 1)

- [x] Every AI call logged with its tokens, audio seconds and estimated cost,
      totalled per day in the `usage_days` collection (readable by SQL) and
      the server log (`ai.usage`). Built 2026-12-22
- [x] A recording whose summary failed is retried by the server on its own,
      hourly, up to 4 times within 3 days; the app says so. Built 2026-12-22
- [ ] Google (Gmail and Calendar) switched on in production: an OAuth client in
      Google Cloud, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and
      `GOOGLE_REDIRECT_URI` set on Render
- [ ] Phone calls: import a call recording (or any audio file) from the phone,
      transcribed and summarised like a recording. Built 2026-12-22 (Share →
      Audaxity, or Conversations → Add a phone call recording); not yet tried
      on a real phone. Every call, without sharing: the phone's own dialer
      records (Android allows no other app to), and Audaxity imports each new
      recording from the phone's call-recording folders while it is open
      (Settings → Phone calls). Built 2026-12-22, not yet tried on a phone.
      Google's Phone app may keep recordings inside itself; check with a test
      call
- [x] Approvals tried on a real phone: alarm, calendar entry, WhatsApp opened
      (2026-12-31; what it found is below)
- [x] Review the speech gate: about a quarter of one long lecture was skipped.
      The server's minimum went from 10 s to 3 s of sound; the phone only drops
      pieces quieter than -33 dBFS, which a lecture never was (2026-12-22)
- [x] Retention at 1, 7 and 30 days (`activity_days`), and the "very
      disappointed" question after 5 days of use (`survey_answers`). Built
      2026-12-22
- [ ] First-day win in onboarding: one talk, then its summary, tasks and a
      drafted follow-up within minutes; a clear "recording" indicator. Built
      2026-12-22: Home says what a talk caught and offers its follow-up; a REC
      mark on the Home tab from every tab. The welcome tour asks for location
      and ends on "Record your first talk"; Home suggests one until there is one
- [x] Acting on a conversation, not only reading it. Built 2026-12-23: its
      reminders can be ticked, starred, dated, removed or put in the phone's
      calendar in place; the suggested questions fit the talk (a person, a
      decision, a lecture); drafts open in WhatsApp or email; a talk with notes
      but nothing to approve says when it is ready
- [x] Keep the free server awake: it sleeps after 15 idle minutes and takes
      about a minute to wake. Since 2026-12-24 the Supabase database itself
      asks `/v1/health` every 10 minutes (pg_cron job `keep-api-awake`; stop it
      with `select cron.unschedule('keep-api-awake')`). One service awake all
      month uses 744 of Render's 750 free hours, so no second free service can
      run beside it

### Next 1-2 months: one segment, deep

Salespeople and small-business owners first: clearest pain, will pay, and
their work is calls and WhatsApp.

- [ ] Call import made effortless (watch the call-recorder folder)
- [ ] CRM: Zoho CRM or HubSpot notes and next steps written for them
- [ ] WhatsApp Business API for reminders and briefs
- [ ] A timeline per client, and a brief before each call
- [ ] Cheap side bet: student revision mode (flashcards and a quiz from notes)

### After that

- [ ] Hindi-first voice use, and a simple big-text mode with a caregiver view
- [ ] Laptop meetings recorded from the desktop, headphones included (NeoSapien
      has this). After phone calls, which our first users make far more of
- [ ] Meet / Zoom / Teams import, Slack and Notion export, Outlook
- [ ] Task apps (Google Tasks, Todoist), Contacts matching, Health Connect
- [ ] Home-screen widget, quick tile, share sheet "save to Audaxity"
- [ ] Family and team spaces, then the wearable (Stage 4)

## What real use taught us (22 and 23 December 2026)

Seven recordings made eleven tasks; two were right. Examples given while
showing the app, "suggest some cafe" and "I could make one" had all become
tasks. Fixed with prompt rules 17 and 18, a code check that holds whichever
model answers (`services/meant.py`), two more Gemini models ahead of Groq, and
recovery of summaries that a server restart cut off. Four eval cases keep it
fixed: `showing_the_app`, `idle_chat`, `could_and_should`, `alarm_request`.

### On a real phone, 31 December 2026

An Oppo on Android 16. What broke there and nowhere else, all fixed the same day:

- its battery saver could hold a reminder back for up to an hour, so reminders
  are now set the way alarms are. One set before that keeps the loose timing;
- Live asked twice about one reminder and left a second copy waiting, which
  then asked "AM or PM?" about an hour already settled aloud;
- asking to move a meeting left another message beside it saying "see you then";
- a notice gave the day as "2027-01-01 at 11:15";
- removing a task left its reminder and calendar entry behind, to ring anyway.

Not yet tried: a phone call's recording coming in, and the morning brief.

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
- streaks and guilt (the profile shows days and totals, and never a run of
  days that can be broken);
- holding anyone's data hostage: the export stays complete;
- acting without approval;
- quietly steering what people decide.

## Later, on evidence

Learning which suggestion to show, and when (contextual bandits), once there
are a few weeks of real feedback. A small model tuned on one person's accepted
and rejected drafts, after about six months of them. Neither before the data
exists.
