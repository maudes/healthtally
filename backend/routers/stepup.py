# Step-up verification endpoints and the dependency protecting actions.
import asyncio
import hmac
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.config.app_config import get_config
from backend.models.user import User
from backend.redis_client import get_redis_client
from backend.routers.auth import get_current_user, too_many
from backend.services import stepup, vault as vault_service
from backend.services.attempt_limit import AttemptLimiter, TooManyAttempts
from backend.services.otp import otp_generator
from backend.services.redis_otp import otp_limiter
from backend.services.smtp import send_otp_email
from backend.services.token_store import TokenStore

router = APIRouter()


class StepUpRequest(BaseModel):
    action: str


class StepUpVerify(BaseModel):
    action: str
    otp: Optional[str] = Field(None, pattern=r"^\d{8}$")
    passphrase: Optional[str] = None


def _method(action: str) -> str:
    try:
        return stepup.required_method(action, get_config())
    except stepup.UnknownAction:
        raise HTTPException(status_code=422, detail="Unknown action.")


def require_stepup(action: str):
    """Dependency for routes that need a fresh verification. It returns the
    current user and uses up the grant, so each verification covers one
    action."""

    async def dependency(
        user: User = Depends(get_current_user),
        store: TokenStore = Depends(get_redis_client),
    ) -> User:
        method = _method(action)
        if method != "session" and not await stepup.consume(
            store, str(user.id), action
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "message": "Extra verification required.",
                    "step_up": {"action": action, "method": method},
                },
            )
        return user

    return dependency


@router.post("/request")
async def request_stepup(
    payload: StepUpRequest,
    user: User = Depends(get_current_user),
    store: TokenStore = Depends(get_redis_client),
):
    """Tell the client which check is needed; for email OTP, send the code."""
    method = _method(payload.action)
    if method != "otp":
        return {"method": method}

    try:
        await otp_limiter(store, f"stepup:{user.id}").check()
    except TooManyAttempts as exc:
        raise too_many(exc)

    otp = otp_generator()
    ok, message = await send_otp_email(
        "Confirm your HealthTally action",
        [user.email],
        "otp.html",
        {"otp": otp},
    )
    if not ok:
        raise HTTPException(
            status_code=500, detail=f"Failed due to {message}. Please try again."
        )
    ttl = get_config().security.otp_ttl_minutes * 60
    await store.set(stepup.otp_key(str(user.id), payload.action), otp, ex=ttl)
    return {"method": "otp", "expires_in": ttl}


@router.post("/verify")
async def verify_stepup(
    payload: StepUpVerify,
    user: User = Depends(get_current_user),
    store: TokenStore = Depends(get_redis_client),
):
    config = get_config()
    method = _method(payload.action)
    uid = str(user.id)
    ttl = config.security.otp_ttl_minutes * 60

    if method == "session":
        return {"granted": True, "method": method}

    if method == "otp":
        if not payload.otp:
            raise HTTPException(status_code=422, detail="OTP is required.")
        limiter = otp_limiter(store, f"stepup:{uid}")
        try:
            await limiter.check()
        except TooManyAttempts as exc:
            raise too_many(exc)

        key = stepup.otp_key(uid, payload.action)
        stored = await store.get(key)
        if stored is None or not hmac.compare_digest(stored, payload.otp):
            if await limiter.failed():
                await store.delete(key)
                raise too_many(TooManyAttempts(config.security.lock_minutes * 60))
            raise HTTPException(status_code=400, detail="Invalid OTP value.")
        await store.delete(key)
        await limiter.succeeded()
    else:
        if not payload.passphrase:
            raise HTTPException(status_code=422, detail="Passphrase is required.")
        limiter = AttemptLimiter(store, config.security)
        try:
            await limiter.check()
        except TooManyAttempts as exc:
            raise too_many(exc)
        try:
            await asyncio.to_thread(
                vault_service.unlock_with_passphrase,
                config.vault,
                payload.passphrase,
            )
        except vault_service.WrongSecret:
            await limiter.failed()
            raise HTTPException(status_code=401, detail="Wrong passphrase.")
        await limiter.succeeded()

    await stepup.grant(store, uid, payload.action, ttl)
    return {"granted": True, "method": method, "expires_in": ttl}
