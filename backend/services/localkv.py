# LocalKV: a TokenStore kept in a small SQLite file, for installs that
# should not depend on a cloud Redis. Same async methods as Upstash.
import asyncio
import os
import sqlite3
import time
from pathlib import Path
from typing import Callable, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    expires_at REAL
)
"""


class LocalKV:
    def __init__(
        self,
        path: Path,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path)
        self._clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists()
        with self._connect() as conn:
            conn.execute(_SCHEMA)
        if not existed:
            os.chmod(self.path, 0o600)  # holds live login tokens

    def _connect(self) -> sqlite3.Connection:
        # One short-lived connection per call keeps this safe to use from
        # worker threads without sharing a connection between them
        conn = sqlite3.connect(self.path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _run(self, work: Callable[[sqlite3.Connection], object]) -> object:
        conn = self._connect()
        try:
            with conn:  # commit on success, roll back on error
                return work(conn)
        finally:
            conn.close()

    def _expiry(self, seconds: Optional[int]) -> Optional[float]:
        return None if seconds is None else self._clock() + seconds

    def _put(self, key: str, value: str, seconds: Optional[int]) -> bool:
        expires_at = self._expiry(seconds)

        def work(conn):
            conn.execute(
                "INSERT OR REPLACE INTO kv (key, value, expires_at)"
                " VALUES (?, ?, ?)",
                (key, value, expires_at),
            )
            # Housekeeping: drop rows nobody can read any more
            conn.execute(
                "DELETE FROM kv WHERE expires_at IS NOT NULL"
                " AND expires_at <= ?",
                (self._clock(),),
            )
            return True

        return self._run(work)

    async def set(
        self, key: str, value: str, ex: Optional[int] = None
    ) -> bool:
        return await asyncio.to_thread(self._put, key, value, ex)

    async def setex(self, key: str, seconds: int, value: str) -> bool:
        return await asyncio.to_thread(self._put, key, value, seconds)

    async def get(self, key: str) -> Optional[str]:
        def work(conn):
            row = conn.execute(
                "SELECT value FROM kv WHERE key = ? AND"
                " (expires_at IS NULL OR expires_at > ?)",
                (key, self._clock()),
            ).fetchone()
            return row[0] if row else None

        return await asyncio.to_thread(self._run, work)

    async def delete(self, *keys: str) -> int:
        def work(conn):
            return sum(
                conn.execute("DELETE FROM kv WHERE key = ?", (k,)).rowcount
                for k in keys
            )

        return await asyncio.to_thread(self._run, work)

    async def scan(
        self,
        cursor: int = 0,
        match: Optional[str] = None,
        count: Optional[int] = None,
    ) -> tuple[int, list[str]]:
        # Everything is returned in one pass, so the next cursor is always 0.
        # GLOB is case-sensitive and uses the same * ? [] patterns as Redis.
        def work(conn):
            rows = conn.execute(
                "SELECT key FROM kv WHERE key GLOB ? AND"
                " (expires_at IS NULL OR expires_at > ?)",
                (match or "*", self._clock()),
            ).fetchall()
            return [r[0] for r in rows]

        return 0, await asyncio.to_thread(self._run, work)
