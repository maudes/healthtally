# Token store contract and backend selection
from upstash_redis.asyncio import Redis

from backend import redis_client
from backend.config import app_config
from backend.config.app_config import AppConfig
from backend.services.token_store import TokenStore

METHODS = ["set", "setex", "get", "delete", "scan"]


def use_config(monkeypatch, **options):
    monkeypatch.setattr(app_config, "_cached", AppConfig(**options))


def test_fake_redis_follows_the_contract(fake_redis):
    # The fake used by all other tests must stay a faithful stand-in
    assert isinstance(fake_redis, TokenStore)


def test_upstash_client_follows_the_contract():
    # Its methods return awaitables rather than being `async def`
    for name in METHODS:
        assert callable(getattr(Redis, name)), name
    client = Redis(url="https://example.invalid", token="x")
    assert isinstance(client, TokenStore)


def test_default_config_uses_redis(monkeypatch):
    use_config(monkeypatch)
    store = redis_client.get_token_store()
    assert isinstance(store, Redis)
    assert isinstance(redis_client.get_redis_client(), Redis)


def test_localkv_is_chosen_by_config(monkeypatch, tmp_path):
    from backend.services.localkv import LocalKV

    monkeypatch.setattr(redis_client, "ROOT", tmp_path)
    monkeypatch.setattr(redis_client, "_localkv", None)
    use_config(monkeypatch, token_store="localkv")
    store = redis_client.get_token_store()
    assert isinstance(store, LocalKV)
    assert redis_client.get_token_store() is store  # one shared instance
    assert (tmp_path / "data" / "localkv.db").exists()
