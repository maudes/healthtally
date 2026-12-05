# Token store for the app. The name is kept from Phase 1 so routes and
# test overrides keep working; the backend now comes from the settings file.
from backend.config.app_config import ROOT, get_config
from backend.config.settings import settings
from backend.services.token_store import TokenStore


def _upstash() -> TokenStore:
    from upstash_redis.asyncio import Redis

    return Redis(
        url=settings.upstash_redis_rest_url,
        token=settings.upstash_redis_rest_token,
    )


_localkv = None


def _local() -> TokenStore:
    # One instance, so the SQLite file is prepared only once
    global _localkv
    if _localkv is None:
        from backend.services.localkv import LocalKV

        _localkv = LocalKV(ROOT / "data" / "localkv.db")
    return _localkv


def build_token_store(backend: str) -> TokenStore:
    if backend == "redis":
        return _upstash()
    if backend == "localkv":
        return _local()
    raise ValueError(f"Unknown token store '{backend}'")


def get_token_store() -> TokenStore:
    return build_token_store(get_config().token_store)


def get_redis_client() -> TokenStore:
    return get_token_store()
