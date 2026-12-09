# Puts a new set of options into effect: opens or creates the database,
# brings it to the latest schema and makes sure the owner account exists.
# Used by the setup wizard and by /api/vault/setup.
import asyncio
from typing import Optional

from sqlalchemy.orm import Session

from backend import db as app_db
from backend.config.app_config import AppConfig
from backend.config.settings import settings
from backend.db_engine import EncryptionUnavailable, database_path, needs_key
from backend.migrate import upgrade_to_head
from backend.models.user import User
from backend.schemas.profile import LOCAL_OWNER_EMAIL


class ProvisionError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def ensure_owner(factory, email: Optional[str] = None) -> User:
    """The vault owner: the first account, created if there is none."""
    session: Session = factory()
    try:
        user = (
            session.query(User)
            .filter(User.deleted_at.is_(None))
            .order_by(User.created_at)
            .first()
        )
        if user is None:
            user = User(email=email or LOCAL_OWNER_EMAIL, is_verified=True)
            session.add(user)
            session.commit()
            session.refresh(user)
        session.expunge(user)
        return user
    finally:
        session.close()


def _restore(old: AppConfig) -> None:
    """Go back to the previous database after a failed setup."""
    if needs_key(old):
        app_db.lock()
    else:
        app_db.unlock(None, old)


async def provision(
    old: AppConfig,
    new: AppConfig,
    data_key: Optional[bytes],
    factory,
    owner_email: Optional[str] = None,
) -> None:
    """Make `new` the live setup. Raises ProvisionError and leaves the old
    database in place if anything fails. Saving the settings is the
    caller's job, after this succeeded."""
    try:
        if new.encryption.enabled:
            if database_path(new).exists():
                # Never overwrite or guess the key of an existing file
                raise ProvisionError(409, "A database file already exists.")
            await asyncio.to_thread(app_db.unlock, data_key, new)
            await asyncio.to_thread(upgrade_to_head, app_db.engine)
        elif new.data_storage.engine == "sqlite":
            await asyncio.to_thread(app_db.unlock, None, new)
            await asyncio.to_thread(upgrade_to_head, app_db.engine)
        if new.login.passphrase:
            ensure_owner(factory, owner_email)
    except ProvisionError:
        _restore(old)
        raise
    except EncryptionUnavailable as exc:
        _restore(old)
        raise ProvisionError(400, str(exc))
    except Exception:
        _restore(old)
        raise
