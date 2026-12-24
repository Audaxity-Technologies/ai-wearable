"""Building one day's ring.

Read the module docs on `app.models.day` first: they hold the two decisions
that shape this file - coverage comes from segments, and an arc breaks when
the place changes.

## The join, and why it is done this way round

Segments are the skeleton: they say what audio existed and where. Utterances
are the flesh: they say what was said. The two are joined by *time
containment* rather than by `segment_id`, because an utterance belongs to the
stretch of wall clock it falls in, and a stretch can span several segments.
Joining on ids would also quietly drop any utterance whose segment was
deleted, which would make a day look quieter than it was.

## What this refuses to do

**It does not fill gaps.** A silence between two segments stays a silence. The
phone discards quiet audio before uploading, so a gap is usually a real gap -
and on this hardware it is sometimes the app having been frozen by the OS,
which the user needs to see rather than have smoothed over.

**It does not infer a place.** An arc with no fix has `place_name=None` and
draws as "somewhere". Carrying the previous arc's place forward would corrupt
the one axis of the index that cannot be re-derived later.

**It does not rank or summarise.** `highlights` are selected by speech act and
length, mechanically. Nothing here calls a model: a day view that paraphrased
would put a model's reading of the day between the user and their own words.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from zoneinfo import ZoneInfo

from app.core.text import normalise
from app.core.time_utils import utc_now, validate_timezone
from app.models.analysis import (
    OWNER_GROUP,
    OWNER_SELF,
    OWNER_UNKNOWN,
    ACTIONABLE_ACTS,
    ConversationAnalysis,
    DateResolution,
    SpeechAct,
)
from app.models.noticing import DayLine, WeeklyReview
from app.models.day import (
    LifeDay,
    LifelineBranch,
    LifelineDay,
    LifelineGap,
    LifelineItem,
    LifeSpan,
    MINUTES_IN_DAY,
    DayArc,
    DayMoment,
    DayPerson,
    DayPlace,
    DayPlan,
    DayRecap,
    DayRing,
    DaySummary,
    RecapMoment,
)
from app.models.domain import ParticipationRole, Segment, Session
from app.models.places import CoarsePlace
from app.models.status import SessionStatus
from app.models.tasks import Task, TaskStatus
from app.models.utterances import Utterance
from app.repositories.base import Repository
from app.services.people import PersonService
from app.services.voice.speakers import OTHER_LABEL

#: How long a silence may be before a stretch is broken in two.
#:
#: Segments are 30-60s and the phone drops quiet ones, so a boundary gap of a
#: second or two is normal and a single skipped quiet segment is common. This
#: tolerance keeps an arc continuous across those, and splits on anything
#: longer - which is the honest reading, because beyond this the app really
#: did stop producing audio.
ARC_GAP_S = 150.0

#: Sentences kept per arc for the "what was going on here" peek.
HIGHLIGHTS_PER_ARC = 4

#: A sentence shorter than this is usually a fragment ("Yeah." "Okay.") and
#: says nothing about what was happening.
MIN_HIGHLIGHT_CHARS = 25


def _day_bounds(date: dt.date, tz: str) -> tuple[dt.datetime, dt.datetime]:
    zone = ZoneInfo(validate_timezone(tz))
    start = dt.datetime.combine(date, dt.time.min, tzinfo=zone)
    return start, start + dt.timedelta(days=1)


def _to_minutes(when: dt.datetime, day_start: dt.datetime) -> float:
    """Local minutes from midnight, unclamped."""
    return (when - day_start).total_seconds() / 60.0


def _clamp_minutes(value: float) -> float:
    return max(0.0, min(float(MINUTES_IN_DAY), value))


def _segment_end(segment: Segment) -> dt.datetime:
    return segment.started_at + dt.timedelta(seconds=segment.duration_s or 0.0)


def _place_key(place: CoarsePlace | None) -> str:
    """What makes two recordings "the same place". Empty for no fix at all.

    The coordinates come first and the name second, which matters more than it
    looks: `describe()` returns "an unnamed place" for every fix that has a
    point but no label, which is the common case while nothing reverse-
    geocodes. Keying on the name would make two genuinely different places
    one, merging an afternoon at the office with an evening somewhere else
    into a single arc. The grid is already coarse - 3dp, about 110m - so this
    is as precise as the key can get.
    """
    if place is None:
        return ""
    if place.has_point:
        return f"{place.lat},{place.lon}"
    return normalise(place.describe())


def _pick_highlights(
    rows: list[Utterance], day_start: dt.datetime
) -> list[DayMoment]:
    """A few sentences that say what was going on.

    Actionable first - a commitment is what the user came looking for - then
    the longest remaining sentences, which carry more than "yeah, sure" does.
    The result is chronological, because it is read as a sequence.
    """
    substantial = [
        row for row in rows if len(row.text.strip()) >= MIN_HIGHLIGHT_CHARS
    ]
    pool = substantial or rows

    def rank(row: Utterance) -> tuple[int, int]:
        actionable = (
            0 if (row.act is not None and row.act in ACTIONABLE_ACTS) else 1
        )
        return (actionable, -len(row.text))

    chosen = sorted(pool, key=rank)[:HIGHLIGHTS_PER_ARC]
    chosen.sort(key=lambda row: row.started_at)
    return [
        DayMoment(
            utterance_id=row.id,
            at_min=_clamp_minutes(_to_minutes(row.started_at, day_start)),
            text=row.text.strip(),
            act=row.act.value if row.act else None,
        )
        for row in chosen
    ]


#: Acts worth a node on a Lifeline branch. Suggestions and questions are
#: not things that happened.
LIFELINE_ACTS = {"commitment", "decision", "assignment", "requirement"}
#: An unrecorded stretch this long or longer is drawn as a gap.
LIFELINE_GAP = dt.timedelta(minutes=20)
#: The Life view goes back at most this far (ten years of days).
MAX_LIFE_DAYS = 3650


class DayService:
    """One day, assembled from segments, utterances, sessions and tasks."""

    def __init__(
        self,
        *,
        sessions: Repository[Session],
        segments: Repository[Segment],
        utterances: Repository[Utterance],
        tasks: Repository[Task],
        analyses: Repository[ConversationAnalysis] | None = None,
        people: PersonService | None = None,
    ) -> None:
        self._people = people
        self._sessions = sessions
        self._segments = segments
        self._utterances = utterances
        self._tasks = tasks
        # Optional so existing callers that only draw the ring keep working;
        # `recap` is the only thing that needs it.
        self._analyses = analyses

    async def ring(
        self,
        *,
        user_id: str,
        tz: str,
        date: dt.date | None = None,
        now: dt.datetime | None = None,
    ) -> DayRing:
        zone = ZoneInfo(validate_timezone(tz))
        moment = (now or utc_now()).astimezone(zone)
        target = date or moment.date()
        day_start, day_end = _day_bounds(target, tz)

        segments = await self._segments_in(user_id, day_start, day_end)
        arcs = await self._build_arcs(segments, day_start, day_end, user_id)

        ring = DayRing(
            date=target,
            tz=tz,
            is_today=(target == moment.date()),
            arcs=arcs,
            places=_roll_up_places(arcs),
            people=_roll_up_people(arcs, await self._participant_index(user_id)),
            plans=await self._plans(user_id, target),
            recorded_s=round(sum(arc.wall_s for arc in arcs), 1),
            talk_s=round(sum(arc.talk_s for arc in arcs), 1),
            session_count=len({arc.session_id for arc in arcs}),
            first_min=min((arc.start_min for arc in arcs), default=None),
            last_min=max((arc.end_min for arc in arcs), default=None),
        )
        if ring.is_today:
            ring.now_min = _clamp_minutes(_to_minutes(moment, day_start))
        return ring

    async def days(
        self,
        *,
        user_id: str,
        tz: str,
        limit: int = 14,
        now: dt.datetime | None = None,
    ) -> list[DaySummary]:
        """The last `limit` local days, newest first.

        Includes days with nothing on them, deliberately. A strip that showed
        only the days with data would hide the thing the user most needs to
        know, which is that yesterday is missing.
        """
        zone = ZoneInfo(validate_timezone(tz))
        today = (now or utc_now()).astimezone(zone).date()
        earliest = today - dt.timedelta(days=max(0, limit - 1))
        window_start, _ = _day_bounds(earliest, tz)
        _, window_end = _day_bounds(today, tz)

        segments = await self._segments_in(user_id, window_start, window_end)
        by_day: dict[dt.date, list[Segment]] = defaultdict(list)
        for segment in segments:
            by_day[segment.started_at.astimezone(zone).date()].append(segment)

        out: list[DaySummary] = []
        for offset in range(max(1, limit)):
            day = today - dt.timedelta(days=offset)
            rows = by_day.get(day, [])
            places: list[str] = []
            for segment in rows:
                if segment.place is None:
                    continue
                name = segment.place.describe()
                if name and name not in places:
                    places.append(name)
            out.append(
                DaySummary(
                    date=day,
                    recorded_s=round(sum(r.duration_s or 0.0 for r in rows), 1),
                    session_count=len({r.session_id for r in rows}),
                    place_names=places[:3],
                )
            )
        return out

    async def _my_names(self, user_id: str) -> set[str]:
        if self._people is None:
            return set()
        return {normalise(n) for n in await self._people.self_names(user_id)}

    async def recap(
        self,
        *,
        user_id: str,
        tz: str,
        date: dt.date | None = None,
        now: dt.datetime | None = None,
    ) -> DayRecap:
        """What happened on a day, as opposed to how much was recorded.

        Built from the same arcs as the ring, plus the analyses of the
        conversations those arcs belong to, so the recap cannot claim
        something the day screen does not show.

        Only items whose quote survived verification reach here, because
        they are the only ones stored. Nothing is summarised further: the
        titles are the extractor's own words, and inventing a smoother
        sentence over them is how a recap starts saying things that were
        never said.
        """
        zone = ZoneInfo(validate_timezone(tz))
        target = date or (now or utc_now()).astimezone(zone).date()
        day_start, day_end = _day_bounds(target, tz)

        ring = await self.ring(user_id=user_id, tz=tz, date=target, now=now)
        recap = DayRecap(
            date=target,
            tz=tz,
            conversations=ring.session_count,
            people=[p.name for p in ring.people if p.present],
            places=[p.name for p in ring.places],
            recorded_s=ring.recorded_s,
            talk_s=ring.talk_s,
        )

        session_ids = {arc.session_id for arc in ring.arcs}
        me = await self._my_names(user_id)
        if self._analyses is not None and session_ids:
            sessions = await self._session_index(session_ids)
            for analysis in await self._analyses.list():
                if analysis.session_id not in session_ids:
                    continue
                session = sessions.get(analysis.session_id)
                when = session.started_at if session else day_start
                for item in analysis.items:
                    moment = RecapMoment(
                        session_id=analysis.session_id,
                        when=when,
                        title=item.title,
                        owner=item.owner,
                        act=item.act.value,
                        quote=item.source_quote,
                        due=item.due.date,
                    )
                    mine = _is_mine(item.owner, me)
                    if item.act is SpeechAct.COMMITMENT:
                        (recap.commitments if mine else recap.promised).append(moment)
                    elif item.act is SpeechAct.ASSIGNMENT and mine and me:
                        # Asked OF the user: theirs to do, like a promise.
                        recap.commitments.append(moment)
                    elif item.act is SpeechAct.DECISION:
                        recap.decisions.append(moment)
                    elif item.act is SpeechAct.ASSIGNMENT:
                        recap.asks.append(moment)

        for task in await self._tasks.list(user_id=user_id):
            if day_start <= task.created_at < day_end and task.is_open:
                recap.still_open.append(task.title)

        for bucket in (
            recap.commitments, recap.promised, recap.decisions, recap.asks
        ):
            bucket.sort(key=lambda moment: moment.when)
        return recap

    async def lifeline(
        self,
        *,
        user_id: str,
        tz: str,
        date: dt.date | None = None,
        now: dt.datetime | None = None,
    ) -> LifelineDay:
        """One day as a trunk of time with a branch per conversation.

        A branch spans its session's arcs on this day. A session still open
        today is a live branch even before its first segment arrives, so
        the line starts growing the moment recording starts. Gaps of
        `LIFELINE_GAP` or more between branches are returned, because an
        unrecorded afternoon must look unrecorded, not absent.
        """
        zone = ZoneInfo(validate_timezone(tz))
        moment = (now or utc_now()).astimezone(zone)
        target = date or moment.date()
        day_start, day_end = _day_bounds(target, tz)
        is_today = target == moment.date()
        ring = await self.ring(user_id=user_id, tz=tz, date=target, now=now)

        spans: dict[str, list] = defaultdict(list)
        for arc in ring.arcs:
            spans[arc.session_id].append(arc)
        session_ids = set(spans)
        if is_today:
            for session in await self._sessions.list(user_id=user_id):
                if session.status is SessionStatus.OPEN and day_start <= session.started_at < day_end:
                    session_ids.add(session.id)
        sessions = await self._session_index(session_ids)
        analyses = {}
        if self._analyses is not None and session_ids:
            for analysis in await self._analyses.list():
                if analysis.session_id in session_ids:
                    analyses[analysis.session_id] = analysis

        def at(minutes: float) -> dt.datetime:
            return day_start + dt.timedelta(minutes=minutes)

        branches: list[LifelineBranch] = []
        for sid in session_ids:
            session = sessions.get(sid)
            arcs = spans.get(sid, [])
            live = bool(session and session.status is SessionStatus.OPEN and is_today)
            start = at(min(a.start_min for a in arcs)) if arcs else (
                session.started_at if session else day_start)
            end = at(max(a.end_min for a in arcs)) if arcs else start
            if live:
                end = max(end, moment)
            people: list[str] = []
            for a in arcs:
                for name in a.people:
                    if name not in people:
                        people.append(name)
            place = next((a.place_name for a in arcs if a.place_name), None)
            items: list[LifelineItem] = []
            analysis = analyses.get(sid)
            if analysis is not None:
                for item in analysis.items:
                    if item.act.value in LIFELINE_ACTS:
                        items.append(LifelineItem(
                            act=item.act.value, title=item.title,
                            quote=item.source_quote, owner=item.owner))
            branches.append(LifelineBranch(
                session_id=sid,
                title=(session.title if session else None) or (analysis.title if analysis else None),
                start=start,
                end=end,
                live=live,
                status=(session.status.value if session else "ready"),
                people=people,
                place=place,
                talk_s=round(sum(a.talk_s for a in arcs), 1),
                items=items,
            ))
        branches.sort(key=lambda b: b.start)

        gaps: list[LifelineGap] = []
        for before, after in zip(branches, branches[1:]):
            if after.start - before.end >= LIFELINE_GAP:
                gaps.append(LifelineGap(start=before.end, end=after.start))
        if is_today and branches and not branches[-1].live and moment - branches[-1].end >= LIFELINE_GAP:
            gaps.append(LifelineGap(start=branches[-1].end, end=moment))

        all_items = [i for b in branches for i in b.items]
        me = await self._my_names(user_id)
        return LifelineDay(
            date=target,
            tz=tz,
            is_today=is_today,
            now=moment if is_today else None,
            branches=branches,
            gaps=gaps,
            talks=len(branches),
            talk_s=round(sum(b.talk_s for b in branches), 1),
            promises=sum(
                1
                for i in all_items
                if i.act == SpeechAct.COMMITMENT.value and _is_mine(i.owner, me)
            ),
            decisions=sum(1 for i in all_items if i.act == SpeechAct.DECISION.value),
            asks=sum(1 for i in all_items if i.act == SpeechAct.ASSIGNMENT.value),
            people=[p.name for p in ring.people if p.present],
        )

    async def life(
        self,
        *,
        user_id: str,
        tz: str,
        now: dt.datetime | None = None,
    ) -> LifeSpan:
        """Every day from the first conversation to today, oldest first.

        Empty days are included: the Life view is a calendar of a life, and
        a gap is part of it.
        """
        zone = ZoneInfo(validate_timezone(tz))
        today = (now or utc_now()).astimezone(zone).date()
        sessions = await self._sessions.list(user_id=user_id)
        if not sessions:
            return LifeSpan()
        first = min(s.started_at for s in sessions).astimezone(zone).date()
        first = max(first, today - dt.timedelta(days=MAX_LIFE_DAYS - 1))
        by_day: dict[dt.date, LifeDay] = {}
        session_day: dict[str, dt.date] = {}
        for session in sessions:
            day = session.started_at.astimezone(zone).date()
            if day < first:
                continue
            row = by_day.setdefault(day, LifeDay(date=day))
            row.talks += 1
            row.talk_s += session.duration_s or 0.0
            session_day[session.id] = day
        if self._analyses is not None:
            me = await self._my_names(user_id)
            for analysis in await self._analyses.list():
                day = session_day.get(analysis.session_id)
                if day is not None:
                    by_day[day].promises += sum(
                        1
                        for i in analysis.items
                        if i.act is SpeechAct.COMMITMENT and _is_mine(i.owner, me)
                    )
        out: list[LifeDay] = []
        day = first
        while day <= today:
            row = by_day.get(day, LifeDay(date=day))
            row.talk_s = round(row.talk_s, 1)
            out.append(row)
            day += dt.timedelta(days=1)
        return LifeSpan(first=first, days=out)

    async def review_week(
        self,
        *,
        user_id: str,
        tz: str,
        end: dt.date | None = None,
        now: dt.datetime | None = None,
    ) -> WeeklyReview:
        """Where the week actually went.

        Built from the same arcs the ring draws, so the review and the day
        cannot disagree - a summary that contradicts the screen it came
        from is worse than no summary.

        Reports and does not grade. The user is not told whether their week
        was good; a memory product that editorialises about your life is
        one you stop opening.
        """
        zone = ZoneInfo(validate_timezone(tz))
        last = end or (now or utc_now()).astimezone(zone).date()
        first = last - dt.timedelta(days=6)

        lines: list[DayLine] = []
        people: list[str] = []
        places: list[str] = []
        recorded = talk = 0.0
        conversations = 0

        for offset in range(7):
            day = first + dt.timedelta(days=offset)
            ring = await self.ring(user_id=user_id, tz=tz, date=day, now=now)
            lines.append(
                DayLine(
                    date=day,
                    recorded_s=ring.recorded_s,
                    talk_s=ring.talk_s,
                    conversations=ring.session_count,
                )
            )
            recorded += ring.recorded_s
            talk += ring.talk_s
            conversations += ring.session_count
            for person in ring.people:
                if person.present and person.name not in people:
                    people.append(person.name)
            for place in ring.places:
                if place.name not in places:
                    places.append(place.name)

        window_start, _ = _day_bounds(first, tz)
        _, window_end = _day_bounds(last, tz)
        tasks = [
            task
            for task in await self._tasks.list(user_id=user_id)
            if window_start <= task.created_at < window_end
        ]
        completed = sum(1 for t in tasks if t.status is TaskStatus.DONE)
        still_open = sum(1 for t in tasks if t.is_open)
        overdue = sum(1 for t in tasks if t.is_overdue(last))

        active = [line for line in lines if line.recorded_s > 0]
        busiest = (
            max(active, key=lambda line: line.recorded_s).date
            if active
            else None
        )

        # Said first, because every number above is only as good as what
        # reached the server, and on this hardware that is often not much.
        caveat = ""
        if not active:
            caveat = "Nothing was recorded this week, so there is nothing here to summarise."
        elif len(active) <= 2:
            caveat = (
                f"Only {len(active)} day{'' if len(active) == 1 else 's'} of"
                " this week has any audio, so this covers less than it looks."
            )
        elif recorded < 600:
            caveat = (
                "Under ten minutes was recorded all week. This is a summary"
                " of that, not of your week."
            )

        return WeeklyReview(
            start=first,
            end=last,
            tz=tz,
            days=lines,
            recorded_s=round(recorded, 1),
            talk_s=round(talk, 1),
            conversations=conversations,
            days_with_anything=len(active),
            made=len(tasks),
            completed=completed,
            still_open=still_open,
            overdue=overdue,
            people=people,
            places=places,
            busiest_day=busiest,
            caveat=caveat,
        )

    # --- internals --------------------------------------------------------

    async def _segments_in(
        self, user_id: str, start: dt.datetime, end: dt.datetime
    ) -> list[Segment]:
        """Segments overlapping the window, in order.

        Overlap rather than containment: a segment that began at 23:59 is part
        of both days, and clipping happens when the arc is drawn.
        """
        rows = await self._segments.list(user_id=user_id)
        inside = [
            row for row in rows if row.started_at < end and _segment_end(row) > start
        ]
        inside.sort(key=lambda row: (row.started_at, row.seq))
        return inside

    async def _build_arcs(
        self,
        segments: list[Segment],
        day_start: dt.datetime,
        day_end: dt.datetime,
        user_id: str,
    ) -> list[DayArc]:
        if not segments:
            return []

        runs: list[list[Segment]] = []
        for segment in segments:
            if runs and self._continues(runs[-1], segment):
                runs[-1].append(segment)
            else:
                runs.append([segment])

        # One fetch, then split by time. The index is small and this is a
        # read-only view; a query per arc would be dozens of passes over the
        # same rows.
        all_utterances = await self._utterances.list(user_id=user_id)
        sessions = await self._session_index({s.session_id for s in segments})

        arcs: list[DayArc] = []
        for run in runs:
            arc = self._arc_for(run, all_utterances, sessions, day_start, day_end)
            if arc is not None:
                arcs.append(arc)
        return arcs

    @classmethod
    def _continues(cls, run: list[Segment], current: Segment) -> bool:
        previous = run[-1]
        if previous.session_id != current.session_id:
            return False
        gap = (current.started_at - _segment_end(previous)).total_seconds()
        if gap > ARC_GAP_S:
            return False
        return not cls._moved(run, current)

    @staticmethod
    def _moved(run: list[Segment], current: Segment) -> bool:
        """Whether this segment was recorded somewhere else.

        Compared against the last fix in the run, NOT against the previous
        segment, and an absent fix is never a boundary.

        That asymmetry is the whole rule. A missing fix carries no
        information: indoors the OS drops location constantly, so comparing
        neighbours would shatter one conversation at the office into a dozen
        alternating office/unknown arcs - technically defensible and useless
        to look at. Treating absence as "still there" would be the opposite
        error, inferring a place we were never told.

        So absence does neither. It extends the arc without contributing a
        location, and `place_known_s` records how much of the arc actually
        had a fix, so the UI can say "part of this stretch" rather than
        implying the whole of it.
        """
        if current.place is None:
            return False
        known = next(
            (
                segment.place
                for segment in reversed(run)
                if segment.place is not None
            ),
            None,
        )
        if known is None:
            return False
        return _place_key(known) != _place_key(current.place)

    def _arc_for(
        self,
        run: list[Segment],
        utterances: list[Utterance],
        sessions: dict[str, Session],
        day_start: dt.datetime,
        day_end: dt.datetime,
    ) -> DayArc | None:
        began = run[0].started_at
        ended = max(_segment_end(segment) for segment in run)

        # Clip to the day, and say so rather than letting a truncated arc
        # read as a conversation that stopped at midnight.
        visible_start = max(began, day_start)
        visible_end = min(ended, day_end)
        if visible_end <= visible_start:
            return None

        session = sessions.get(run[0].session_id)
        rows = [
            row
            for row in utterances
            if row.session_id == run[0].session_id
            and row.started_at < visible_end
            and row.ended_at > visible_start
        ]
        rows.sort(key=lambda row: row.started_at)

        wall_s = (visible_end - visible_start).total_seconds()
        # Clipped to the arc, so an utterance straddling the boundary is not
        # counted twice across two arcs.
        talk_s = sum(
            max(
                0.0,
                (
                    min(row.ended_at, visible_end)
                    - max(row.started_at, visible_start)
                ).total_seconds(),
            )
            for row in rows
        )

        acts: dict[str, int] = {}
        for row in rows:
            if row.act is None:
                continue
            acts[row.act.value] = acts.get(row.act.value, 0) + 1

        fix = next(
            (segment.place for segment in run if segment.place is not None), None
        )
        place = fix.describe() if fix is not None else None
        # How much of this stretch actually had a location, so a place
        # established by one fix at the start is not presented as though it
        # were known throughout.
        known_s = sum(
            segment.duration_s or 0.0
            for segment in run
            if segment.place is not None
        )

        people: list[str] = []
        mentioned: list[str] = []
        if session is not None:
            for part in session.participants:
                if part.role is ParticipationRole.SELF:
                    continue
                target = (
                    mentioned if part.role is ParticipationRole.MENTIONED else people
                )
                if part.name not in target:
                    target.append(part.name)

        return DayArc(
            session_id=run[0].session_id,
            start_min=_clamp_minutes(_to_minutes(visible_start, day_start)),
            end_min=_clamp_minutes(_to_minutes(visible_end, day_start)),
            continues_before=began < day_start,
            continues_after=ended > day_end,
            status=session.status if session else SessionStatus.READY,
            title=session.title if session else None,
            place_name=place,
            place_key=_place_key(fix),
            place_known_s=round(min(known_s, wall_s), 1),
            people=people,
            mentioned=mentioned,
            wall_s=round(wall_s, 1),
            talk_s=round(talk_s, 1),
            density=round(min(1.0, talk_s / wall_s) if wall_s > 0 else 0.0, 3),
            utterance_count=len(rows),
            act_counts=acts,
            highlights=_pick_highlights(rows, day_start),
        )

    async def _session_index(self, ids: set[str]) -> dict[str, Session]:
        found: dict[str, Session] = {}
        for session_id in ids:
            session = await self._sessions.get(session_id)
            if session is not None:
                found[session_id] = session
        return found

    async def _participant_index(self, user_id: str) -> dict[str, str]:
        """name -> person_id, so the people roll-up can link through."""
        sessions = await self._sessions.list(user_id=user_id)
        index: dict[str, str] = {}
        for session in sessions:
            for part in session.participants:
                index.setdefault(part.name, part.person_id)
        return index

    async def _plans(self, user_id: str, date: dt.date) -> list[DayPlan]:
        rows = await self._tasks.list(user_id=user_id)
        plans: list[DayPlan] = []
        for task in rows:
            if task.due_date != date:
                continue
            if task.status is TaskStatus.CANCELLED:
                continue
            at_min: float | None = None
            if task.due_time is not None:
                at_min = float(task.due_time.hour * 60 + task.due_time.minute)
            plans.append(
                DayPlan(
                    task_id=task.id,
                    title=task.title,
                    at_min=at_min,
                    owner=task.owner,
                    confident=task.due_resolution is DateResolution.CONFIDENT,
                    done=task.status is TaskStatus.DONE,
                )
            )
        # Timed first and in order; the undated tail is listed beside the dial.
        plans.sort(key=lambda plan: (plan.at_min is None, plan.at_min or 0.0))
        return plans


def _is_mine(owner: str, me: set[str]) -> bool:
    """Whether a promise is the user's. Until we know who they are, every
    promise is taken as theirs, as it always was: hiding one is worse."""
    if owner == OTHER_LABEL:  # a voice known not to be the user's
        return False
    return (
        not me
        or owner in (OWNER_SELF, OWNER_GROUP, OWNER_UNKNOWN, "")
        or normalise(owner) in me
    )


def _roll_up_places(arcs: list[DayArc]) -> list[DayPlace]:
    """Where the day was spent, longest first.

    Arcs with no fix are left out entirely rather than bucketed as "unknown":
    a legend entry for the absence of data would invite reading it as a place.
    """
    totals: dict[str, DayPlace] = {}
    for arc in arcs:
        if not arc.place_name:
            continue
        key = arc.place_key or normalise(arc.place_name)
        entry = totals.get(key)
        if entry is None:
            entry = DayPlace(key=key, name=arc.place_name, minutes=0.0)
            totals[key] = entry
        entry.minutes = round(entry.minutes + arc.wall_s / 60.0, 1)
        entry.arc_count += 1
    return sorted(totals.values(), key=lambda place: place.minutes, reverse=True)


def _roll_up_people(arcs: list[DayArc], ids: dict[str, str]) -> list[DayPerson]:
    """Who the day was spent with, longest first.

    Someone only ever mentioned is kept, marked `present=False`. "Who did I
    talk about today" is a real question and conflating it with "who was
    there" would answer neither.
    """
    totals: dict[str, DayPerson] = {}

    def add(name: str, minutes: float, *, present: bool) -> None:
        entry = totals.get(name)
        if entry is None:
            entry = DayPerson(
                person_id=ids.get(name, ""),
                name=name,
                minutes=0.0,
                present=present,
            )
            totals[name] = entry
        # Having been in the room outranks having been talked about.
        entry.present = entry.present or present
        entry.minutes = round(entry.minutes + minutes, 1)
        entry.arc_count += 1

    for arc in arcs:
        minutes = arc.wall_s / 60.0
        for name in arc.people:
            add(name, minutes, present=True)
        for name in arc.mentioned:
            add(name, minutes, present=False)

    return sorted(totals.values(), key=lambda person: (not person.present, -person.minutes))
