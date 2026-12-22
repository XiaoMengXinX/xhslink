import json
import sqlite3
import time
from pathlib import Path

import httpx

from .rednote import Note, NoteNotFoundError, fetch_note_data, parse_note

# How long a stored note is good for before a link with a token refreshes it
FRESH_SECONDS = 60 * 60


class Notes:
    """Notes seen so far. They are kept for good: a published link carries no xsec_token, so what
    was stored when it was created is all there is to answer it with."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, autocommit=True)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS notes "
            "(id TEXT PRIMARY KEY, data TEXT NOT NULL, fetched_at INTEGER NOT NULL)"
        )

    def close(self) -> None:
        self._db.close()

    def get(self, note_id: str) -> Note:
        row = self._db.execute("SELECT data FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise NoteNotFoundError(note_id)
        return parse_note(json.loads(row[0]))

    async def fetch(self, note_id: str, xsec_token: str) -> None:
        """Stores the note as it is on rednote now, or keeps the stored one if that fails"""
        fetched_at = self.fetched_at(note_id)
        if fetched_at is not None and time.time() - fetched_at < FRESH_SECONDS:
            return
        try:
            data = await fetch_note_data(note_id, xsec_token)
        except NoteNotFoundError, httpx.HTTPError:
            if fetched_at is not None:
                return
            raise
        self._db.execute(
            "INSERT OR REPLACE INTO notes VALUES (?, ?, ?)",
            (note_id, json.dumps(data, ensure_ascii=False), int(time.time())),
        )

    def fetched_at(self, note_id: str) -> int | None:
        row = self._db.execute("SELECT fetched_at FROM notes WHERE id = ?", (note_id,)).fetchone()
        return row[0] if row else None
