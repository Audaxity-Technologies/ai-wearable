"""Who the person is, every line traceable to a moment.

Two refreshes, run nightly after consolidation (and on demand):

1. **Routines** are re-mined from every conversation's time, place and
   people (`services/routines.py`): arithmetic, no model, always current.
2. **Profile lines** are written by the model, from labelled sources only:
   - `x` experiences: decisions, outcomes, lessons (how they decide);
   - `r` routines;
   - `p` the people they talk with most, with counts;
   - `L` lines where someone states a preference, value or relationship
     ("I never...", "my cofounder...", "मुझे ... पसंद"), and more of the
     lines known to be the person's: by voice, or because they typed them,
     the ones that tell most about someone first (`_TELLING`);
   - `w` the subjects that keep coming up, with what they took on in each;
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
- What someone likes, wants, does or decides is only taken from their own
  words. If nobody else spoke but the voice is not known, the line is kept
  and marked `unsure`.
- A feeling must have been said, by them, in a line that names a feeling,
  and lately. Never read from tone or guessed from events.
- A label for a kind of person ("introvert", "anxiety") is dropped unless
  they used the word themselves.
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
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import LLMError
from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object, normalise
from app.core.time_utils import utc_now
from app.models.analysis import OWNER_SELF
from app.models.chat import ChatThread, TurnRole
from app.models.domain import ParticipationRole, Session
from app.models.experiences import Evidence, Experience
from app.models.memory import Memory, MemoryBasis, MemoryKind, MemoryLayer
from app.models.people import Person
from app.models.profile import (
    FEELINGS_KEPT_DAYS,
    ProfileLine,
    ProfileSection,
    ProfileState,
    Routine,
    RoutineStatus,
)
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.repositories.base import Repository
from app.services.experiences import numbers_check
from app.services.llm.base import LLMDriver
from app.services.routines import Occurrence, mine_routines
from app.services.voice.speakers import SELF as SELF_VOICE

logger = get_logger(__name__)

MAX_LINES = 60
MAX_CANDIDATE_LINES = 90
TOP_PEOPLE = 8
TITLES_PER_PERSON = 6
TOP_SUBJECTS = 8
#: A subject heard in one conversation is that conversation's, not theirs.
SUBJECT_CONVERSATIONS = 2
#: An own line shorter than this ("I will.") says nothing about anyone.
OWN_LINE_WORDS = 5
#: Raised when what the model is shown changes, so that people whose nights
#: found nothing are read again instead of being "unchanged" for ever.
SOURCES_VERSION = 3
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
#: Someone talking about themselves. Only used on lines KNOWN to be the
#: person's: on anyone else's it would let every "I" in the room through.
_FIRST_PERSON = re.compile(
    r"\b(I|I'?m|I'?ve|I'?d|my|mine|we|we'?re|we'?ve|our|mera|meri|mere|mujhe|"
    r"main|hum|humara|hamara)\b|मैं|मेर[ाीे]|मुझे|हम",
    re.IGNORECASE,
)
#: Feelings, as people name them. Deliberately short of words that mean
#: other things too ("low", "down", "fine").
_FEELING = re.compile(
    r"\b(feel(s|ing|ings)?|felt|mood|happy|happier|sad|tired|exhausted|drained|"
    r"stress(ed|ful|ing)?|anxious|anxiety|nervous|worr(y|ied|ies|ying)|scared|afraid|"
    r"angry|annoyed|upset|excited|proud|lonely|overwhelm(ed|ing)?|burn(t|ed)\s+out|"
    r"burnout|frustrat(ed|ing)|grateful|relieved|calm|depress(ed|ing)|cried|crying|"
    r"hurt|guilty|ashamed|miss\s+(him|her|them|my|home)|love(d)?\s+(it|this|today)|"
    r"khush|udaa?s|pareshan|tension|thak\w*|gussa|dar\s+lag\w*|akela|akeli)\b"
    r"|खुश|उदास|परेशान|थक|गुस्सा|डर लग|चिंता|टेंशन|तनाव|अकेल|मूड",
    re.IGNORECASE,
)
#: The rest of what tells most about a person: what they want, chose, keep
#: doing, cannot stand, and the few facts a friend would know. It only ranks
#: lines that are already known to be theirs.
_TELLING = re.compile(
    r"\b(I|we)('ve|\s+have)?\s+(finally\s+|already\s+)?(decided|chose|picked|agreed)\b"
    r"|\b(I|we)('ll|'?m\s+going\s+to|\s+will)\s+(go\s+with|stop|quit|start|switch)\b"
    r"|\bI('d|\s+would)?\s+(really\s+)?(want|wish|hope|dream|plan|like|love|rather)\b"
    r"|\bmy\s+(goal|dream|plan|birthday|favou?rite)\b|\bI'?m\s+(trying|planning)\s+to\b"
    r"|\b(can'?t\s+stand|sick\s+of|fed\s+up|hate|dislike)\b"
    r"|\bevery\s+(day|morning|evening|night|week|sunday|monday)\b|\bI\s+keep\s+\w+ing\b"
    r"|\bI'?m\s+(allergic|vegetarian|vegan|diabetic|from)\b|\bI\s+(live|grew\s+up|was\s+born)\b"
    r"|\b(chaht[aie]|decide\s+kiya|roz|nafrat|sapna)\b|चाहत|फैसला|रोज़|नफ़?रत|सपना",
    re.IGNORECASE,
)
#: Words for a kind of person or a condition. Not ours to say.
_LABEL = re.compile(
    r"\b(introvert|extrovert|ambivert|narciss|bipolar|adhd|ocd|autis|depress|anxiety|"
    r"neurotic|trauma|insecur|perfectionis|people[- ]pleas|workaholi|addict|disorder|"
    r"attachment\s+style|type\s+a|toxic|burnout)",
    re.IGNORECASE,
)
#: What people type to an assistant is mostly requests, and a request is not
#: a statement about oneself.
_REQUEST = re.compile(
    r"^\s*(what|when|who|where|which|how|why|did|do|does|is|are|am|was|were|can|"
    r"could|should|will|would|show|tell|find|list|draft|write|send|remind|set|add|"
    r"kya|kab|kaun|kahan|kaise)\b",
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

SYSTEM = """You keep a short PROFILE of one person: what they decided, how
they decide, what matters to them, what they want, like, dislike and keep
doing, the people in their life, their work, and how they have been. It is
what lets an assistant speak to them as someone who knows them.

You are shown numbered SOURCES: experiences (x1..), routines (r1..), the
people they talk with most (p1..), subjects that keep coming up (w1..),
lines from their conversations (L1..), the profile as it stands (P1..), and
lines the person REMOVED.

Rules:
- Every line must cite the sources it rests on, by label. Nothing else.
- Write about the person as "you". One short sentence per line.
- A line about how they decide must rest on a lesson, a rule they said,
  or the same kind of choice in at least two experiences - the code drops
  any resting on one decision alone. Look for the pattern ACROSS
  experiences: "twice you tested in-house before paying an outsider".
- Outside "decisions", "on your mind" and "how you have been", a line is
  something that holds over time: a rule they keep, a lesson they drew, a
  taste, a habit, who someone is to them. NOT a single event: "you booked
  tickets for the final", "you offered Meera a job" are news, not who
  someone is. An experience belongs there only through the lesson or the
  pattern it shows.
- Use every section the sources support:
  - "decisions": a real choice they made between options, with the reason
    if they gave one: "You decided to launch in March, because the exams
    end then". Not errands, not to-dos, not plans to meet;
  - "how you decide": their rules and lessons (from x and L);
  - "people": who the people they talk with most are TO THEM - cofounder,
    mother, friend, investor - as their conversations show it (the titles
    in p, the experiences naming them), with how often. Never guess a role
    from a count alone: "indicating a supportive role" is a guess;
  - "rhythms": from the routines (r), saying if one stopped or moved;
  - "work": what they are working on, from w and L. Call a subject THEIR
    work only if w says they took things on in it, or a line of theirs says
    so. Otherwise write only that it keeps coming up in their conversations;
  - "what matters to you": what they stand by, in their own reasons;
  - "what you want": goals and hopes they stated, near or far;
  - "what you like", "what you don't like": tastes and things that bother
    them - food, places, ways of working, ways of being treated. One thing
    said clearly is enough. Liking one meal once is not a taste;
  - "habits": what they say they do again and again, or are trying to
    start or stop;
  - "good to know": the few facts a friend would remember - an allergy,
    what they do not eat, a birthday, where they live or come from;
  - "on your mind": a worry they said they have, and what it is about;
  - "how you have been": a feeling they said they had, and what it was
    about: "You said you were worn out after the investor calls".
- Those last eight are only from lines marked "(the person)" or "(probably
  the person)". Nobody else's taste, wish or feeling is theirs.
- Feelings: only a feeling they put into words, in a line marked "(the
  person)". Never from how something sounds, never from what happened to
  them. Say "you said you were", never "you are".
- Only what the sources show. No flattery, no diagnosis, no kind of person.
  "You pay agencies in milestones since FrameWorks was late" - yes. "You are
  cautious by nature", "you are an introvert" - no.
- Nothing about another person's health or feelings.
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
{"lines": [{"section": "decisions" | "how you decide" |
"what matters to you" | "what you want" | "what you like" |
"what you don't like" | "habits" | "people" | "work" | "rhythms" |
"good to know" | "on your mind" | "how you have been", "text": str,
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
    #: What it had to go on, as counts. `own_lines` is how many are known to
    #: be the person's; zero is why a profile stays empty.
    lines_shown: int = 0
    own_lines: int = 0
    subjects: int = 0
    #: Old feelings let go of: see `FEELINGS_KEPT_DAYS`.
    faded: int = 0
    #: Nothing new since the last refresh, so the model was not asked.
    unchanged: bool = False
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


@dataclass(frozen=True)
class SaidLine:
    """One line shown to the model, and whose it is."""

    id: str
    #: The conversation it was said in, or the chat thread it was typed in.
    session_id: str
    text: str
    started_at: dt.datetime
    #: True: the person's. False: somebody else's. None: could not be told.
    own: bool | None
    typed: bool = False
    #: Voice not known, but nobody else spoke: probably the person's.
    alone: bool = False

    def evidence(self) -> Evidence:
        return Evidence(session_id=self.session_id, utterance_id=self.id,
                        text=self.text, said_at=self.started_at, typed=self.typed)


def whose(utterance: Utterance, self_names: set[str]) -> bool | None:
    """Is this line the person's? The voice says; failing that, a name does."""
    if utterance.speaker_person_id is not None:
        return utterance.speaker_person_id == SELF_VOICE
    speaker = _SPEAKER.match(utterance.text)
    if speaker and self_names:
        return speaker.group(1).lower() in self_names
    return None


def says_something_of_oneself(text: str) -> bool:
    return (
        bool(_FIRST_PERSON.search(text))
        and len(text.split()) >= OWN_LINE_WORDS
        and not text.rstrip().endswith("?")
    )


#: Only ever from the person's own words: somebody else's taste is not theirs.
_PERSONAL = frozenset({
    ProfileSection.DECISIONS, ProfileSection.GOALS, ProfileSection.LIKES,
    ProfileSection.DISLIKES, ProfileSection.HABITS, ProfileSection.FACTS,
    ProfileSection.WORRIES, ProfileSection.MOOD,
})
_TASTES = frozenset({ProfileSection.LIKES, ProfileSection.DISLIKES})


def comparable(a: ProfileSection, b: ProfileSection) -> bool:
    """May two lines be the same line? "You like coffee" and "you don't like
    coffee" share every word that counts and say the opposite."""
    return a is b or not ({a, b} & _TASTES)


def tells_much(text: str) -> bool:
    return is_statement(text) or bool(_TELLING.search(text) or _FEELING.search(text))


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
        memories: Repository[Memory] | None = None,
        tasks: Repository[Task] | None = None,
        threads: Repository[ChatThread] | None = None,
        names_of: Callable[[str], Awaitable[Sequence[str]]] | None = None,
        alone: Callable[[Session], Awaitable[bool]] | None = None,
        clock: Any = utc_now,
    ) -> None:
        self._lines = lines
        self._routines = routines
        self._state = state
        self._sessions = sessions
        self._utterances = utterances
        self._experiences = experiences
        self._people = people
        self._memories = memories
        self._tasks = tasks
        self._threads = threads
        #: Reads the person's own names, also when they never tapped "this
        #: is me": see `PersonService.self_person`.
        self._names_of = names_of
        #: Did nobody else speak in this talk?
        self._alone = alone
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

    async def tell(self, user_id: str, section: ProfileSection, text: str) -> ProfileLine:
        """The person says it themselves. Kept as they wrote it: no model
        reads it first, and nothing the model writes later replaces it."""
        section, text = ProfileSection(section), " ".join(text.split())
        for row in await self.profile(user_id):
            if row.section is section and normalise(row.text) == normalise(text):
                row.basis, row.told = MemoryBasis.DECIDED, True
                row.touch()
                return await self._lines.put(row)
        return await self._lines.put(ProfileLine(
            user_id=user_id, section=section, text=text,
            basis=MemoryBasis.DECIDED, told=True,
        ))

    async def keeps_feelings(self, user_id: str) -> bool:
        state = await self._state.get(user_id)
        return state is None or state.feelings

    async def keep_feelings(self, user_id: str, keep: bool) -> int:
        """Off means gone, not hidden. Returns how many lines were deleted."""
        state = await self._state.get(user_id) or ProfileState(id=user_id)
        state.feelings = keep
        state.touch()
        await self._state.put(state)
        if keep:
            return 0
        rows = [r for r in await self._lines.list(user_id=user_id) if r.section in FEELINGS_KEPT_DAYS]
        for row in rows:
            await self._lines.delete(row.id)
        return len(rows)

    async def _let_go(self, user_id: str) -> int:
        """Feelings not heard again for a while are deleted."""
        gone = 0
        for row in await self._lines.list(user_id=user_id):
            if row.section in FEELINGS_KEPT_DAYS and self._is_old(row.section, row.last_heard):
                await self._lines.delete(row.id)
                gone += 1
        return gone

    def _is_old(self, section: ProfileSection, heard: dt.datetime) -> bool:
        return self._clock() - heard > dt.timedelta(days=FEELINGS_KEPT_DAYS[section])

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
        report.faded = await self._let_go(user_id)
        feelings = await self.keeps_feelings(user_id)
        routines = await self._remine(user_id, sessions, self_names)
        report.routines = len(routines)
        report.routines_active = sum(r.status is RoutineStatus.ACTIVE for r in routines)

        experiences = [e for e in await self._experiences.list(user_id=user_id) if not e.is_retired]
        candidates = await self._candidate_lines(user_id, sessions, self_names)
        people = self._people_summary(sessions, self_names)
        subjects = await self._subjects(user_id, self_names)
        report.lines_shown = len(candidates)
        report.own_lines = sum(line.own is True for line in candidates)
        report.subjects = len(subjects)
        current = await self.profile(user_id)
        removed = [r for r in await self._lines.list(user_id=user_id) if r.retired_reason == "removed by you"]

        fingerprint = hashlib.sha256(json.dumps([
            SOURCES_VERSION, feelings,
            sorted((w["name"], len(w["session_ids"]), w["taken_on"]) for w in subjects),
            sorted((e.id, e.updated_at.isoformat()) for e in experiences),
            sorted((r.key, r.status.value, r.occurrences) for r in routines),
            sorted((u.id, u.own is True, u.alone) for u in candidates),
            sorted(r.id for r in removed),
        ]).encode()).hexdigest()
        state = await self._state.get(user_id) or ProfileState(id=user_id)
        if not force and state.fingerprint == fingerprint:
            report.unchanged = True
            log_event(logger, "profile.unchanged", user_id=user_id)
            return report
        if not (experiences or routines or candidates or people or subjects):
            return report

        try:
            await self._write(
                user_id, report, experiences=experiences, routines=routines,
                people=people, subjects=subjects, candidates=candidates, current=current,
                removed=removed, sessions={s.id: s for s in sessions},
                self_names=self_names, feelings=feelings,
            )
        except Exception as exc:  # noqa: BLE001 - routines still stand
            report.error = f"{type(exc).__name__}: {str(exc)[:200]}"
            log_event(logger, "profile.write_failed", error=report.error)
            return report
        # Read again: the switch may have been turned while the model wrote.
        state = await self._state.get(user_id) or state
        if feelings and not state.feelings:
            await self.keep_feelings(user_id, False)
        state.fingerprint = fingerprint
        state.last_run_at = self._clock()
        await self._state.put(state)
        log_event(logger, "profile.refreshed",
                  **report.model_dump(exclude={"rejected", "dropped"}),
                  rejected=sum(report.rejected.values()))
        return report

    async def _self_names(self, user_id: str) -> set[str]:
        names: set[str] = set()
        if self._names_of is not None:
            names |= set(await self._names_of(user_id))
        if self._people is None:
            return {n.strip().lower() for n in names if n.strip()}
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
        self, user_id: str, sessions: list[Session], self_names: set[str]
    ) -> list[SaidLine]:
        """The lines worth showing, the person's own first.

        A line known to be theirs is worth more than a stranger's, so it needs
        less to be shown and is never crowded out by them.
        """
        found: list[SaidLine] = []
        for session in sessions:
            lines = await self._utterances.list(session_id=session.id)
            # A voice that was heard but not placed is still probably theirs
            # when no other was: short lines often fall just under the bar.
            alone = (
                self._alone is not None
                and all(u.speaker_person_id in (None, SELF_VOICE) for u in lines)
                and await self._alone(session)
            )
            for u in lines:
                own = whose(u, self_names)
                theirs = own is True or (own is None and alone)
                if is_statement(u.text) or (theirs and says_something_of_oneself(u.text)):
                    found.append(SaidLine(u.id, u.session_id, u.text, u.started_at, own,
                                          alone=own is None and alone))
        if self._threads is not None:
            for thread in await self._threads.list(user_id=user_id):
                for turn in thread.turns:
                    text = " ".join(turn.text.split())
                    if (
                        turn.role is TurnRole.USER
                        and tells_much(text)
                        and not text.endswith("?")
                        and not _REQUEST.match(text)
                    ):
                        found.append(SaidLine(
                            turn.id, thread.id, text, turn.created_at, True, typed=True
                        ))
        found.sort(
            key=lambda u: (u.own is True, u.alone, tells_much(u.text), u.started_at),
            reverse=True,
        )
        return found[:MAX_CANDIDATE_LINES]

    async def _subjects(self, user_id: str, self_names: set[str]) -> list[dict]:
        """What keeps coming up, and how much of it they took on.

        Counted, not judged: a subject in two conversations or more, with the
        number of things in it that are the person's to do. A talk they only
        listened to brings subjects too, and that number is what tells them
        apart.
        """
        if self._memories is None:
            return []
        mine = {OWNER_SELF, *(normalise(n) for n in self_names)}
        taken_on: Counter[str] = Counter()
        if self._tasks is not None:
            for task in await self._tasks.list(user_id=user_id):
                if task.project and normalise(task.owner) in mine:
                    taken_on[normalise(task.project)] += 1
        rows = [
            {
                "name": m.name,
                "session_ids": list(dict.fromkeys(m.source_session_ids)),
                "taken_on": taken_on[normalise(m.name)],
            }
            for m in await self._memories.list(user_id=user_id)
            if m.kind is MemoryKind.PROJECT
            and m.layer is not MemoryLayer.ARCHIVE
            and not m.retired_reason
        ]
        rows = [r for r in rows if len(r["session_ids"]) >= SUBJECT_CONVERSATIONS]
        rows.sort(key=lambda r: (-r["taken_on"], -len(r["session_ids"]), r["name"]))
        return rows[:TOP_SUBJECTS]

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
        subjects: list[dict],
        candidates: list[SaidLine],
        current: list[ProfileLine],
        removed: list[ProfileLine],
        sessions: dict[str, Session],
        self_names: set[str],
        feelings: bool = True,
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
        blocks.append("\nSUBJECTS THAT KEEP COMING UP")
        for i, w in enumerate(subjects, 1):
            add(f"w{i}", f"{w['name']}: {len(w['session_ids'])} conversations; "
                f"things they took on in it: {w['taken_on']}", person=w)
        blocks.append("\nLINES FROM THEIR CONVERSATIONS")
        for i, u in enumerate(sorted(candidates, key=lambda u: u.started_at), 1):
            mark = {True: " (the person)", False: " (someone else)", None: ""}[u.own]
            if u.alone:
                mark = " (probably the person)"
            add(f"L{i}", f"[{u.started_at:%Y-%m-%d}]{mark} {u.text}", utterance=u)
        if current:
            blocks.append("\nCURRENT PROFILE")
            for i, line in enumerate(current, 1):
                blocks.append(f"P{i}: ({line.section.value}) {line.text}")
        if removed:
            blocks.append("\nREMOVED BY THE PERSON - never write these again")
            blocks += [f"- {line.text}" for line in removed[-20:]]
        if not feelings:
            blocks.append('\nThey asked for no feelings: write nothing in "on your mind" '
                          'or "how you have been".')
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
            if any(
                comparable(section, r.section) and similarity(text, r.text) >= SAME_AS_REMOVED
                for r in removed
            ):
                reject("like a line you removed", text)
                continue
            if section in FEELINGS_KEPT_DAYS and not feelings:
                reject("feelings are switched off", text)
                continue

            evidence: list[Evidence] = []
            experience_ids: list[str] = []
            routine_ids: list[str] = []
            backing_text: list[str] = []
            session_ids: set[str] = set()
            for label in cites:
                source = sources[label]
                backing_text.append(source["text"])
                if (u := source.get("utterance")) is not None:
                    evidence.append(u.evidence())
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
            backing = [with_spoken_figures(t) for t in backing_text]
            if (label := _LABEL.search(text)) and not any(
                label.group(1).lower() in t.lower() for t in backing
            ):
                reject("a label they did not use", text)
                continue
            unsure = False
            if section in _PERSONAL:
                problem, unsure = self._own_words(section, [sources[c] for c in cites])
                if problem:
                    reject(problem, text)
                    continue
            if section is not ProfileSection.DECISIONS and not self._lasting(cites, sources):
                reject("one event, not a pattern", text)
                continue
            if not numbers_check(text, [Evidence(session_id="", utterance_id="", text=t,
                                                  said_at=dt.datetime.now(dt.UTC))
                                         for t in backing]):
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
                support=len(session_ids), unsure=unsure,
            )
            replaced = current_by_label.get((proposed.replaces or "").strip())
            if replaced is not None and replaced.told:
                reject("they wrote that line themselves", text)
                continue
            same = replaced or next(
                (c for c in current if comparable(section, c.section)
                 and similarity(text, c.text) >= SAME_AS_CURRENT), None
            )
            if same is not None and replaced is None:
                # The same thing again: more evidence for the line it is.
                known = {e.utterance_id for e in same.evidence}
                same.evidence += [e for e in line.evidence if e.utterance_id not in known]
                same.experience_ids = list(dict.fromkeys(same.experience_ids + experience_ids))
                same.routine_ids = list(dict.fromkeys(same.routine_ids + routine_ids))
                same.support = max(same.support, line.support)
                same.unsure = same.unsure and unsure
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

        await self._keep_said_rules(user_id, report, sources, removed)

        # The cap: best supported first; confirmed lines always stay.
        live = await self.profile(user_id)
        if len(live) > MAX_LINES:
            ranked = sorted(live, key=lambda r: (r.basis is not MemoryBasis.DECIDED, -r.support))
            for row in ranked[MAX_LINES:]:
                row.retired_reason = "over the profile's length"
                row.touch()
                await self._lines.put(row)

    def _own_words(
        self, section: ProfileSection, cited: list[dict]
    ) -> tuple[str | None, bool]:
        """Is this theirs to have on their page? Why not, and is it a guess?"""
        said: list[SaidLine] = [s["utterance"] for s in cited if "utterance" in s]
        sure = [u for u in said if u.own is True]
        if section in FEELINGS_KEPT_DAYS:
            named = [u for u in sure if _FEELING.search(u.text)]
            if not named:
                return "a feeling they did not say", False
            if self._is_old(section, max(u.started_at for u in named)):
                return "a feeling from too long ago", False
            return None, False
        if sure:
            return None, False
        # An experience was already checked line by line, and a rhythm counted.
        if section is ProfileSection.DECISIONS and any("experience" in s for s in cited):
            return None, False
        if section is ProfileSection.HABITS and any("routine" in s for s in cited):
            return None, False
        if any(u.alone for u in said):
            return None, True
        return "not known to be theirs", False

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
    ) -> None:
        """A rule the person stated is kept even when the model leaves it out.

        Measured on the bench: across runs the model dropped "never pay an
        agency a hundred percent upfront" - the lesson the whole advisor is
        built to remember - while keeping "you booked tickets for the final".
        So the code guarantees it, in their own words. Only lines we know
        they said, by voice, by name or because they typed them: nobody
        else's words are assumed to be theirs.
        """
        live = await self.profile(user_id)
        quoted = {line.quote for line in live if line.quote}
        evidenced = {e.utterance_id for line in live for e in line.evidence}
        for source in sources.values():
            u: SaidLine | None = source.get("utterance")
            if u is None or not u.own or u.text in quoted:
                continue
            words = _SPEAKER.sub("", u.text).strip()
            # "It always crashes" has the word and is not a rule of theirs.
            if not _SAID_RULE.search(words) or not is_statement(words):
                continue
            if any(similarity(words, r.text) >= SAME_AS_REMOVED for r in removed):
                continue
            ev = u.evidence()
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
