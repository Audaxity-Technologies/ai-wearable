"""Who the person is, every line traceable to a moment.

Two refreshes, run nightly after consolidation (and on demand):

1. **Routines** are re-mined from every conversation's time, place and
   people (`services/routines.py`): arithmetic, no model, always current.
2. **Profile lines** are written by the model, from labelled sources only:
   - `x` experiences: decisions, outcomes, lessons (how they decide);
   - `r` routines;
   - `p` the people they talk with most, with counts;
   - `L` lines where someone states a preference, value or relationship
     ("I never...", "my cofounder...", "मुझे ... पसंद");
   - `P` the profile as it stands, so it updates rather than restarts;
   - and every line the person removed, which must never be written again.

## What verification does after the model answers

- A line must cite at least one source shown; others are dropped.
- A line quoting the person must cite an `L` line, and the quote is that
  line, copied from the index.
- A figure in the line that none of its sources contains drops the line.
- A line too like one the person removed is dropped (Omi's rule: removed
  facts never return). Too like a current line, it adds evidence to it.
- `support` counts the distinct conversations behind a line. One is
  "tentative": a single remark is not yet who someone is.
- At most `MAX_LINES` lines are kept, best supported first: Omi caps its
  profile, because a profile nobody can read is not one.

Nothing new since the last night - no new experience, routine change,
candidate line or removal - means no model call.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import LLMError
from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object
from app.core.time_utils import utc_now
from app.models.domain import ParticipationRole, Session
from app.models.experiences import Evidence, Experience
from app.models.memory import MemoryBasis
from app.models.people import Person
from app.models.profile import (
    ProfileLine,
    ProfileSection,
    ProfileState,
    Routine,
    RoutineStatus,
)
from app.models.utterances import Utterance
from app.repositories.base import Repository
from app.services.experiences import numbers_check
from app.services.llm.base import LLMDriver
from app.services.routines import Occurrence, mine_routines

logger = get_logger(__name__)

MAX_LINES = 40
MAX_CANDIDATE_LINES = 60
TOP_PEOPLE = 8
TITLES_PER_PERSON = 6
#: Word overlap at which a new line is the same as an old one.
SAME_AS_REMOVED = 0.5
SAME_AS_CURRENT = 0.6
#: Word overlap at which a line says the same as a rule the person stated.
COVERS_RULE = 0.3
#: Waits between attempts when the model fails in a way worth retrying.
RETRY_WAITS = (2.0, 8.0)

_STATEMENT = re.compile(
    r"""
    \bI\s+(always|never|usually|prefer|like|love|hate|enjoy|believe|value|
           can'?t\s+stand|don'?t\s+(like|want|need|do)|try\s+to|tend\s+to|refuse)\b
  | \bI'?m\s+(not\s+)?(a|an|the)\s+\w+(\s+\w+)?\s+person\b
  | \bmy\s+(rule|way|style|habit|principle)\b
  | \bfor\s+me\b
  | \blesson\b | \bI\s+learn(ed|t)\b
  | \bmy\s+(co-?founder|mother|mom|maa|father|dad|papa|wife|husband|brother|
            sister|friend|best\s+friend|boss|manager|partner|son|daughter)\b
    # Hinglish
  | \bmujhe\b.*\b(pasand|accha\s+lagta|nahi\s+pasand)\b
  | \b(main|mai)\s+hamesha\b | \bkabhi\s+nahi\b
    """,
    re.IGNORECASE | re.VERBOSE,
)
_STATEMENT_DEVANAGARI = re.compile(r"पसंद|हमेशा|कभी नहीं|मेरा नियम")
#: A rule or lesson, as people say them: the lines that must never be lost.
_SAID_RULE = re.compile(
    r"\b(never|always|lesson|learn(ed|t)|my rule|don'?t\s+\w+\s+to|kabhi nahi|hamesha)\b"
    r"|कभी नहीं|हमेशा|सबक",
    re.IGNORECASE,
)
_SPEAKER = re.compile(r"^\s*([A-Z][\w.]*(?:\s[A-Z][\w.]*)?):\s")
#: Small numbers said as words. "Never a hundred percent upfront" written
#: as "never 100% upfront" is the same figure, and dropping the person's
#: main lesson over it was measured on the bench.
_SPOKEN = {
    w: str(n) for n, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
} | {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
     "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000",
     "half": "50"}
_SPOKEN_WORD = re.compile(r"\b(" + "|".join(_SPOKEN) + r")\b", re.IGNORECASE)
_WORD = re.compile(r"[a-zऀ-ॿ]+")
_STOP = frozenset(
    "a an the and or of to in on at for with you your is are was were be it "
    "that this they them their as by from not no".split()
)

SYSTEM = """You keep a short PROFILE of one person: how they decide, what
matters to them, their preferences, the people in their life, their work and
their rhythms. It is what lets an assistant speak to them as someone who
knows them.

You are shown numbered SOURCES: experiences (x1..), routines (r1..), the
people they talk with most (p1..), lines from their conversations (L1..),
the profile as it stands (P1..), and lines the person REMOVED.

Rules:
- Every line must cite the sources it rests on, by label. Nothing else.
- Write about the person as "you". One short sentence per line.
- A line about how they decide must rest on a lesson, a rule they said,
  or the same kind of choice in at least two experiences - the code drops
  any resting on one decision alone. Look for the pattern ACROSS
  experiences: "twice you tested in-house before paying an outsider".
- A line is something that holds over time: a rule they keep, a lesson
  they drew, a preference, a rhythm, who someone is to them. NOT a single
  event: "you booked tickets for the final", "you moved the launch to
  August", "you offered Meera a job" are news, not who someone is. An
  experience belongs here only through the lesson or the pattern it shows.
- Use every section the sources support:
  - "how you decide": their rules and lessons (from x and L);
  - "people": who the people they talk with most are TO THEM - cofounder,
    mother, friend, investor - as their conversations show it (the titles
    in p, the experiences naming them), with how often. Never guess a role
    from a count alone: "indicating a supportive role" is a guess;
  - "rhythms": from the routines (r), saying if one stopped or moved;
  - "work", "what matters to you", "preferences": only when shown.
- Only what the sources show. No flattery, no psychology, no guessing at
  feelings. "You pay agencies in milestones since FrameWorks was late" - yes.
  "You are cautious by nature" - no.
- L lines come from conversations the person was in; someone else may be
  speaking. A line marked with another person's name is THEIR view, never
  the person's. Use a line as the person's own only if it is marked as
  theirs, or nothing suggests anyone else said it.
- Every rule or lesson the person said in their own words (an L line
  marked "(the person)": "never...", "lesson...", "I learned...") gets its
  own line, with quote_from set to that L label. These matter most.
- quote_from: if the line is something the person said, the L label where
  they said it. Otherwise null.
- Numbers exactly as in the sources, in the same form: "a hundred percent"
  stays words, never "100%".
- To change a current line, return the new one with "replaces": "P3".
  Current lines you do not mention are kept as they are.
- Never write anything like a REMOVED line again.
- Return {"lines": []} if nothing new is shown. That is fine.

JSON only:
{"lines": [{"section": "how you decide" | "what matters to you" |
"preferences" | "people" | "work" | "rhythms", "text": str,
"cites": [str], "quote_from": str | null, "replaces": str | null}]}"""


class _Proposed(BaseModel):
    section: str
    text: str
    cites: list[str] = Field(default_factory=list)
    quote_from: str | None = None
    replaces: str | None = None


class _Proposals(BaseModel):
    lines: list[_Proposed] = Field(default_factory=list)


class ProfileReport(BaseModel):
    routines: int = 0
    routines_active: int = 0
    called_model: bool = False
    #: Which model wrote the lines, "provider:model".
    model: str | None = None
    added: int = 0
    updated: int = 0
    superseded: int = 0
    #: Rules the person said that the model left out, kept in their words.
    kept_said: int = 0
    rejected: dict[str, int] = Field(default_factory=dict)
    #: What was dropped and why, so a prompt regression is visible.
    dropped: list[str] = Field(default_factory=list)
    error: str | None = None


_SUFFIX = re.compile(r"(ing|ed|es|s|e)$")


def _stem(word: str) -> str:
    """Crude, and enough: "underpricing" and "underprice" are one word here.
    Measured: without it a line and the lesson it restates were kept twice."""
    return _SUFFIX.sub("", word) if len(word) > 4 else word


def _words(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1}


def similarity(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


def with_spoken_figures(text: str) -> str:
    """The text, followed by the digits of the small numbers it says in words."""
    digits = [_SPOKEN[m.group(1).lower()] for m in _SPOKEN_WORD.finditer(text)]
    return f"{text} {' '.join(digits)}" if digits else text


#: A shared word this long is distinctive enough to tie a quote to a line
#: on its own ("underpric"); a short one ("pay") is not.
DISTINCTIVE = 6


def says_like(quote: str, line: str) -> bool:
    """Does `line` say something like `quote`?"""
    shared = _words(quote) & _words(line)
    return similarity(quote, line) >= COVERS_RULE or any(len(w) >= DISTINCTIVE for w in shared)


def is_statement(text: str) -> bool:
    return bool(_STATEMENT.search(text) or _STATEMENT_DEVANAGARI.search(text))


class ProfileService:
    def __init__(
        self,
        *,
        lines: Repository[ProfileLine],
        routines: Repository[Routine],
        state: Repository[ProfileState],
        sessions: Repository[Session],
        utterances: Repository[Utterance],
        experiences: Repository[Experience],
        llm: LLMDriver,
        people: Repository[Person] | None = None,
        clock: Any = utc_now,
    ) -> None:
        self._lines = lines
        self._routines = routines
        self._state = state
        self._sessions = sessions
        self._utterances = utterances
        self._experiences = experiences
        self._people = people
        self._llm = llm
        self._clock = clock

    # --- reading -------------------------------------------------------------

    async def profile(
        self, user_id: str, *, include_retired: bool = False
    ) -> list[ProfileLine]:
        rows = await self._lines.list(user_id=user_id)
        if not include_retired:
            rows = [r for r in rows if not r.is_retired]
        order = list(ProfileSection)
        return sorted(rows, key=lambda r: (order.index(r.section), -r.support))

    async def routines(self, user_id: str) -> list[Routine]:
        rows = await self._routines.list(user_id=user_id)
        return sorted(
            rows, key=lambda r: (r.status is not RoutineStatus.ACTIVE, -r.last_seen.timestamp())
        )

    # --- the person's verdict -------------------------------------------------

    async def confirm(self, line_id: str, *, user_id: str) -> ProfileLine | None:
        row = await self._lines.get(line_id)
        if row is None or row.user_id != user_id or row.is_retired:
            return None
        row.basis = MemoryBasis.DECIDED
        row.touch()
        return await self._lines.put(row)

    async def remove(self, line_id: str, *, user_id: str) -> ProfileLine | None:
        """Retired, not deleted: kept so it is never written again."""
        row = await self._lines.get(line_id)
        if row is None or row.user_id != user_id:
            return None
        row.retired_reason = "removed by you"
        row.touch()
        return await self._lines.put(row)

    async def forget_session(self, session_id: str) -> int:
        """A deleted conversation leaves every line and routine. A line with
        nothing left to rest on goes. Returns lines deleted."""
        deleted = 0
        for row in await self._lines.list():
            if session_id not in row.source_session_ids:
                continue
            row.evidence = [e for e in row.evidence if e.session_id != session_id]
            if row.quote and not any(e.text == row.quote for e in row.evidence):
                row.quote = None
            if not row.evidence and not row.experience_ids and not row.routine_ids:
                await self._lines.delete(row.id)
                deleted += 1
                continue
            row.support = len(row.source_session_ids)
            row.touch()
            await self._lines.put(row)
        for routine in await self._routines.list():
            if session_id in routine.session_ids:
                await self._routines.delete(routine.id)  # re-mined next refresh
        return deleted

    # --- refreshing -------------------------------------------------------------

    async def refresh(self, user_id: str, *, force: bool = False) -> ProfileReport:
        report = ProfileReport()
        sessions = [
            s for s in await self._sessions.list(user_id=user_id) if s.started_at is not None
        ]
        self_names = await self._self_names(user_id)
        routines = await self._remine(user_id, sessions, self_names)
        report.routines = len(routines)
        report.routines_active = sum(r.status is RoutineStatus.ACTIVE for r in routines)

        experiences = [e for e in await self._experiences.list(user_id=user_id) if not e.is_retired]
        candidates = await self._candidate_lines(sessions, self_names)
        people = self._people_summary(sessions, self_names)
        current = await self.profile(user_id)
        removed = [r for r in await self._lines.list(user_id=user_id) if r.retired_reason == "removed by you"]

        fingerprint = hashlib.sha256(json.dumps([
            sorted((e.id, e.updated_at.isoformat()) for e in experiences),
            sorted((r.key, r.status.value, r.occurrences) for r in routines),
            sorted(u.id for u in candidates),
            sorted(r.id for r in removed),
        ]).encode()).hexdigest()
        state = await self._state.get(user_id) or ProfileState(id=user_id)
        if not force and state.fingerprint == fingerprint:
            log_event(logger, "profile.unchanged", user_id=user_id)
            return report
        if not (experiences or routines or candidates or people):
            return report

        try:
            await self._write(
                user_id, report, experiences=experiences, routines=routines,
                people=people, candidates=candidates, current=current,
                removed=removed, sessions={s.id: s for s in sessions},
                self_names=self_names,
            )
        except Exception as exc:  # noqa: BLE001 - routines still stand
            report.error = f"{type(exc).__name__}: {str(exc)[:200]}"
            log_event(logger, "profile.write_failed", error=report.error)
            return report
        state.fingerprint = fingerprint
        state.last_run_at = self._clock()
        await self._state.put(state)
        log_event(logger, "profile.refreshed",
                  **report.model_dump(exclude={"rejected", "dropped"}),
                  rejected=sum(report.rejected.values()))
        return report

    async def _self_names(self, user_id: str) -> set[str]:
        if self._people is None:
            return set()
        names: set[str] = set()
        for person in await self._people.list(user_id=user_id):
            if person.is_self:
                names |= {person.canonical_name, *person.aliases}
        return {n.strip().lower() for n in names if n.strip()}

    @staticmethod
    def _occurrence(session: Session, self_names: set[str]) -> Occurrence:
        try:
            local = session.started_at.astimezone(ZoneInfo(session.tz))
        except Exception:  # noqa: BLE001 - a bad zone falls back
            local = session.started_at
        people = frozenset(
            p.name for p in session.participants
            if p.role is ParticipationRole.SPOKE and p.name.strip().lower() not in self_names
        )
        place = None
        if session.places:
            top = session.places[0].place
            place = top.label or top.locality
        return Occurrence(session.id, local, people, place)

    async def _remine(
        self, user_id: str, sessions: list[Session], self_names: set[str]
    ) -> list[Routine]:
        tz = sessions[-1].tz if sessions else "UTC"
        mined = mine_routines(
            (self._occurrence(s, self_names) for s in sessions),
            user_id=user_id, tz=tz, now=self._clock(),
        )
        old = {r.id: r for r in await self._routines.list(user_id=user_id)}
        for routine in mined:
            if routine.id in old:
                routine.created_at = old[routine.id].created_at
            await self._routines.put(routine)
        for stale in set(old) - {r.id for r in mined}:
            await self._routines.delete(stale)
        return mined

    async def _candidate_lines(
        self, sessions: list[Session], self_names: set[str]
    ) -> list[Utterance]:
        found: list[Utterance] = []
        for session in sessions:
            for utterance in await self._utterances.list(session_id=session.id):
                if is_statement(utterance.text):
                    found.append(utterance)
        found.sort(key=lambda u: u.started_at, reverse=True)
        return found[:MAX_CANDIDATE_LINES]

    @staticmethod
    def _people_summary(sessions: list[Session], self_names: set[str]) -> list[dict]:
        counts: Counter[str] = Counter()
        ids: dict[str, list[str]] = {}
        titles: dict[str, list[str]] = {}
        first: dict[str, dt.datetime] = {}
        last: dict[str, dt.datetime] = {}
        for session in sessions:
            for p in session.participants:
                name = p.name.strip()
                if p.role is not ParticipationRole.SPOKE or name.lower() in self_names:
                    continue
                counts[name] += 1
                ids.setdefault(name, []).append(session.id)
                if session.title:
                    titles.setdefault(name, []).append(session.title)
                first[name] = min(first.get(name, session.started_at), session.started_at)
                last[name] = max(last.get(name, session.started_at), session.started_at)
        return [
            {"name": name, "count": n, "first": first[name], "last": last[name],
             "session_ids": ids[name],
             # What their conversations were about, latest last: "Call with
             # Maa", "Papa's surgery day" says who someone is in a way a
             # count cannot. Titles are the analysis's, never a guess here.
             "about": titles.get(name, [])[-TITLES_PER_PERSON:]}
            for name, n in counts.most_common(TOP_PEOPLE)
        ]

    async def _write(
        self,
        user_id: str,
        report: ProfileReport,
        *,
        experiences: list[Experience],
        routines: list[Routine],
        people: list[dict],
        candidates: list[Utterance],
        current: list[ProfileLine],
        removed: list[ProfileLine],
        sessions: dict[str, Session],
        self_names: set[str],
    ) -> None:
        sources: dict[str, dict] = {}
        blocks: list[str] = []

        def add(label: str, text: str, **meta: Any) -> None:
            sources[label] = {"text": text, **meta}
            blocks.append(f"{label}: {text}")

        blocks.append("EXPERIENCES")
        for i, e in enumerate(experiences[:30], 1):
            lesson = (
                f" Lesson (their words): {e.lesson}" if e.lesson_said
                else (f" Lesson (inferred): {e.lesson}" if e.lesson else "")
            )
            add(f"x{i}", f"{e.decided_at:%B %Y} - decided: {e.decision}. "
                f"Outcome: {e.outcome or 'not yet known'}.{lesson}" if e.decided_at else
                f"decided: {e.decision}.{lesson}", experience=e)
        blocks.append("\nROUTINES")
        for i, r in enumerate(routines, 1):
            add(f"r{i}", f"{r.description} [{r.status.value}]", routine=r)
        blocks.append("\nPEOPLE THEY TALK WITH MOST")
        for i, p in enumerate(people, 1):
            about = f"; talked about: {', '.join(p['about'])}" if p["about"] else ""
            add(f"p{i}", f"{p['name']}: {p['count']} conversations, "
                f"{p['first']:%B %Y} to {p['last']:%B %Y}{about}", person=p)
        blocks.append("\nLINES FROM THEIR CONVERSATIONS")
        for i, u in enumerate(sorted(candidates, key=lambda u: u.started_at), 1):
            speaker = _SPEAKER.match(u.text)
            mark = ""
            if speaker and self_names:
                mark = " (the person)" if speaker.group(1).lower() in self_names else " (someone else)"
            add(f"L{i}", f"[{u.started_at:%Y-%m-%d}]{mark} {u.text}", utterance=u)
        if current:
            blocks.append("\nCURRENT PROFILE")
            for i, line in enumerate(current, 1):
                blocks.append(f"P{i}: ({line.section.value}) {line.text}")
        if removed:
            blocks.append("\nREMOVED BY THE PERSON - never write these again")
            blocks += [f"- {line.text}" for line in removed[-20:]]
        if self_names:
            blocks.insert(0, f"The person is: {', '.join(sorted(self_names))}.\n")

        for wait in (*RETRY_WAITS, None):
            try:
                response = await self._llm.complete_json(system=SYSTEM, user="\n".join(blocks))
                break
            except LLMError as exc:
                if not exc.retryable or wait is None:
                    raise
                await asyncio.sleep(wait)
        report.called_model = True
        report.model = f"{response.provider}:{response.model}"
        try:
            proposals = _Proposals.model_validate(json.loads(extract_json_object(response.text or "")))
        except (json.JSONDecodeError, PydanticValidationError) as exc:
            raise ValueError(f"unparseable profile: {exc}") from exc

        current_by_label = {f"P{i}": line for i, line in enumerate(current, 1)}

        def reject(reason: str, text: str = "") -> None:
            report.rejected[reason] = report.rejected.get(reason, 0) + 1
            report.dropped.append(f"{reason}: {text}"[:300])

        for proposed in proposals.lines:
            text = " ".join(proposed.text.split())
            cites = [c.strip() for c in proposed.cites if c.strip() in sources]
            if not text:
                continue
            if not cites:
                reject("cites nothing shown", text)
                continue
            try:
                section = ProfileSection(proposed.section.strip().lower())
            except ValueError:
                section = ProfileSection.VALUES
            if any(similarity(text, r.text) >= SAME_AS_REMOVED for r in removed):
                reject("like a line you removed", text)
                continue

            evidence: list[Evidence] = []
            experience_ids: list[str] = []
            routine_ids: list[str] = []
            backing_text: list[str] = []
            session_ids: set[str] = set()
            for label in cites:
                source = sources[label]
                backing_text.append(with_spoken_figures(source["text"]))
                if (u := source.get("utterance")) is not None:
                    evidence.append(Evidence(session_id=u.session_id, utterance_id=u.id,
                                             text=u.text, said_at=u.started_at))
                    session_ids.add(u.session_id)
                elif (e := source.get("experience")) is not None:
                    experience_ids.append(e.id)
                    evidence += e.evidence
                    session_ids |= set(e.source_session_ids)
                elif (r := source.get("routine")) is not None:
                    routine_ids.append(r.id)
                    session_ids |= set(r.session_ids)
                elif (p := source.get("person")) is not None:
                    session_ids |= set(p["session_ids"])
            if not self._lasting(cites, sources):
                reject("one event, not a pattern", text)
                continue
            if not numbers_check(text, [Evidence(session_id="", utterance_id="", text=t,
                                                  said_at=dt.datetime.now(dt.UTC))
                                         for t in backing_text]):
                reject("figure not in its sources", text)
                continue

            quote = None
            if proposed.quote_from:
                source = sources.get(proposed.quote_from.strip(), {})
                if (u := source.get("utterance")) is None:
                    reject("quote without its line", text)
                elif not says_like(_SPEAKER.sub("", u.text), text):
                    # Measured: the model pinned the agency lesson to "you
                    # took five days of rest". The line stays; the quote,
                    # which it does not say, goes.
                    reject("quote unlike its line", text)
                else:
                    quote = u.text

            line = ProfileLine(
                user_id=user_id, section=section, text=text, quote=quote,
                evidence=list({e.utterance_id: e for e in evidence}.values()),
                experience_ids=experience_ids, routine_ids=routine_ids,
                support=len(session_ids),
            )
            replaced = current_by_label.get((proposed.replaces or "").strip())
            same = replaced or next(
                (c for c in current if similarity(text, c.text) >= SAME_AS_CURRENT), None
            )
            if same is not None and replaced is None:
                # The same thing again: more evidence for the line it is.
                known = {e.utterance_id for e in same.evidence}
                same.evidence += [e for e in line.evidence if e.utterance_id not in known]
                same.experience_ids = list(dict.fromkeys(same.experience_ids + experience_ids))
                same.routine_ids = list(dict.fromkeys(same.routine_ids + routine_ids))
                same.support = max(same.support, line.support)
                same.touch()
                await self._lines.put(same)
                report.updated += 1
                continue
            await self._lines.put(line)
            report.added += 1
            if replaced is not None:
                replaced.retired_reason = "superseded"
                replaced.superseded_by = line.id
                replaced.touch()
                await self._lines.put(replaced)
                report.superseded += 1

        await self._keep_said_rules(user_id, report, sources, removed, self_names)

        # The cap: best supported first; confirmed lines always stay.
        live = await self.profile(user_id)
        if len(live) > MAX_LINES:
            ranked = sorted(live, key=lambda r: (r.basis is not MemoryBasis.DECIDED, -r.support))
            for row in ranked[MAX_LINES:]:
                row.retired_reason = "over the profile's length"
                row.touch()
                await self._lines.put(row)

    @staticmethod
    def _lasting(cites: list[str], sources: dict[str, dict]) -> bool:
        """Does what a line cites show something that holds over time?

        One decision is news, not character: on the bench, half the lines
        were single events ("you offered Meera a full-time position").
        Asking the model not to write them did not stop it, so the code
        decides. A line holds if it rests on something said as a rule or
        preference (an L line), a rhythm, who someone talks with, a lesson
        drawn from an experience, or the same kind of choice made twice.
        """
        experiences = [sources[c]["experience"] for c in cites if "experience" in sources[c]]
        if any("experience" not in sources[c] for c in cites):
            return True  # L, r or p: said, counted, or a relationship
        return len(experiences) >= 2 or any(e.lesson for e in experiences)

    async def _keep_said_rules(
        self,
        user_id: str,
        report: ProfileReport,
        sources: dict[str, dict],
        removed: list[ProfileLine],
        self_names: set[str],
    ) -> None:
        """A rule the person stated is kept even when the model leaves it out.

        Measured on the bench: across runs the model dropped "never pay an
        agency a hundred percent upfront" - the lesson the whole advisor is
        built to remember - while keeping "you booked tickets for the final".
        So the code guarantees it, in their own words. Only lines we know
        they said: with no self in the people index, nobody's words are
        assumed to be theirs.
        """
        if not self_names:
            return
        live = await self.profile(user_id)
        quoted = {line.quote for line in live if line.quote}
        evidenced = {e.utterance_id for line in live for e in line.evidence}
        for source in sources.values():
            u = source.get("utterance")
            if u is None or u.text in quoted:
                continue
            speaker = _SPEAKER.match(u.text)
            if not speaker or speaker.group(1).lower() not in self_names:
                continue
            words = u.text[speaker.end():].strip()
            if not _SAID_RULE.search(words):
                continue
            if any(similarity(words, r.text) >= SAME_AS_REMOVED for r in removed):
                continue
            ev = Evidence(session_id=u.session_id, utterance_id=u.id, text=u.text,
                          said_at=u.started_at)
            # A line covers the rule only if it says something like it: a
            # line about the launch video carries the agency lesson in its
            # evidence (through the experience) without saying it.
            covering = next((
                line for line in live
                if u.id in {e.utterance_id for e in line.evidence}
                and says_like(words, line.text)
            ), None)
            if covering is not None and u.id in evidenced:
                # Already a line on it; make sure it carries their words.
                covering.quote = u.text
                covering.touch()
                await self._lines.put(covering)
                continue
            await self._lines.put(ProfileLine(
                user_id=user_id, section=ProfileSection.DECIDING,
                text=f"In your words: \"{words}\"", quote=u.text,
                evidence=[ev], support=1,
            ))
            report.added += 1
            report.kept_said += 1

    @staticmethod
    def sections(lines: Sequence[ProfileLine]) -> dict[str, list[ProfileLine]]:
        out: dict[str, list[ProfileLine]] = {}
        for line in lines:
            out.setdefault(line.section.value, []).append(line)
        return out
