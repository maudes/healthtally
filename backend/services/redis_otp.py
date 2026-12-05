# from backend.redis_client import get_redis_client
# from datetime import timedelta
import hmac
import logging

from backend.config.app_config import get_config
from backend.services.attempt_limit import AttemptLimiter

# redis = get_redis_client()

# Wrong guesses are counted in services/attempt_limit.py


def otp_limiter(store, scope: str) -> AttemptLimiter:
    """Counts wrong OTP guesses for one email (or one step-up action).
    After otp_max_attempts misses the scope is locked for lock_minutes."""
    security = get_config().security
    return AttemptLimiter(
        store,
        security,
        key=f"otp:guard:{scope}",
        max_attempts=security.otp_max_attempts,
        backoff=False,
    )


async def store_otp(redis, email: str, otp: str, ttl: int = None) -> None:
    # Default lifetime comes from the settings file (5 minutes)
    ttl = ttl or get_config().security.otp_ttl_minutes * 60
    key = f"otp:{email}"
    await redis.set(key, otp, ex=ttl)
    return key


async def delete_otp(redis, email: str):
    key = f"otp:{email}"
    await redis.delete(key)


# Remember to add the edge case
async def fetch_otp(redis, email: str) -> str | None:
    key = f"otp:{email}"
    stored_otp = await redis.get(key)
    return stored_otp


async def verify_otp(
    redis,
    otp: str,
    stored_otp: str | None,
    email: str,
) -> bool:
    if stored_otp is None:
        logging.warning(f"No OTP found for {email}.")
        return False
    elif hmac.compare_digest(stored_otp, otp):
        await delete_otp(redis, email)
        logging.info(f"OTP verified for {email}")
        return True
    else:
        logging.warning(f"OTP verification failed for {email}")
        return False
