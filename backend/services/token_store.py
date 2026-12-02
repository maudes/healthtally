# The few key-value operations that login tokens and OTP codes need.
# Any backend with these async methods can store them: Upstash Redis
# (cloud) today, LocalKV on SQLite later (Phase 2 step 3).
from typing import Optional, Protocol, runtime_checkable


@runtime_checkable
class TokenStore(Protocol):
    async def set(
        self, key: str, value: str, ex: Optional[int] = None
    ) -> object:
        """Store a value, optionally expiring after `ex` seconds."""

    async def setex(self, key: str, seconds: int, value: str) -> object:
        """Store a value that expires after `seconds`."""

    async def get(self, key: str) -> Optional[str]:
        """Return the value, or None if missing or expired."""

    async def delete(self, *keys: str) -> object:
        """Remove keys. Missing keys are ignored."""

    async def scan(
        self, cursor: int, match: Optional[str] = None, count: Optional[int] = None
    ) -> tuple[int, list[str]]:
        """Return (next_cursor, keys) for keys matching a glob pattern.
        A returned cursor of 0 means the scan is finished."""
