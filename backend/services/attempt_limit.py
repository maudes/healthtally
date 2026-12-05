# Wrong-passphrase limits: a growing delay after each miss, then a lock.
# State lives in the token store, so it survives restarts with LocalKV.
import json
import time
from typing import Callable, Optional

from backend.config.app_config import SecurityConfig
from backend.services.token_store import TokenStore

KEY = "vault:attempts"


def now() -> float:
    # A function of its own, so tests can move the clock
    return time.time()

MAX_DELAY_SECONDS = 60


class TooManyAttempts(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Try again in {retry_after} seconds")
        self.retry_after = retry_after


class AttemptLimiter:
    def __init__(
        self,
        store: TokenStore,
        security: SecurityConfig,
        clock: Optional[Callable[[], float]] = None,
        *,
        key: str = KEY,
        max_attempts: Optional[int] = None,
        backoff: bool = True,
    ) -> None:
        self.store = store
        self.security = security
        self.key = key
        self.max_attempts = max_attempts or security.passphrase_max_attempts
        # OTP guesses are limited by count only; no growing delay
        self.backoff = backoff
        self.clock = clock or (lambda: now())

    async def _read(self) -> dict:
        raw = await self.store.get(self.key)
        return json.loads(raw) if raw else {"fails": 0, "blocked_until": 0}

    async def _write(self, state: dict) -> None:
        ttl = self.security.lock_minutes * 60
        await self.store.set(self.key, json.dumps(state), ex=ttl)

    async def check(self) -> None:
        """Call before trying a passphrase, so a blocked guess costs
        nothing (no Argon2 run)."""
        state = await self._read()
        wait = state["blocked_until"] - self.clock()
        if wait > 0:
            raise TooManyAttempts(int(wait) + 1)

    async def failed(self) -> bool:
        """Record a miss. Returns True when this miss caused the lock."""
        state = await self._read()
        state["fails"] += 1
        locked = state["fails"] >= self.max_attempts
        if locked:
            state["blocked_until"] = (
                self.clock() + self.security.lock_minutes * 60
            )
            state["fails"] = 0
        elif self.backoff:
            delay = min(2 ** (state["fails"] - 1), MAX_DELAY_SECONDS)
            state["blocked_until"] = self.clock() + delay
        await self._write(state)
        return locked

    async def succeeded(self) -> None:
        await self.store.delete(self.key)
