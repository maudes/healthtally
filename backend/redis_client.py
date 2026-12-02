# Token store for the app. The name is kept from Phase 1 so routes and
# test overrides keep working; the backend now comes from the settings file.
from backend.config.app_config import get_config
from backend.config.settings import settings
from backend.services.token_store import TokenStore


def _upstash() -> TokenStore:
    from upstash_redis.asyncio import Redis

    return Redis(
        url=settings.upstash_redis_rest_url,
        token=settings.upstash_redis_rest_token,
    )


def get_token_store() -> TokenStore:
    backend = get_config().token_store
    if backend == "redis":
        return _upstash()
    # "localkv" arrives in Phase 2 step 3; fail loudly instead of
    # quietly sending tokens to the cloud
    raise NotImplementedError(f"Token store '{backend}' is not available yet")


def get_redis_client() -> TokenStore:
    return get_token_store()
