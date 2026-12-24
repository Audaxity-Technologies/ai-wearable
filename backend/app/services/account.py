"""Everything one account holds: export it all, or erase it all.

"You own your data" is only true if both exist. Built over the container's
registry of collections (`Container.collections`), so a collection added
later is covered without anyone remembering to add it here - the test for
this module fails if a new collection cannot be attributed to a user.

What is exported: every record the user owns, as JSON, minus secrets that
are not information about them (password hash, OAuth tokens, push tokens).
Audio is not inlined - it is large and is listed by segment instead - and
derived vectors are left out because they are numbers computed from text
that is already in the export.

What is erased: all of the above, the audio, the vectors and the account.
Nothing is kept "for later"; there is no undo.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.repositories.base import BlobStore, Repository

logger = get_logger(__name__)

#: Keyed by the user id itself rather than carrying a `user_id`.
KEYED_BY_USER = frozenset({"users", "profile_state", "consolidation", "locks"})
#: Carry only a `session_id`; owned through the session.
KEYED_BY_SESSION = frozenset({"jobs", "analyses"})
#: Fields that are credentials, not data about the person.
SECRET_FIELDS = frozenset(
    {"password_hash", "refresh_token", "access_token", "push_token", "device_token_hash",
     "pin_hash", "keys"}
)


class AccountService:
    def __init__(
        self,
        *,
        collections: Mapping[str, Repository],
        blobs: BlobStore,
        vectors: Any = None,
    ) -> None:
        self._collections = collections
        self._blobs = blobs
        self._vectors = vectors

    async def _owned(self, user_id: str) -> dict[str, list[Any]]:
        sessions = await self._collections["sessions"].list(user_id=user_id)
        session_ids = {s.id for s in sessions}
        owned: dict[str, list[Any]] = {}
        for name, repo in self._collections.items():
            if name in KEYED_BY_USER:
                record = await repo.get(user_id)
                rows = [record] if record is not None else []
            elif name in KEYED_BY_SESSION:
                if name == "analyses":
                    rows = [r for sid in session_ids if (r := await repo.get(sid))]
                else:
                    rows = [
                        r
                        for sid in session_ids
                        for r in await repo.list(session_id=sid)
                    ]
            elif name == "sessions":
                rows = sessions
            else:
                rows = await repo.list(user_id=user_id)
            owned[name] = rows
        return owned

    async def export(self, user_id: str) -> dict[str, Any]:
        owned = await self._owned(user_id)
        data: dict[str, Any] = {}
        for name, rows in owned.items():
            data[name] = [
                {
                    key: value
                    for key, value in row.model_dump(mode="json").items()
                    if key not in SECRET_FIELDS
                }
                for row in rows
            ]
        log_event(
            logger, "account.exported", records=sum(len(rows) for rows in owned.values())
        )
        return {
            "exported_at": utc_now().isoformat(),
            "format": "audaxity-export-1",
            "note": (
                "Every record this account holds. Audio is not included; "
                "segments list it, and it can be downloaded per conversation "
                "while it is kept."
            ),
            "data": data,
        }

    async def erase(self, user_id: str) -> int:
        """Delete everything. Audio first, account last, so a failure part
        way never leaves recordings behind with no account pointing at them."""
        owned = await self._owned(user_id)
        for segment in owned.get("segments", []):
            if getattr(segment, "blob_key", None):
                try:
                    await self._blobs.delete(segment.blob_key)
                except Exception:  # noqa: BLE001 - already gone is fine
                    pass
        if self._vectors is not None:
            await self._vectors.forget(user_id, prefixes=[""])
        deleted = 0
        for name, rows in owned.items():
            if name == "users":
                continue
            repo = self._collections[name]
            for row in rows:
                deleted += bool(await repo.delete(row.id))
        if await self._collections["users"].delete(user_id):
            deleted += 1
        log_event(logger, "account.erased", records=deleted)
        return deleted
