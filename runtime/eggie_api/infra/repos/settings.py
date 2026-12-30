from __future__ import annotations

from ..db import Database


class SettingRepo:
    def __init__(self, db: Database):
        self._db = db

    def get(self, key: str) -> str | None:
        row = self._db.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else None

    def set(self, key: str, value: str) -> None:
        with self._db.tx() as conn:
            conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)",
                         (key, value))
