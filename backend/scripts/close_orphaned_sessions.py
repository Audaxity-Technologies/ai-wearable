"""Close sessions that were left open when the app died mid-recording.

    python scripts/close_orphaned_sessions.py --dry-run
    python scripts/close_orphaned_sessions.py --older-than 30

Then restart the backend: `requeue_unfinished` on startup runs the jobs
this enqueues.

## Why these exist

A session is closed by the phone, when the user stops recording or the
energy gate decides the conversation is over. If the app is killed first -
and on ColorOS it is killed, repeatedly, see docs/BACKGROUND_CAPTURE.md -
nobody ever closes it. Finalisation never runs, so analysis never runs,
so the audio is transcribed and then sits there for good.

The first run found eight such sessions. One held nine segments of real
transcribed conversation that had never reached extraction.

`session_idle_timeout_s` in config was meant for this and is still used
nowhere on the server. The device-side idle close added on 2026-11-26
handles the common case, but it cannot help when the process is killed -
only the server can clean that up, and until it does, this script is it.

## The safety rule

A session is only closed when its newest segment is older than
`--older-than` minutes. A recording in progress always has a segment from
the last minute or two, so an active conversation can never be swept up
by this. A session with no segments at all is closed on its own age.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.core.time_utils import utc_now  # noqa: E402
from app.models.domain import Job  # noqa: E402
from app.models.status import JobType, SessionStatus  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Close sessions abandoned in the open state",
    )
    parser.add_argument(
        "--older-than",
        type=int,
        default=30,
        help="Minutes of silence before a session counts as abandoned",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    container = build_container(get_settings())
    sessions = await container.sessions_repo.list()
    segments = await container.segments_repo.list()

    cutoff = utc_now() - timedelta(minutes=args.older_than)
    by_session: dict[str, list] = {}
    for segment in segments:
        by_session.setdefault(segment.session_id, []).append(segment)

    stale = []
    for session in sessions:
        if session.status is not SessionStatus.OPEN:
            continue
        mine = by_session.get(session.id, [])
        # The newest thing we know about this session: its last segment,
        # or its own start if it never got one.
        last = max((s.created_at for s in mine), default=session.started_at)
        if last >= cutoff:
            continue  # Too recent - this may be recording right now.
        stale.append((session, len(mine), last))

    if not stale:
        print("No abandoned sessions. Nothing to do.")
        return 0

    print(f"{len(stale)} session(s) abandoned in the open state:\n")
    for session, count, last in sorted(stale, key=lambda r: r[2]):
        print(
            f"  {session.id[:8]}  {count:>2} segment(s)  "
            f"last activity {last:%Y-%m-%d %H:%M}"
        )
    recoverable = sum(count for _, count, _ in stale if count)
    print(f"\n  {recoverable} segment(s) of audio would reach extraction.")

    if args.dry_run:
        print("\nDry run; nothing changed.")
        return 0

    for session, _count, _last in stale:
        session.status = SessionStatus.QUEUED
        session.closed_at = utc_now()
        session.touch()
        await container.sessions_repo.put(session)
        await container.jobs_repo.put(
            Job(type=JobType.FINALIZE_SESSION, session_id=session.id)
        )

    print(f"\nClosed {len(stale)} session(s) and queued finalisation.")
    print("Restart the backend to run them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
