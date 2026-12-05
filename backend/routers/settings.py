# Settings page API: see the current options and change them. Each change
# goes through the step-up check that the README assigns to it.
import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel

from backend import redis_client
from backend.db import get_db
from backend.config.app_config import (
    get_config,
    reload_config,
    save_config,
)
from backend.models.user import User
from backend.routers.auth import get_current_user
from backend.routers.stepup import require_stepup
from backend.services import stepup, vault as vault_service



async def require_owner(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    """These options belong to the whole installation, not to one account,
    so only the owner (the first account, the one passphrase login signs in)
    may read or change them."""
    owner = (
        db.query(User)
        .filter(User.deleted_at.is_(None))
        .order_by(User.created_at)
        .first()
    )
    if owner is None or owner.id != user.id:
        raise HTTPException(
            status_code=403, detail="Only the owner can change the settings."
        )
    return user


router = APIRouter(dependencies=[Depends(require_owner)])

PING_KEY = "healthtally:ping"


class TokenStoreRequest(BaseModel):
    token_store: Literal["redis", "localkv"]


class LoginMethodsRequest(BaseModel):
    passphrase_login: bool
    email_otp_login: bool


class FirstPassphraseRequest(BaseModel):
    passphrase: str


def _save(config) -> None:
    save_config(config)
    reload_config()


@router.get("/")
async def overview(user: User = Depends(get_current_user)):
    config = get_config()
    return {
        "email": user.email,
        "setup_completed": config.setup_completed,
        "login": {
            "passphrase": config.login.passphrase,
            "email_otp": config.email_otp_login_allowed,
        },
        "passphrase_set": config.vault.configured,
        "token_store": config.token_store,
        "data_storage": config.data_storage.engine,
        "encrypted": config.encryption.enabled,
        # Which extra check each action needs, so the page can say so
        "verification": {
            action: stepup.required_method(action, config)
            for action in stepup.TIERS
        },
    }


@router.post("/token-store")
async def switch_token_store(
    payload: TokenStoreRequest,
    user: User = Depends(require_stepup("switch_token_store")),
):
    config = get_config()
    if payload.token_store == config.token_store:
        raise HTTPException(status_code=409, detail="Already using this token store.")

    # Prove the new store works before anything points at it
    try:
        store = redis_client.build_token_store(payload.token_store)
        await asyncio.wait_for(store.set(PING_KEY, "1", ex=30), timeout=10)
        if await asyncio.wait_for(store.get(PING_KEY), timeout=10) != "1":
            raise RuntimeError("read back a different value")
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot use the new token store: {type(exc).__name__}",
        )

    new = config.model_copy(deep=True)
    new.token_store = payload.token_store
    _save(new)
    # Sessions lived in the old store, so everyone signs in again
    return {"token_store": new.token_store, "sign_in_again": True}


@router.post("/login-methods")
async def change_login_methods(
    payload: LoginMethodsRequest,
    user: User = Depends(require_stepup("change_login_methods")),
):
    config = get_config()
    if not payload.passphrase_login and not payload.email_otp_login:
        raise HTTPException(
            status_code=422, detail="Keep at least one way to log in."
        )
    if config.encryption.enabled and (
        not payload.passphrase_login or payload.email_otp_login
    ):
        raise HTTPException(
            status_code=422,
            detail="Encrypted data needs the passphrase and cannot use email OTP.",
        )
    if payload.passphrase_login and not config.vault.configured:
        raise HTTPException(
            status_code=409,
            detail="Set a passphrase first.",
        )

    new = config.model_copy(deep=True)
    new.login.passphrase = payload.passphrase_login
    new.login.email_otp = payload.email_otp_login
    _save(new)
    return {"login": {"passphrase": new.login.passphrase, "email_otp": new.login.email_otp}}


@router.post("/passphrase")
async def set_first_passphrase(
    payload: FirstPassphraseRequest,
    user: User = Depends(require_stepup("change_login_methods")),
):
    """Add passphrase login to a setup that has none (for example the cloud
    preset). Changing an existing passphrase is /api/vault/change-passphrase."""
    config = get_config()
    if config.vault.configured:
        raise HTTPException(
            status_code=409,
            detail="A passphrase is already set. Use change passphrase.",
        )
    try:
        vault, recovery_key, _ = await asyncio.to_thread(
            vault_service.create_vault, payload.passphrase, config.vault
        )
    except vault_service.WeakPassphrase as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    new = config.model_copy(deep=True)
    new.vault = vault
    new.login.passphrase = True
    _save(new)
    return {"recovery_key": recovery_key}
