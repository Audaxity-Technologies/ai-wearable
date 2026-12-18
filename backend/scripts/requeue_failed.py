"""Re-run pipeline work that failed for a reason that has since gone away.

    python scripts/requeue_failed.py --dry-run     # what would be retried
    python scripts/requeue_failed.py               # reset them to pending
    python scripts/requeue_failed.py --session 71255125

Then restart the backend: `requeue_unfinished` on startup picks up everything
left PENDING, so the reset is all this script has to do.

## Why this exists

The pipeline retries a failed job three times, two seconds apart, doubling.
That is the right policy for the failure it was written for - a momentary
429 from Groq when two segments land in the same minute, which clears in
seconds.

It is the wrong policy for a *daily* cap. The free tier allows 28,800
audio-seconds a day, and once that is spent every request is refused until
the quota resets. Three attempts across six seconds all fail, the job goes
to FAILED, and nothing ever looks at it again.

The audio is not lost. Segments are uploaded before the phone deletes its
copy, and the server never deletes a blob - so a day that hit the cap is
fully recoverable. It just needs somebody to say "try again", and before
this script there was no way to say it short of editing jobs.json by hand.

## What it does not do

It does not distinguish a transient failure from a permanent one. A segment
that failed because the audio is corrupt will fail again, consume three more
attempts and return to FAILED - wasted work, but not harmful. The errors are
printed so you can see which kind you have before running it for real.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.models.status import JobStatus, JobType, SessionStatus  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reset failed pipeline jobs so a restart retries them",
    )
    parser.add_argument(
        "--session",
        help="Only this session (an id, or a unique prefix of one)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be retried and change nothing",
    )
    args = parser.parse_args()

    container = build_container(get_settings())
    jobs = await container.jobs_repo.list()
    failed = [job for job in jobs if job.status is JobStatus.FAILED]

    if args.session:
        failed = [
            job for job in failed if job.session_id.startswith(args.session)
        ]

    if not failed:
        print("Nothing failed. Nothing to do.")
        return 0

    # Printed before anything is changed, because the decision of whether to
    # retry at all depends on which error it was.
    reasons = Counter(
        (job.last_error or "unknown").split("\n")[0][:90] for job in failed
    )
    print(f"{len(failed)} failed job(s):\n")
    for reason, count in reasons.most_common():
        print(f"  {count:>4} x {reason}")
    print()

    by_type = Counter(job.type.value for job in failed)
    print("  by type: " + ", ".join(f"{k}={v}" for k, v in by_type.items()))
    sessions = {job.session_id for job in failed}
    print(f"  across {len(sessions)} session(s)")

    if args.dry_run:
        print("\nDry run; nothing changed.")
        return 0

    # A session left in ANALYZING would make the retried analysis a silent
    # no-op - the stage's own guard clause returns early - so the session has
    # to be rewound alongside the job, exactly as the pipeline's own retry
    # path does it.
    rewound = 0
    for session_id in sorted(
        {
            job.session_id
            for job in failed
            if job.type is JobType.ANALYZE_SESSION
        }
    ):
        session = await container.sessions_repo.get(session_id)
        if session is not None and session.status is SessionStatus.ANALYZING:
            session.status = SessionStatus.TRANSCRIBED
            session.touch()
            await container.sessions_repo.put(session)
            rewound += 1

    for job in failed:
        job.status = JobStatus.PENDING
        # Reset, not decremented: the attempts budget is per-cause, and the
        # cause this script exists for has gone away. Leaving them at 3 would
        # make the job fail permanently on its first new error.
        job.attempts = 0
        job.finished_at = None
        job.touch()
        await container.jobs_repo.put(job)

    print(f"\nReset {len(failed)} job(s) to pending.")
    if rewound:
        print(f"Rewound {rewound} session(s) from analyzing to transcribed.")
    print("Restart the backend to run them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
