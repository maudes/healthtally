# First-run setup wizard: pick a preset (or advanced options), apply it once.
import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, EmailStr

from backend import db as app_db
from backend.config.app_config import (
    AppConfig,
    get_config,
    reload_config,
    save_config,
)
from backend.routers.vault import require_localhost
from backend.services import vault as vault_service
from backend.services.provisioning import ProvisionError, provision
from backend.services.setup_gate import setup_gate

router = APIRouter()

PRESETS = {
    "local_vault": {
        "title": "Local vault",
        "summary": "Everything stays on this computer. Passphrase login, "
        "encrypted database, no cloud services.",
        "needs_passphrase": True,
    },
    "cloud": {
        "title": "Cloud connected",
        "summary": "The Phase 1 setup: email OTP login, cloud Redis and "
        "the database from your .env file.",
        "needs_passphrase": False,
    },
    "hybrid": {
        "title": "Hybrid",
        "summary": "Both logins (passphrase and email OTP), local SQLite "
        "database and local token store. Not encrypted.",
        "needs_passphrase": True,
    },
    "advanced": {
        "title": "Advanced",
        "summary": "Choose each option yourself.",
        "needs_passphrase": False,
    },
}


class AdvancedOptions(BaseModel):
    passphrase_login: bool = False
    email_otp_login: bool = True
    token_store: Literal["redis", "localkv"] = "redis"
    storage: Literal["env", "sqlite", "sqlcipher"] = "env"


class ApplyRequest(BaseModel):
    preset: Literal["local_vault", "cloud", "hybrid", "advanced"]
    passphrase: Optional[str] = None
    # Used for passphrase setups so email-based actions have an address
    email: Optional[EmailStr] = None
    advanced: Optional[AdvancedOptions] = None


def build_config(base: AppConfig, request: ApplyRequest) -> AppConfig:
    """The options a preset stands for, on top of the current settings."""
    new = base.model_copy(deep=True)
    if request.preset == "local_vault":
        options = AdvancedOptions(
            passphrase_login=True, email_otp_login=False,
            token_store="localkv", storage="sqlcipher",
        )
    elif request.preset == "cloud":
        options = AdvancedOptions(
            passphrase_login=False, email_otp_login=True,
            token_store="redis", storage="env",
        )
    elif request.preset == "hybrid":
        options = AdvancedOptions(
            passphrase_login=True, email_otp_login=True,
            token_store="localkv", storage="sqlite",
        )
    else:
        if request.advanced is None:
            raise HTTPException(
                status_code=422, detail="Advanced options are required."
            )
        options = request.advanced

    encrypted = options.storage == "sqlcipher"
    if encrypted and not options.passphrase_login:
        raise HTTPException(
            status_code=422,
            detail="An encrypted database needs passphrase login.",
        )
    if not options.passphrase_login and not options.email_otp_login:
        raise HTTPException(
            status_code=422, detail="Turn on at least one way to log in."
        )

    new.login.passphrase = options.passphrase_login
    # An emailed code cannot replace the passphrase on encrypted data
    new.login.email_otp = options.email_otp_login and not encrypted
    new.token_store = options.token_store
    new.data_storage.engine = options.storage
    new.encryption.enabled = encrypted
    return new


@router.get("/status")
async def status():
    config = get_config()
    return {
        "setup_completed": config.setup_completed,
        "presets": [] if config.setup_completed else [
            {"id": key, **value} for key, value in PRESETS.items()
        ],
    }


@router.post("/apply", dependencies=[Depends(require_localhost)])
async def apply(
    payload: ApplyRequest,
    x_setup_code: str = Header(default=""),
    factory=Depends(app_db.get_session_factory),
):
    config = get_config()
    if config.setup_completed:
        raise HTTPException(status_code=410, detail="Setup is already finished.")
    if not setup_gate.verify(x_setup_code):
        raise HTTPException(
            status_code=403,
            detail="Wrong or missing setup code. See the server console.",
        )

    new = build_config(config, payload)
    recovery_key = None
    data_key = None
    if new.login.passphrase:
        if not payload.passphrase:
            raise HTTPException(status_code=422, detail="A passphrase is required.")
        try:
            new.vault, recovery_key, data_key = await asyncio.to_thread(
                vault_service.create_vault, payload.passphrase, config.vault
            )
        except vault_service.WeakPassphrase as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    try:
        await provision(config, new, data_key, factory, payload.email)
    except ProvisionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)

    new.setup_completed = True
    save_config(new)
    reload_config()
    setup_gate.close()
    return {"setup_completed": True, "recovery_key": recovery_key}
