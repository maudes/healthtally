# Passphrase login: set up, log in, lock, change passphrase, recover.
import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend import db as app_db
from backend.config.app_config import (
    AppConfig,
    get_config,
    reload_config,
    save_config,
)
from backend.db_engine import (
    DatabaseLocked,
    EncryptionUnavailable,
    database_path,
)
from backend.migrate import upgrade_to_head
from backend.models.user import User
from backend.redis_client import get_redis_client
from backend.routers.auth import get_current_user, oauth2_scheme
from backend.schemas.token import TokenResponse
from backend.services import vault as vault_service
from backend.services.attempt_limit import AttemptLimiter, TooManyAttempts
from backend.services.idle_lock import idle_lock
from backend.services.jwt_token import (
    create_access_token,
    create_refresh_token,
    revoke_all_tokens,
)
from backend.services.token_store import TokenStore

router = APIRouter()

LOCAL_OWNER_EMAIL = "owner@healthtally.local"
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class SetupRequest(BaseModel):
    passphrase: str
    encrypt: bool = False


class LoginRequest(BaseModel):
    passphrase: str


class ChangePassphraseRequest(BaseModel):
    current_passphrase: str
    new_passphrase: str


class RecoverRequest(BaseModel):
    recovery_key: str
    new_passphrase: str


def require_localhost(request: Request) -> None:
    host = request.client.host if request.client else None
    if host not in LOCAL_HOSTS:
        raise HTTPException(
            status_code=403, detail="Only available from this computer."
        )


def _owner(factory) -> User:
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
            user = User(email=LOCAL_OWNER_EMAIL, is_verified=True)
            session.add(user)
            session.commit()
            session.refresh(user)
        session.expunge(user)
        return user
    finally:
        session.close()


async def _guarded(
    store: TokenStore, config: AppConfig, secret_check
) -> bytes:
    """Run an unlock attempt under the attempt limits."""
    limiter = AttemptLimiter(store, config.security)
    try:
        await limiter.check()
    except TooManyAttempts as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after)},
        )
    try:
        key = await asyncio.to_thread(secret_check)
    except vault_service.WrongSecret:
        await limiter.failed()
        raise HTTPException(status_code=401, detail="Wrong passphrase.")
    await limiter.succeeded()
    return key


async def _open_database(config: AppConfig, key: bytes) -> None:
    if config.encryption.enabled and app_db.is_locked():
        try:
            await asyncio.to_thread(app_db.unlock, key)
        except (DatabaseLocked, EncryptionUnavailable) as exc:
            raise HTTPException(status_code=500, detail=str(exc))


def _save(config: AppConfig) -> None:
    save_config(config)
    reload_config()


@router.get("/status")
async def status():
    config = get_config()
    return {
        "passphrase_set": config.vault.configured,
        "locked": config.encryption.enabled and app_db.is_locked(),
        "encrypted": config.encryption.enabled,
        "email_otp_login": config.email_otp_login_allowed,
        "passphrase_login": config.vault.configured and config.login.passphrase,
    }


@router.post("/setup", dependencies=[Depends(require_localhost)])
async def setup(payload: SetupRequest, factory=Depends(app_db.get_session_factory)):
    config = get_config()
    if config.vault.configured:
        raise HTTPException(status_code=409, detail="A passphrase is already set.")
    try:
        vault, recovery_key, data_key = await asyncio.to_thread(
            vault_service.create_vault, payload.passphrase, config.vault
        )
    except vault_service.WeakPassphrase as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    new = config.model_copy(deep=True)
    new.vault = vault
    new.login.passphrase = True
    if payload.encrypt:
        new.encryption.enabled = True
        # An emailed code cannot unlock the database or replace the passphrase
        new.login.email_otp = False
        new.data_storage.engine = "sqlcipher"
        if database_path(new).exists():
            # Never overwrite or guess the key of an existing file
            raise HTTPException(
                status_code=409, detail="A database file already exists."
            )
        try:
            await asyncio.to_thread(app_db.unlock, data_key, new)
        except EncryptionUnavailable as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        await asyncio.to_thread(upgrade_to_head, app_db.engine)

    _owner(factory)
    _save(new)
    return {"recovery_key": recovery_key}


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    factory=Depends(app_db.get_session_factory),
    store: TokenStore = Depends(get_redis_client),
):
    config = get_config()
    if not config.vault.configured:
        raise HTTPException(status_code=400, detail="No passphrase is set.")
    key = await _guarded(
        store,
        config,
        lambda: vault_service.unlock_with_passphrase(
            config.vault, payload.passphrase
        ),
    )
    await _open_database(config, key)
    user = _owner(factory)
    idle_lock.touch()
    return TokenResponse(
        access_token=await create_access_token(store, {"sub": str(user.id)}),
        refresh_token=await create_refresh_token(store, {"sub": str(user.id)}),
        token_type="bearer",
        redirect_to="/home",
    )


@router.post("/lock")
async def lock(
    token: str = Depends(oauth2_scheme),
    user: User = Depends(get_current_user),
    store: TokenStore = Depends(get_redis_client),
):
    await revoke_all_tokens(store, token)
    if get_config().encryption.enabled:
        app_db.lock()
    return {"success": True}


@router.post("/change-passphrase")
async def change_passphrase(
    payload: ChangePassphraseRequest,
    user: User = Depends(get_current_user),
    store: TokenStore = Depends(get_redis_client),
):
    config = get_config()
    if not config.vault.configured:
        raise HTTPException(status_code=400, detail="No passphrase is set.")
    key = await _guarded(
        store,
        config,
        lambda: vault_service.unlock_with_passphrase(
            config.vault, payload.current_passphrase
        ),
    )
    try:
        vault = await asyncio.to_thread(
            vault_service.rewrap_passphrase, config.vault, key,
            payload.new_passphrase,
        )
    except vault_service.WeakPassphrase as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    new = config.model_copy(deep=True)
    new.vault = vault
    _save(new)
    return {"success": True}


@router.post("/recover")
async def recover(
    payload: RecoverRequest,
    store: TokenStore = Depends(get_redis_client),
):
    config = get_config()
    if not config.vault.configured:
        raise HTTPException(status_code=400, detail="No passphrase is set.")
    key = await _guarded(
        store,
        config,
        lambda: vault_service.unlock_with_recovery(
            config.vault, payload.recovery_key
        ),
    )
    try:
        vault = await asyncio.to_thread(
            vault_service.rewrap_passphrase, config.vault, key,
            payload.new_passphrase,
        )
    except vault_service.WeakPassphrase as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    new = config.model_copy(deep=True)
    new.vault = vault
    _save(new)
    return {"success": True}
