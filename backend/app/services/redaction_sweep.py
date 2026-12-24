"""Apply the redaction rules to what was stored before them.

`redaction.py` guards every new recording at ingest. This covers the rest:
recordings made before it existed, and everything stored under an older
version of the rules when a rule improves. It runs at startup whenever
`REDACTION_VERSION` differs from the one recorded beside the store - the same
posture as audio retention, which also runs on every start rather than on a
timer that can silently stop.

Speech is redacted in order, with context, so a cue in one line still reaches
the answer in the next: segment spans in segment order, utterances in
sentence order. A session's transcript is rebuilt from its redacted segments,
as the pipeline builds it, rather than scanned as one long string. Everything derived from speech (summaries, quotes, memories,
task titles, chat turns) is redacted field by field, by name: only fields
that carry text, never ids, keys or timestamps, which are full of digits and
mean nothing here. Vectors need nothing: their text hashes change, and the
next query re-embeds the redacted text and drops the old vector.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.repositories.private import showing_private
from app.core.logging import get_logger, log_event
from app.repositories.base import Repository
from app.services import redaction

logger = get_logger(__name__)

#: Bump whenever a rule in `redaction.py` changes what it would remove.
REDACTION_VERSION = 2  # 2: experiences
MARKER = "redaction_version"

#: Field names that hold speech or text derived from it.
TEXT_FIELDS = frozenset(
    {
        "text", "summary", "title", "content", "name",
        "source_quote", "source_quotes", "quotes", "answer", "question",
        "situation", "decision", "outcome", "lesson",
    }
)


def _walk(value: Any, key: str | None, found: Counter[str]) -> Any:
    if isinstance(value, str):
        if key in TEXT_FIELDS:
            result = redaction.redact(value)
            found += result.found
            return result.text
        return value
    if isinstance(value, list):
        return [_walk(item, key, found) for item in value]
    if isinstance(value, dict):
        return {k: _walk(v, k, found) for k, v in value.items()}
    return value


def redact_record[ModelT: BaseModel](record: ModelT) -> tuple[ModelT, Counter[str]]:
    found: Counter[str] = Counter()
    data = _walk(record.model_dump(mode="json"), None, found)
    if not found:
        return record, found
    return type(record).model_validate(data), found


async def _sequenced(
    repo: Repository[Any],
    group: str,
    order: str,
    field: str,
    changed_groups: set[str] | None = None,
) -> Counter[str]:
    """Speech in the order it was said, each line read with the ones before."""
    found: Counter[str] = Counter()
    groups: dict[str, list[Any]] = {}
    for row in await repo.list():
        groups.setdefault(getattr(row, group), []).append(row)
    for rows in groups.values():
        history: list[str] = []
        for row in sorted(rows, key=lambda r: getattr(r, order)):
            changed = False
            if field == "spans":
                if row.spans:
                    row.spans, hits = redaction.redact_spans(row.spans, context=history)
                    history += [s.text for s in row.spans]
                    if hits:
                        found += hits
                        row.text = " ".join(s.text.strip() for s in row.spans).strip()
                        changed = True
                elif row.text:
                    result = redaction.redact(row.text, context=history)
                    history.append(row.text)
                    if result.changed:
                        found += result.found
                        row.text = result.text
                        changed = True
            else:
                result = redaction.redact(row.text, context=history)
                history.append(row.text)
                if result.changed:
                    found += result.found
                    row.text = result.text
                    changed = True
            if changed:
                await repo.put(row)
                if changed_groups is not None:
                    changed_groups.add(getattr(row, group))
    return found


async def sweep(
    *,
    segments: Repository[Any],
    utterances: Repository[Any],
    sessions: Repository[Any],
    derived: Mapping[str, Repository[Any]],
) -> dict[str, Counter[str]]:
    """Redact everything stored. Returns categories found per store, never
    the text."""
    touched: set[str] = set()
    report = {
        "segments": await _sequenced(
            segments, "session_id", "seq", "spans", touched
        ),
        "utterances": await _sequenced(utterances, "session_id", "seq", "text"),
    }
    for session_id in touched:
        session = await sessions.get(session_id)
        if session is None:
            continue
        parts = sorted(
            await segments.list(session_id=session_id), key=lambda s: s.seq
        )
        session.transcript = "\n".join(
            part.text.strip() for part in parts if part.text
        ).strip()
        await sessions.put(session)
    derived = {"sessions": sessions, **derived}
    for name, repo in derived.items():
        found: Counter[str] = Counter()
        for record in await repo.list():
            updated, hits = redact_record(record)
            if hits:
                found += hits
                await repo.put(updated)
        report[name] = found
    return report


async def sweep_if_rules_changed(container: Any) -> dict[str, Counter[str]] | None:
    """Run `sweep` once per rules version. `None` when already current."""
    marker: Path = container.settings.store_dir / MARKER
    if marker.exists() and marker.read_text().strip() == str(REDACTION_VERSION):
        return None
    # Secrets come out of private conversations too.
    report = await _sweep_everything(container)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(REDACTION_VERSION))
    log_event(
        logger,
        "redaction.swept",
        version=REDACTION_VERSION,
        **{name: dict(found) for name, found in report.items() if found},
    )
    return report


async def _sweep_everything(container: Any) -> dict[str, Counter[str]]:
    with showing_private():
        return await sweep(
            segments=container.segments_repo,
            utterances=container.utterances_repo,
            sessions=container.sessions_repo,
            derived={
                "analyses": container.analyses_repo,
                "memories": container.memories_repo,
                "tasks": container.tasks_repo,
                "chat_threads": container.chat_threads_repo,
                "experiences": container.experiences_repo,
            },
        )
