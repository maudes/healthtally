# Idle auto-lock: no request for N minutes closes the vault and signs
# everyone out. The clock restarts on every request.
import time
from typing import Callable

from backend import db as app_db
from backend.config.app_config import AppConfig
from backend.services.token_store import TokenStore


async def revoke_all_sessions(store: TokenStore) -> None:
    cursor = 0
    while True:
        cursor, keys = await store.scan(cursor, match="jti:*")
        if keys:
            await store.delete(*keys)
        if cursor == 0:
            return


class IdleLock:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.last_activity = clock()

    def touch(self) -> None:
        self.last_activity = self.clock()

    def expired(self, config: AppConfig) -> bool:
        minutes = config.security.idle_lock_minutes
        if minutes == 0 or not config.vault.configured:
            return False
        return self.clock() - self.last_activity > minutes * 60

    async def check(
        self, config: AppConfig, get_store: Callable[[], TokenStore]
    ) -> bool:
        """Lock if idle for too long. Returns True when it locked.
        The store is only built when a lock is really due."""
        if not self.expired(config):
            return False
        await revoke_all_sessions(get_store())
        if config.encryption.enabled and not app_db.is_locked():
            app_db.lock()
        self.touch()
        return True


idle_lock = IdleLock()
