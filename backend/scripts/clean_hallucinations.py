"""Blank transcripts that Whisper invented from silence.

    python scripts/clean_hallucinations.py --dry-run     # show, change nothing
    python scripts/clean_hallucinations.py               # blank them
    python scripts/clean_hallucinations.py --session 6c2e58ba

The pipeline now discards these as they arrive. This is for segments that
were transcribed before that filter existed, so an existing session is not
left carrying fabricated sentences into extraction.

## Why this is safe to run

It only ever sets `text` to empty, and only when the WHOLE transcript is
stock filler - never a substring (see `services/transcription/hallucination`).
The audio blob is untouched, so anything blanked here can be recovered by
re-running transcription on that segment.

The segment stays TRANSCRIBED. It was captured and processed successfully
and contained no speech; that is "silent", not "failed", and the capture
receipt depends on telling those apart.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.services.transcription import hallucination  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Blank invented transcripts on already-stored segments",
    )
    parser.add_argument("--session", help="Only this session id, or a prefix")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be blanked and change nothing",
    )
    args = parser.parse_args()

    container = build_container(get_settings())
    segments = await container.segments_repo.list()

    if args.session:
        segments = [
            s for s in segments if s.session_id.startswith(args.session)
        ]

    suspect = [s for s in segments if hallucination.is_hallucinated(s.text)]
    if not suspect:
        print("Nothing invented. Nothing to do.")
        return 0

    print(f"{len(suspect)} segment(s) hold invented filler:\n")
    for segment in sorted(suspect, key=lambda s: (s.session_id, s.seq)):
        print(
            f"  {segment.session_id[:8]} seq={segment.seq:<3} "
            f"{segment.language or '?':<12} {segment.text.strip()!r}"
        )

    if args.dry_run:
        print("\nDry run; nothing changed.")
        return 0

    for segment in suspect:
        segment.text = ""
        segment.spans = []
        segment.touch()
        await container.segments_repo.put(segment)

    print(f"\nBlanked {len(suspect)} segment(s). The audio is untouched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
