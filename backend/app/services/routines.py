"""Routines, mined from when, where and with whom conversations happen.

No model is involved. A routine is a count: "Mondays around ten with Manan,
12 times from January to August". Anyone can check it against the list of
conversations it cites, and it can never be a model's mood.

## The rule

For each person and each place, a routine is at least `MIN_OCCURRENCES`
conversations, in at least that many different weeks, on the same weekday
within an hour of the same time. A person or place met at the same time of
day on varying weekdays is a routine without a weekday. Anything rarer than
every `MAX_CADENCE_DAYS` is an occasion, not a routine.

Routines describing the same conversations (a person and the place you meet
them) are merged into one: "with Manan at V-Hub", not two lines.

A routine is *lapsed* once it has gone twice its usual interval unseen. It
is kept: "you used to meet Manan on Mondays, and since September it has
been Tuesdays" is the most useful thing the miner can say.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.models.profile import Routine, RoutineStatus

MIN_OCCURRENCES = 3
#: "Around ten" means within this many hours of the cluster's centre.
HOUR_WINDOW = 1.0
#: Rarer than this is an occasion, not a routine.
MAX_CADENCE_DAYS = 45.0
#: A routine with no fixed weekday must be at least this frequent: "around
#: four in the afternoon, every five weeks, on varying days" is just the
#: afternoons at an office, measured on the bench.
MAX_CADENCE_DAYS_ANY_DAY = 14.0
#: Two candidate routines are one when this share of the smaller one's
#: conversations are also the larger one's.
MERGE_OVERLAP = 0.5
#: A person or place is named in a merged routine when present in at least
#: this share of its conversations.
NAMED_SHARE = 0.5

WEEKDAYS = ("Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays",
            "Saturdays", "Sundays")


@dataclass(frozen=True)
class Occurrence:
    session_id: str
    #: Local time, in the zone the conversation happened in.
    at: dt.datetime
    people: frozenset[str] = frozenset()
    place: str | None = None

    @property
    def hour(self) -> float:
        return self.at.hour + self.at.minute / 60

    @property
    def week(self) -> tuple[int, int]:
        year, week, _ = self.at.isocalendar()
        return year, week


@dataclass
class _Candidate:
    occurrences: list[Occurrence]
    weekday: int | None
    ids: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        self.occurrences.sort(key=lambda o: o.at)
        self.ids = frozenset(o.session_id for o in self.occurrences)


def _hour_clusters(occurrences: list[Occurrence]) -> list[list[Occurrence]]:
    """Greedy: the densest two-hour window first, then the rest."""
    left = sorted(occurrences, key=lambda o: o.hour)
    clusters: list[list[Occurrence]] = []
    while len(left) >= MIN_OCCURRENCES:
        best: list[Occurrence] = []
        for anchor in left:
            window = [o for o in left if abs(o.hour - anchor.hour) <= HOUR_WINDOW]
            if len(window) > len(best):
                best = window
        if len(best) < MIN_OCCURRENCES:
            break
        clusters.append(best)
        taken = {o.session_id for o in best}
        left = [o for o in left if o.session_id not in taken]
    return clusters


def _enough(occurrences: list[Occurrence]) -> bool:
    return (
        len(occurrences) >= MIN_OCCURRENCES
        and len({o.week for o in occurrences}) >= MIN_OCCURRENCES
    )


def _candidates(occurrences: Iterable[Occurrence]) -> list[_Candidate]:
    by_subject: dict[tuple[str, str], list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        for person in occurrence.people:
            by_subject[("person", person)].append(occurrence)
        if occurrence.place:
            by_subject[("place", occurrence.place)].append(occurrence)

    found: list[_Candidate] = []
    for group in by_subject.values():
        if len(group) < MIN_OCCURRENCES:
            continue
        weekly: set[str] = set()
        by_day: dict[int, list[Occurrence]] = defaultdict(list)
        for occurrence in group:
            by_day[occurrence.at.weekday()].append(occurrence)
        for weekday, day_group in by_day.items():
            for cluster in _hour_clusters(day_group):
                if _enough(cluster):
                    found.append(_Candidate(cluster, weekday))
                    weekly |= {o.session_id for o in cluster}
        # Same time of day, varying weekday - from what no weekly routine
        # already explains.
        rest = [o for o in group if o.session_id not in weekly]
        for cluster in _hour_clusters(rest):
            if _enough(cluster) and len({o.at.weekday() for o in cluster}) >= 2:
                found.append(_Candidate(cluster, None))
    return found


def _merge(candidates: list[_Candidate]) -> list[_Candidate]:
    merged: list[_Candidate] = []
    for candidate in sorted(candidates, key=lambda c: -len(c.ids)):
        for kept in merged:
            if kept.weekday != candidate.weekday:
                continue
            overlap = len(kept.ids & candidate.ids) / min(len(kept.ids), len(candidate.ids))
            if overlap >= MERGE_OVERLAP:
                extra = [o for o in candidate.occurrences if o.session_id not in kept.ids]
                kept.occurrences.extend(extra)
                kept.__post_init__()
                break
        else:
            merged.append(candidate)
    return merged


def _clock(hour: float) -> str:
    minutes = int(round(hour * 60 / 15) * 15)
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def _span(first: dt.datetime, last: dt.datetime) -> str:
    if (first.year, first.month) == (last.year, last.month):
        return f"in {first:%B %Y}"
    if first.year == last.year:
        return f"from {first:%B} to {last:%B %Y}"
    return f"from {first:%B %Y} to {last:%B %Y}"


def _how_often(regularity: float, cadence: float, weekday: int | None) -> str:
    if weekday is not None:
        if regularity >= 0.75:
            return "almost every week"
        if regularity >= 0.5:
            return "most weeks"
        return "some weeks"
    if cadence <= 10:
        return "about weekly"
    return f"about every {round(cadence / 7)} weeks"


def mine_routines(
    occurrences: Iterable[Occurrence],
    *,
    user_id: str,
    tz: str,
    now: dt.datetime,
) -> list[Routine]:
    """Every routine the records show, most recent first."""
    routines: list[Routine] = []
    for candidate in _merge(_candidates(list(occurrences))):
        occs = candidate.occurrences
        total = len(occs)
        people_count = Counter(p for o in occs for p in o.people)
        place_count = Counter(o.place for o in occs if o.place)
        people = sorted(p for p, n in people_count.items() if n / total >= NAMED_SHARE)
        place = next(
            (p for p, n in place_count.most_common(1) if n / total >= NAMED_SHARE), None
        )
        gaps = [
            (b.at - a.at).total_seconds() / 86400 for a, b in zip(occs, occs[1:], strict=False)
        ]
        cadence = statistics.median(gaps) if gaps else 7.0
        if cadence > (
            MAX_CADENCE_DAYS if candidate.weekday is not None else MAX_CADENCE_DAYS_ANY_DAY
        ):
            continue
        first, last = occs[0].at, occs[-1].at
        weeks = (last.date() - first.date()).days // 7 + 1
        regularity = min(1.0, len({o.week for o in occs}) / weeks)
        hour = statistics.median(o.hour for o in occs)
        local_now = now.astimezone(last.tzinfo) if last.tzinfo else now
        lapsed = (local_now - last).days > 2 * max(cadence, 7.0)

        next_expected = None
        if not lapsed:
            if candidate.weekday is not None:
                days = (candidate.weekday - local_now.weekday()) % 7
                day = local_now.date() + dt.timedelta(days=days)
                at = dt.datetime.combine(
                    day, dt.time(int(hour), int(hour % 1 * 60)), tzinfo=last.tzinfo
                )
                next_expected = at if at > local_now else at + dt.timedelta(days=7)
            else:
                next_expected = last + dt.timedelta(days=cadence)

        when = (
            f"{WEEKDAYS[candidate.weekday]} around {_clock(hour)}"
            if candidate.weekday is not None
            else f"Around {_clock(hour)}, on varying days"
        )
        who = f" with {', '.join(people)}" if people else ""
        where = f" at {place}" if place else ""
        # A routine that moved: places with at least two meetings, in the
        # order they started, when they follow one another.
        moved = [p for p, _ in sorted(
            ((p, min(o.at for o in occs if o.place == p)) for p, n in place_count.items() if n >= 2),
            key=lambda pair: pair[1],
        )]
        if len(moved) > 1:
            since = min(o.at for o in occs if o.place == moved[-1])
            where = f" at {', then '.join(moved[:-1])}, then {moved[-1]} from {since:%B}"
        description = (
            f"{when}{who}{where}, {_how_often(regularity, cadence, candidate.weekday)} "
            f"{_span(first, last)} ({total} conversations)"
        )
        if lapsed:
            description += f"; not since {last.day} {last:%B}"

        key = "|".join([
            ",".join(people), place or "", str(candidate.weekday), str(int(hour)),
        ])
        routines.append(Routine(
            id=f"rt-{hashlib.blake2b(f'{user_id}|{key}'.encode(), digest_size=8).hexdigest()}",
            user_id=user_id, key=key, people=people, place=place,
            weekday=candidate.weekday, hour=round(hour, 2), tz=tz,
            cadence_days=round(cadence, 1), regularity=round(regularity, 2),
            occurrences=total, first_seen=first, last_seen=last,
            next_expected=next_expected,
            status=RoutineStatus.LAPSED if lapsed else RoutineStatus.ACTIVE,
            description=description,
            session_ids=[o.session_id for o in occs],
        ))
    # A routine that replaced another: same people, a different weekday,
    # starting about when the old one stopped. "Since September it has been
    # Tuesdays" is the change the person most needs told.
    for new in routines:
        if new.status is not RoutineStatus.ACTIVE or new.weekday is None or not new.people:
            continue
        for old in routines:
            if (
                old.status is RoutineStatus.LAPSED and old.people == new.people
                and old.weekday is not None and old.weekday != new.weekday
                and abs((new.first_seen - old.last_seen).days) <= 6 * 7
            ):
                new.description += (
                    f"; before that, {WEEKDAYS[old.weekday]} until {old.last_seen:%B}"
                )
                break
    routines.sort(key=lambda r: r.last_seen, reverse=True)
    return routines
