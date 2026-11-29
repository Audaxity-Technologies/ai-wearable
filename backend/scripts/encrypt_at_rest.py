"""Encrypt data that was written before encryption was turned on.

    python -m scripts.encrypt_at_rest --dry-run
    python -m scripts.encrypt_at_rest

## Why a script and not a migration on start-up

A start-up migration that touches every file is the kind that runs
unattended at 3am on a flaky disk and is discovered half-finished. This
one is run deliberately, reports what it will do first, and is safe to
stop: every file is rewritten atomically and independently, and anything
still plaintext keeps working because `Cipher.open` passes it through.

So a half-migrated store is not a broken store. Run it again and it
finishes the rest.

## Reversible

`--decrypt` writes everything back as plaintext with the same key. It
exists so that turning encryption on is a decision that can be taken
back rather than a door that locks behind you - which matters when the
alternative is a user who will not enable it at all.

## Safe to run twice

A file already carrying the magic prefix is skipped, not re-encrypted.
Double-encrypting would still decrypt correctly once, but the second
layer would be invisible and the file would need two passes to read -
exactly the sort of thing nobody discovers until a restore.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.core.crypto import MAGIC, build_cipher  # noqa: E402


def already_sealed(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(len(MAGIC)) == MAGIC


def rewrite(
    path: Path, cipher, *, dry_run: bool, undo: bool = False
) -> int | None:
    """Seal (or unseal) one file in place.

    Returns the change in size, or None when there was nothing to do.

    None rather than -1, which was a real bug: decrypting SHRINKS a file,
    so every successful decrypt returned a negative number and was
    counted as skipped. The work happened and the report said it had
    not - the sort of thing that has someone re-running a destructive
    script because they think it failed.
    """
    sealed = already_sealed(path)
    if undo and not sealed:
        return None
    if not undo and sealed:
        return None
    data = path.read_bytes()
    if not data:
        return None
    new = cipher.open(data) if undo else cipher.seal(data)
    if dry_run:
        return len(new) - len(data)

    # Atomic: a crash leaves either the old file or the new one, never a
    # half-written one. The temp file sits in the same directory so the
    # replace cannot cross a filesystem boundary.
    tmp = path.with_suffix(path.suffix + f".enc.{os.getpid()}")
    tmp.write_bytes(new)
    os.replace(tmp, path)
    return path.stat().st_size - len(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would change and write nothing.",
    )
    parser.add_argument(
        "--decrypt",
        action="store_true",
        help=(
            "Reverse it: write everything back as plaintext. Needs the "
            "same key. Exists so that turning encryption on is a decision "
            "you can take back, not a door that locks behind you."
        ),
    )
    args = parser.parse_args()

    settings = get_settings()
    cipher = build_cipher(settings.encryption_key)
    if not cipher.enabled:
        print(
            "No encryption key configured. Set AUDAXITY_ENCRYPTION_KEY in "
            ".env first - there is nothing for this script to do without "
            "one, and it will not invent a key for you."
        )
        return 1

    targets: list[Path] = []
    store = settings.store_dir
    if store.exists():
        targets += sorted(store.glob("*.json"))
    audio = settings.audio_dir
    if audio.exists():
        targets += sorted(p for p in audio.rglob("*") if p.is_file())

    done = skipped = 0
    grew = 0
    for path in targets:
        try:
            delta = rewrite(
                path, cipher, dry_run=args.dry_run, undo=args.decrypt
            )
        except OSError as exc:
            # Reported and skipped rather than aborting: one unreadable
            # file should not stop the other nine hundred, and the run is
            # resumable anyway.
            print(f"  SKIP {path.name}: {exc}")
            skipped += 1
            continue
        if delta is None:
            skipped += 1
        else:
            done += 1
            grew += delta

    action = "decrypt" if args.decrypt else "encrypt"
    verb = f"would {action}" if args.dry_run else f"{action}ed"
    print(
        f"{verb} {done} file(s), {skipped} already in that state or "
        f"empty, {abs(grew) / 1024:.1f} KB of envelope "
        f"{'removed' if args.decrypt else 'added'}."
    )
    if args.dry_run:
        print("Nothing was written. Run without --dry-run to apply.")
    elif done and not args.decrypt:
        print(
            "\nThe key in .env is now the only way to read this data. "
            "Back .env up somewhere other than this machine."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
