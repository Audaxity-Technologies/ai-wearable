"""Copy the JSON store into Postgres.

    python scripts/migrate_to_postgres.py --dry-run
    python scripts/migrate_to_postgres.py

Then set STORAGE_BACKEND=postgres (and VECTOR_BACKEND=pgvector) in .env and
restart. Run deliberately, like `encrypt_at_rest`, never on start-up.

- **Safe to run twice.** Each record goes in with `add_if_absent`: one
  already there is left alone, so a stopped run is finished by running it
  again.
- **The JSON files are not touched.** They stay as the backup until you
  delete them; switching the setting back returns to them as they were.
- **Order is kept.** Records are copied in each file's order, which is the
  order lists come back in.
- **Vectors are not copied.** They are derived: the pgvector index embeds
  what it is missing on the first question, as the file index does after a
  lost file.
- Both sides use the same ENCRYPTION_KEY: a record is opened from the file
  and sealed again with its owner's key on the way in.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.repositories.postgres import import_json  # noqa: E402
from app.services.llm.fake_driver import FakeLLMDriver  # noqa: E402
from app.services.transcription.fake_driver import FakeTranscriptionDriver  # noqa: E402


async def main(dry_run: bool) -> int:
    base = Settings()
    if not base.database_url:
        print("DATABASE_URL is not set: run scripts/setup_postgres.py first.")
        return 1
    # No model calls are made; fakes keep the build from needing any key.
    quiet = {"driver": FakeTranscriptionDriver(), "llm": FakeLLMDriver()}
    source = build_container(
        base.model_copy(update={"storage_backend": "json", "vector_backend": "file",
                                "embedding_provider": "none"}), **quiet)
    target = build_container(
        base.model_copy(update={"storage_backend": "postgres", "vector_backend": "file",
                                "embedding_provider": "none"}), **quiet)
    assert target.postgres is not None
    ok, detail = await target.postgres.readiness()
    if not ok:
        print(f"Cannot reach Postgres: {detail}")
        return 1
    print(f"From {base.store_dir} to {detail}")
    total = 0
    for name, repo in source.collections.items():
        n = await repo.count()
        total += n
        print(f"  {name:<18} {n:>6} records")
    if dry_run:
        print(f"{total} records would be copied. Nothing was written.")
        return 0
    copied = await import_json(target.postgres, {
        name: (repo, target.collections[name]) for name, repo in source.collections.items()
    })
    fresh = sum(copied.values())
    print(f"Copied {fresh} new records ({total - fresh} were already there).")
    for name, repo in source.collections.items():
        have = await target.collections[name].count()
        want = await repo.count()
        if have < want:
            print(f"  MISSING in {name}: {want - have}")
            return 1
    print("Every collection has at least as many records in Postgres as in JSON.")
    await target.postgres.close()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    sys.exit(asyncio.run(main(parser.parse_args().dry_run)))
