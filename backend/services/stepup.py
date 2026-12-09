# Step-up verification: a second check before sensitive actions.
# A grant is a short-lived, single-use note in the token store, tied to
# one user and one action, created only after the check passed.
from backend.config.app_config import AppConfig

# What each sensitive action needs (see the README table)
TIERS = {
    "export": "otp",
    "import": "otp",
    "switch_data_storage": "otp",
    "change_email": "otp",
    "change_passphrase": "passphrase",
    "change_login_methods": "passphrase",
    "switch_token_store": "session",
}


class UnknownAction(ValueError):
    pass


def required_method(action: str, config: AppConfig) -> str:
    """"session" (nothing extra), "otp" or "passphrase"."""
    try:
        tier = TIERS[action]
    except KeyError:
        raise UnknownAction(action)
    # Without a passphrase the passphrase tier falls back to email OTP,
    # except for encrypted data, where OTP never stands in for it
    if tier == "passphrase" and not config.vault.configured:
        return "passphrase" if config.encryption.enabled else "otp"
    # A vault that cannot sign in by email (encrypted, or email login off)
    # may have no deliverable address at all, so the passphrase is the check
    if tier == "otp" and config.vault.configured and not config.email_otp_login_allowed:
        return "passphrase"
    return tier


def _grant_key(user_id: str, action: str) -> str:
    return f"stepup:grant:{user_id}:{action}"


def otp_key(user_id: str, action: str) -> str:
    return f"stepup:otp:{user_id}:{action}"


async def grant(store, user_id: str, action: str, ttl_seconds: int) -> None:
    await store.set(_grant_key(user_id, action), "ok", ex=ttl_seconds)


async def consume(store, user_id: str, action: str) -> bool:
    """Use up a grant. True if there was a valid one."""
    key = _grant_key(user_id, action)
    if await store.get(key) is None:
        return False
    await store.delete(key)
    return True
