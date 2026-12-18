"""Create Audaxity's own Postgres user and databases, once.

    python scripts/setup_postgres.py

You type the `postgres` superuser's password at psql's own prompt; this
script never sees it. It then:

- creates the `audaxity` login with a new random password, and the
  `audaxity` and `audaxity_test` databases it owns;
- enables pgvector in both (only a superuser may: it is not "trusted");
- writes DATABASE_URL and TEST_DATABASE_URL into backend/.env, which git
  ignores. The password is never printed.

After this the app never needs the superuser. Safe to run again: it resets
the audaxity password and rewrites the two lines.
"""

from __future__ import annotations

import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = HERE.parent / ".env"
HOST, PORT = "localhost", 5432


def _set(text: str, name: str, value: str) -> str:
    line = f"{name}={value}"
    if re.search(rf"^{name}=.*$", text, flags=re.M):
        return re.sub(rf"^{name}=.*$", lambda _: line, text, flags=re.M)
    return text.rstrip("\n") + f"\n{line}\n"


def main() -> int:
    psql = shutil.which("psql")
    if psql is None:
        print("psql is not on PATH (expected C:\\Program Files\\PostgreSQL\\18\\bin).")
        return 1
    password = secrets.token_urlsafe(24)  # URL-safe: no escaping in the DSN
    print("Enter the password of the 'postgres' superuser when psql asks for it.")
    done = subprocess.run(
        [psql, "-h", HOST, "-p", str(PORT), "-U", "postgres", "-d", "postgres",
         "-v", "ON_ERROR_STOP=1", "-v", f"pw={password}", "-q",
         "-f", str(HERE / "setup_postgres.sql")],
        check=False,
    )
    if done.returncode != 0:
        print("Setup did not finish; nothing was written to .env.")
        return done.returncode
    text = ENV.read_text(encoding="utf-8") if ENV.exists() else ""
    base = f"postgresql://audaxity:{password}@{HOST}:{PORT}"
    text = _set(text, "DATABASE_URL", f"{base}/audaxity")
    text = _set(text, "TEST_DATABASE_URL", f"{base}/audaxity_test")
    ENV.write_text(text, encoding="utf-8")
    print("Done: the audaxity user and databases exist, and backend/.env has their URLs.")
    print("The app still uses the JSON store until STORAGE_BACKEND=postgres is set.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
