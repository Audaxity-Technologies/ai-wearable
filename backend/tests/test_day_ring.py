"""The day ring: coverage, places, and the gaps between them.

What these cover is the small set of claims the ring makes that a session
list cannot, and that would be wrong in a way nobody would notice:

- an arc breaks where the recording actually stopped
- an arc breaks where the user actually moved
- minutes are LOCAL minutes, which is the one easy thing to get backwards
- an empty day is an empty day, not an error and not a blank that looks
  like a failure

The last one matters most on this hardware: with background capture
unreliable, a day with nothing on it is the common case, and a ring that
cannot say so honestly is worse than no ring.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.container import Container
from app.models.analysis import DateResolution, SpeechAct
from app.models.domain import Participation, ParticipationRole, Segment, Session
from app.models.places import CoarsePlace
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.services.day import DayService

pytestmark = pytest.mark.anyio

TZ = "Asia/Kolkata"
#: 2026-11-26 09:00 local == 03:30 UTC. Chosen because the offset is not a
#: whole number of hours, so a UTC/local mix-up cannot pass by coincidence.
DAY = dt.date(2026, 11, 26)
USER = "dev-user"


def at(hour: int, minute: int = 0) -> dt.datetime:
    """A local wall-clock time on the test day, as UTC."""
    local = dt.datetime(
        DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30))
    )
    return local.astimezone(dt.UTC)


@pytest.fixture
def service(container: Container) -> DayService:
    return container.day_service


async def seed_session(
    container: Container, *, session_id: str = "s1", participants=()
) -> Session:
    session = Session(
        id=session_id, user_id=USER, tz=TZ, started_at=at(9), title=None
    )
    session.participants = list(participants)
    await container.sessions_repo.put(session)
    return session


async def seed_segment(
    container: Container,
    *,
    seq: int,
    start: dt.datetime,
    duration_s: float = 60.0,
    session_id: str = "s1",
    place: CoarsePlace | None = None,
) -> Segment:
    segment = Segment(
        session_id=session_id,
        user_id=USER,
        seq=seq,
        started_at=start,
        duration_s=duration_s,
        mime_type="audio/wav",
        size_bytes=1024,
        blob_key=f"{session_id}/{seq}",
        place=place,
    )
    await container.segments_repo.put(segment)
    return segment


async def seed_utterance(
    container: Container,
    *,
    start: dt.datetime,
    seconds: float,
    text: str,
    session_id: str = "s1",
    act: SpeechAct | None = None,
) -> Utterance:
    row = Utterance(
        user_id=USER,
        session_id=session_id,
        segment_id="seg",
        seq=0,
        text=text,
        started_at=start,
        ended_at=start + dt.timedelta(seconds=seconds),
        act=act,
    )
    await container.utterances_repo.put(row)
    return row


# --- the day's shape ------------------------------------------------------


async def test_minutes_are_local_not_utc(
    container: Container, service: DayService
) -> None:
    """09:00 in Kolkata is minute 540, not minute 210.

    The offset here is deliberately not a whole hour, so a test that passed
    on UTC arithmetic by accident cannot pass on this one.
    """
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9), duration_s=60)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 1
    assert ring.arcs[0].start_min == pytest.approx(540.0)
    assert ring.arcs[0].end_min == pytest.approx(541.0)


async def test_consecutive_segments_are_one_arc(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=60)
    await seed_segment(container, seq=1, start=at(9, 1), duration_s=60)
    await seed_segment(container, seq=2, start=at(9, 2), duration_s=60)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 1
    assert ring.arcs[0].wall_s == pytest.approx(180.0)


async def test_one_skipped_quiet_segment_does_not_break_the_arc(
    container: Container, service: DayService
) -> None:
    # The phone drops quiet audio before uploading, so a minute-long hole in
    # the middle of a conversation is routine and not a gap in the day.
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=60)
    await seed_segment(container, seq=2, start=at(9, 2), duration_s=60)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 1


async def test_a_long_silence_splits_the_arc(
    container: Container, service: DayService
) -> None:
    """The honesty property: a gap in the recording is drawn as a gap.

    Filling it in would be the app claiming coverage it does not have -
    which on this phone is exactly what happens when the OS freezes it, and
    exactly what the user needs to see.
    """
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=60)
    await seed_segment(container, seq=1, start=at(9, 30), duration_s=60)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 2
    assert ring.arcs[0].end_min == pytest.approx(541.0)
    assert ring.arcs[1].start_min == pytest.approx(570.0)
    # Recorded time is the audio, never the span it was spread over.
    assert ring.recorded_s == pytest.approx(120.0)


async def test_moving_splits_the_arc(
    container: Container, service: DayService
) -> None:
    office = CoarsePlace(lat=28.524, lon=77.186, label="office")
    cafe = CoarsePlace(lat=28.551, lon=77.219, label="cafe")
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), place=office)
    await seed_segment(container, seq=1, start=at(9, 1), place=cafe)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert [arc.place_name for arc in ring.arcs] == ["office", "cafe"]


async def test_two_unnamed_places_are_still_two_places(
    container: Container, service: DayService
) -> None:
    """`describe()` calls every un-geocoded fix "an unnamed place".

    Keying the split on that name would merge a morning in one place with an
    afternoon in another and draw the day as though it never moved.
    """
    here = CoarsePlace(lat=28.524, lon=77.186)
    there = CoarsePlace(lat=28.551, lon=77.219)
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), place=here)
    await seed_segment(container, seq=1, start=at(9, 1), place=there)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 2
    assert ring.arcs[0].place_key != ring.arcs[1].place_key
    # And the legend groups the same way the arcs split.
    assert len(ring.places) == 2


async def test_the_location_sensor_dropping_out_is_not_a_move(
    container: Container, service: DayService
) -> None:
    """A missing fix is not a boundary.

    Indoors the OS drops location constantly. Splitting on every dropout
    would shatter one conversation at the office into a dozen alternating
    office/unknown arcs - correct in the narrowest sense and useless to look
    at. So the arc continues, and `place_known_s` carries how much of it was
    actually covered so the label can be qualified.
    """
    office = CoarsePlace(lat=28.524, lon=77.186, label="office")
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=60, place=office)
    await seed_segment(container, seq=1, start=at(9, 1), duration_s=60, place=None)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 1
    assert ring.arcs[0].place_name == "office"
    # Half the stretch had a fix, and the ring says so rather than implying
    # the office was known throughout.
    assert ring.arcs[0].place_known_s == pytest.approx(60.0)
    assert ring.arcs[0].wall_s == pytest.approx(120.0)


async def test_a_move_after_a_dropout_is_still_a_move(
    container: Container, service: DayService
) -> None:
    """The place is compared against the last KNOWN fix, not the neighbour.

    Without that, one unlocated segment in the middle would hide the move
    entirely: office -> nothing -> cafe would read as one long arc at the
    office, which is the app inventing a location for the cafe half.
    """
    office = CoarsePlace(lat=28.524, lon=77.186, label="office")
    cafe = CoarsePlace(lat=28.551, lon=77.219, label="cafe")
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), place=office)
    await seed_segment(container, seq=1, start=at(9, 1), place=None)
    await seed_segment(container, seq=2, start=at(9, 2), place=cafe)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert [arc.place_name for arc in ring.arcs] == ["office", "cafe"]


async def test_separate_sessions_are_separate_arcs(
    container: Container, service: DayService
) -> None:
    await seed_session(container, session_id="s1")
    await seed_session(container, session_id="s2")
    await seed_segment(container, seq=0, start=at(9, 0), session_id="s1")
    await seed_segment(container, seq=0, start=at(9, 1), session_id="s2")

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 2
    assert ring.session_count == 2


# --- what was going on ---------------------------------------------------


async def test_density_is_speech_over_wall_clock(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=100)
    await seed_utterance(
        container, start=at(9, 0), seconds=25, text="a sentence worth keeping here"
    )

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert ring.arcs[0].density == pytest.approx(0.25)
    assert ring.talk_s == pytest.approx(25.0)


async def test_talk_is_not_counted_twice_across_two_arcs(
    container: Container, service: DayService
) -> None:
    """Both arcs belong to one session, so a naive join would give each of
    them all of that session's speech and report a day busier than it was."""
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=60)
    await seed_segment(container, seq=1, start=at(10, 0), duration_s=60)
    await seed_utterance(
        container, start=at(9, 0), seconds=30, text="said in the first stretch"
    )
    await seed_utterance(
        container, start=at(10, 0), seconds=30, text="said in the second stretch"
    )

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.arcs) == 2
    assert [arc.utterance_count for arc in ring.arcs] == [1, 1]
    assert ring.talk_s == pytest.approx(60.0)


async def test_highlights_put_a_commitment_first(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=300)
    await seed_utterance(
        container,
        start=at(9, 1),
        seconds=5,
        text="the weather has been quite strange this whole week",
    )
    await seed_utterance(
        container,
        start=at(9, 2),
        seconds=5,
        text="I will send the signed contract over tonight",
        act=SpeechAct.COMMITMENT,
    )

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)
    highlights = ring.arcs[0].highlights

    assert len(highlights) == 2
    # Chronological in the result, so it reads as a sequence...
    assert highlights[0].at_min < highlights[1].at_min
    # ...but the commitment is the one that survives a cut.
    assert any(h.act == "commitment" for h in highlights)
    assert ring.arcs[0].act_counts == {"commitment": 1}


async def test_who_was_there_is_separate_from_who_was_discussed(
    container: Container, service: DayService
) -> None:
    await seed_session(
        container,
        participants=[
            Participation(person_id="p1", name="Pulkit"),
            Participation(
                person_id="p2", name="Priya", role=ParticipationRole.MENTIONED
            ),
            Participation(person_id="me", name="Me", role=ParticipationRole.SELF),
        ],
    )
    await seed_segment(container, seq=0, start=at(9, 0))

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert ring.arcs[0].people == ["Pulkit"]
    assert ring.arcs[0].mentioned == ["Priya"]
    # The account holder is not "someone you were with".
    assert [p.name for p in ring.people] == ["Pulkit", "Priya"]
    assert [p.present for p in ring.people] == [True, False]


# --- edges ---------------------------------------------------------------


async def test_an_empty_day_is_an_empty_ring(
    container: Container, service: DayService
) -> None:
    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert ring.arcs == []
    assert ring.recorded_s == 0.0
    # None rather than 0: minute zero is midnight, and an empty day must not
    # claim a recording there.
    assert ring.first_min is None
    assert ring.last_min is None


async def test_a_recording_across_midnight_is_clipped_and_says_so(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    # 23:40 local, running 40 minutes into the next day.
    await seed_segment(container, seq=0, start=at(23, 40), duration_s=40 * 60)

    today = await service.ring(user_id=USER, tz=TZ, date=DAY)
    tomorrow = await service.ring(
        user_id=USER, tz=TZ, date=DAY + dt.timedelta(days=1)
    )

    assert today.arcs[0].end_min == pytest.approx(1440.0)
    assert today.arcs[0].continues_after is True
    assert today.arcs[0].continues_before is False

    assert tomorrow.arcs[0].start_min == pytest.approx(0.0)
    assert tomorrow.arcs[0].end_min == pytest.approx(20.0)
    assert tomorrow.arcs[0].continues_before is True


async def test_another_users_day_is_not_visible(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0))

    ring = await service.ring(user_id="somebody-else", tz=TZ, date=DAY)

    assert ring.arcs == []


async def test_now_is_marked_only_on_today(
    container: Container, service: DayService
) -> None:
    now = at(14, 30)

    today = await service.ring(user_id=USER, tz=TZ, now=now)
    other = await service.ring(user_id=USER, tz=TZ, date=DAY - dt.timedelta(days=3), now=now)

    assert today.is_today is True
    assert today.now_min == pytest.approx(870.0)
    assert other.is_today is False
    assert other.now_min is None


# --- what is lined up ----------------------------------------------------


async def test_a_timed_commitment_lands_on_the_dial(
    container: Container, service: DayService
) -> None:
    await container.tasks_repo.put(
        Task(
            user_id=USER,
            session_id="s1",
            tz=TZ,
            title="Interview",
            owner="me",
            act=SpeechAct.COMMITMENT,
            due_date=DAY,
            due_time=dt.time(17, 0),
            due_resolution=DateResolution.CONFIDENT,
        )
    )

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert len(ring.plans) == 1
    assert ring.plans[0].at_min == pytest.approx(1020.0)
    assert ring.plans[0].confident is True


async def test_an_ambiguous_time_is_reported_as_ambiguous(
    container: Container, service: DayService
) -> None:
    # "kal paanch baje" is five o'clock, but which five? A dial that placed
    # it at 05:00 would be a dawn alarm for an evening appointment.
    await container.tasks_repo.put(
        Task(
            user_id=USER,
            session_id="s1",
            tz=TZ,
            title="Interview",
            owner="me",
            act=SpeechAct.COMMITMENT,
            due_date=DAY,
            due_time=dt.time(5, 0),
            due_resolution=DateResolution.AMBIGUOUS,
        )
    )

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert ring.plans[0].confident is False


async def test_a_commitment_with_no_time_has_no_minute(
    container: Container, service: DayService
) -> None:
    await container.tasks_repo.put(
        Task(
            user_id=USER,
            session_id="s1",
            tz=TZ,
            title="Call the bank",
            owner="me",
            act=SpeechAct.COMMITMENT,
            due_date=DAY,
            due_resolution=DateResolution.CONFIDENT,
        )
    )

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)

    assert ring.plans[0].at_min is None


# --- the date strip ------------------------------------------------------


async def test_the_strip_includes_days_with_nothing_on_them(
    container: Container, service: DayService
) -> None:
    """The gap is the information.

    A strip that listed only days with recordings would quietly hide the
    fact that yesterday is missing, which is the single thing the user most
    needs to know while background capture is unreliable.
    """
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=120)

    days = await service.days(user_id=USER, tz=TZ, limit=5, now=at(12, 0))

    assert [d.date for d in days] == [
        DAY - dt.timedelta(days=offset) for offset in range(5)
    ]
    assert days[0].recorded_s == pytest.approx(120.0)
    assert all(d.recorded_s == 0.0 for d in days[1:])


# --- over HTTP -----------------------------------------------------------


async def test_the_endpoint_answers_for_a_named_day(client, container) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9, 0), duration_s=60)

    response = await client.get(
        "/v1/day", params={"date": DAY.isoformat(), "tz": TZ}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == DAY.isoformat()
    assert len(body["arcs"]) == 1
    assert body["arcs"][0]["start_min"] == pytest.approx(540.0)


async def test_an_unknown_timezone_is_refused_not_guessed(client) -> None:
    response = await client.get("/v1/day", params={"tz": "Mars/Olympus"})
    assert response.status_code in (400, 422), response.text


async def test_the_strip_endpoint_answers(client) -> None:
    response = await client.get("/v1/day/days", params={"limit": 3, "tz": TZ})

    assert response.status_code == 200, response.text
    assert len(response.json()["days"]) == 3
